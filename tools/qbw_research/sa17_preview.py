"""Read-only SA17 projection for trusted synthetic QBW files in a private lab.

No source edits, network access, implicit installation, company selection or posting.
This is an accounting projection, not a claim of complete database coverage.
"""

import argparse
from collections import Counter
from contextlib import contextmanager
from decimal import Decimal, localcontext
from hashlib import sha256
import json
from pathlib import Path
import stat
import tempfile

from qbw_research import snapshot

READER_VERSION = "202611.24.0"
MAX_TRANSACTIONS = 1_000_000
DOCUMENTS = {"Invoice": "Payment", "Bill": "Bill Pmt -Check"}
SUPPORTED = {*DOCUMENTS, *DOCUMENTS.values(), "General Journal"}


class PreviewError(ValueError):
    """Only fixed, non-sensitive category codes may leave the adapter."""


def require(ok, code):
    if not ok:
        raise PreviewError(code)


def _reader():
    from importlib.metadata import PackageNotFoundError, version

    try:
        require(version("qbw") == READER_VERSION, "reader_version")
        import qbw
    except (ImportError, PackageNotFoundError):
        raise PreviewError("reader_missing") from None
    return qbw


def _cents(value):
    require(isinstance(value, Decimal) and value.is_finite(), "invalid_amount")
    require(abs(value) < 10**23, "amount_range")
    with localcontext() as ctx:
        ctx.prec = 32
        scaled = value * 100
        require(scaled == scaled.to_integral_value(), "subcent_amount")
        return int(scaled)


def _amount(money, currency):
    require(money is not None and money.currency_id == currency, "currency")
    return _cents(Decimal(money.amount))


def _complete(value):
    excluded = value.left_out
    require(
        all(
            type(n) is int and n == 0
            for n in (excluded.rows, excluded.pages, excluded.unread_tables)
        ),
        "partial_read",
    )
    return value


def _map(items):
    seen = {}
    for item in items:
        require(type(item.id) is int and item.id not in seen, "ambiguous_id")
        seen[item.id] = item
    return seen


def _transactions(company, total):
    require(0 < total <= MAX_TRANSACTIONS, "transaction_count")
    offset = 0
    while offset < total:
        page = _complete(company.transactions(offset=offset, limit=100))
        require(
            page.total_count == total and 0 < len(page.rows) <= total - offset,
            "pagination",
        )
        for summary in page.rows:
            yield _complete(summary)
        offset += len(page.rows)


def _ledger(rows, accounts, summaries, currency):
    """Recompute home-cent totals independently of the reader's report APIs."""
    lines = set()
    activity = Counter()
    journals = Counter()
    for row in rows:
        key = row["line_id"]
        tx = row["transaction_id"]
        account = row["account_id"]
        require(type(key) is int and key not in lines, "ambiguous_line")
        lines.add(key)
        require(tx in summaries and account in accounts, "ledger_reference")
        require(
            row["date"] == summaries[tx].date and row["kind"] == summaries[tx].kind,
            "ledger_header",
        )
        require(
            row["currency_id"] == currency and row["amount"] == row["home_amount"],
            "currency",
        )
        debit = 0 if row["debit"] is None else _cents(row["debit"])
        credit = 0 if row["credit"] is None else _cents(row["credit"])
        require(
            (debit > 0 and credit == 0) or (credit > 0 and debit == 0), "posting_sides"
        )
        delta = _cents(row["home_amount"])
        require(delta == debit - credit, "posting_sign")
        activity[account] += delta
        journals[tx] += delta
    require(
        set(journals) == set(summaries) and not any(journals.values()),
        "unbalanced_or_missing",
    )
    return activity, len(lines)


def _verify_trial(trial, activity, accounts, currency):
    balances = {}
    for row in trial.rows:
        key = row.account_id
        require(key in accounts and key not in balances, "trial_reference")
        net = _amount(row.balance, currency)
        debit = 0 if row.debit is None else _amount(row.debit, currency)
        credit = 0 if row.credit is None else _amount(row.credit, currency)
        require((debit, credit) == (max(net, 0), max(-net, 0)), "trial_columns")
        balances[key] = net
    for key, account in accounts.items():
        stored = account.stored.home_amount or account.stored.amount
        require(
            activity[key] == balances.get(key, 0) == _amount(stored, currency),
            "account_balance",
        )
    total = sum(max(n, 0) for n in activity.values())
    require(
        total == _amount(trial.debits, currency) == _amount(trial.credits, currency),
        "trial_totals",
    )


def _documents(company, summaries, currency):
    forward, reverse = Counter(), Counter()
    outstanding = {}
    for key, summary in summaries.items():
        tx = company.transaction(key)
        require(
            tx
            and not tx.damage
            and tx.id == key
            and tx.kind == summary.kind
            and tx.date == summary.date
            and tx.origin == summary.origin
            and tx.is_paid == summary.is_paid
            and tx.open == summary.open
            and tx.total == summary.total
            and tx.name_id == summary.name_id
            and tx.currency_id == currency,
            "transaction_conflict",
        )
        links = _complete(company.links(key))
        require(links.transaction_id == key, "link_owner")
        for link in links.links:
            peer = summaries.get(link.transaction_id)
            require(
                peer
                and peer.kind == link.kind
                and peer.date == link.date
                and peer.name_id == summary.name_id == link.name_id,
                "link_reference",
            )
            amount = _amount(link.amount, currency)
            require(amount > 0, "application_amount")
            if (
                link.relation == "applied to"
                and DOCUMENTS.get(peer.kind) == summary.kind
            ):
                forward[key, peer.id, amount] += 1
            elif (
                link.relation == "paid by" and DOCUMENTS.get(summary.kind) == peer.kind
            ):
                reverse[peer.id, key, amount] += 1
            else:
                raise PreviewError("unsupported_relationship")
    require(forward == reverse, "asymmetric_links")
    applied = Counter()
    for (payment, document, value), n in forward.items():
        applied[payment] += value * n
        applied[document] += value * n
    for key, tx in summaries.items():
        if tx.kind == "General Journal":
            continue
        remaining = _amount(tx.total, currency) - applied[key]
        require(
            remaining >= 0
            and remaining == _amount(tx.open, currency)
            and tx.is_paid is (remaining == 0),
            "payment_state",
        )
        if remaining:
            require(tx.kind in DOCUMENTS, "unapplied_payment")
            outstanding[key] = remaining
    return forward.total(), outstanding


def _reconcile(company, api, accounts, summaries, prefs):
    currency = prefs.home_currency_id
    interval = company.transaction_days()
    require(
        interval
        and min(t.date for t in summaries.values()) == interval.start
        and max(t.date for t in summaries.values()) == interval.end,
        "date_coverage",
    )
    day = interval.end
    year = company.fiscal_year(day)
    sheet = _complete(company.balance_sheet(day))
    profit = _complete(company.profit_and_loss(year.start, day))
    trial = _complete(company.trial_balance(day))
    require(
        _amount(sheet.assets.total, currency)
        == _amount(sheet.liabilities_and_equity, currency)
        and _amount(sheet.unplaced, currency) == _amount(profit.unplaced, currency) == 0
        and _amount(profit.net_income, currency)
        == _amount(sheet.equity.net_income, currency),
        "financial_reports",
    )
    with company.ledger_arrow() as batches:
        rows = (row for batch in batches for row in batch.to_pylist())
        activity, count = _ledger(rows, accounts, summaries, currency)
    _verify_trial(trial, activity, accounts, currency)
    applications, outstanding = _documents(company, summaries, currency)
    for side, kind, account_type, sign in (
        (api.Side.Receivable, "Invoice", "Accounts Receivable", 1),
        (api.Side.Payable, "Bill", "Accounts Payable", -1),
    ):
        items = _complete(company.open_items(side))
        require(
            items.side == side and _amount(items.adjustments, currency) == 0,
            "open_adjustments",
        )
        balances = Counter()
        for item in items.items:
            key = item.transaction_id
            tx = summaries.get(key)
            require(
                tx
                and tx.kind == item.kind == kind
                and tx.name_id == item.name_id
                and tx.account_id == item.account_id
                and item.account_id in accounts
                and accounts[item.account_id].account_type == account_type,
                "open_reference",
            )
            amount = _amount(item.home_open, currency)
            require(outstanding.pop(key, None) == amount, "open_amount")
            balances[item.account_id] += sign * amount
        require(
            sign * sum(balances.values()) == _amount(items.home_total, currency),
            "open_total",
        )
        require(
            all(
                balances[key] == activity[key]
                for key, a in accounts.items()
                if a.account_type == account_type
            ),
            "control_balance",
        )
    require(not outstanding, "missing_open_item")
    return dict(
        posting_lines=count, applications=applications, trial_accounts=len(trial.rows)
    )


def _inspect(company, api, data):
    info = company.file_info
    require(
        info.format_version == "3.201.12"
        and info.page_size == 4096
        and info.page_count * info.page_size == len(data),
        "geometry",
    )
    names = company.table_names()
    require(
        len(names) == info.table_count == len({name.casefold() for name in names}),
        "catalog",
    )
    prefs = _complete(company.preferences())
    accounts = _map(company.accounts())
    total = _complete(company.transactions(limit=1)).total_count
    summaries = _map(_transactions(company, total))
    checks = _complete(company.check())
    unsupported = sum(
        tx.kind not in SUPPORTED or tx.is_voided or tx.posting != "posted"
        for tx in summaries.values()
    )
    result = dict(
        format="sa17-accounting-preview-v1",
        sha256=sha256(data).hexdigest(),
        version=info.format_version,
        pages=info.page_count,
        tables=len(names),
        accounts=len(accounts),
        transactions=total,
        unsupported_transactions=unsupported,
        comparisons=len(checks.compared),
        unavailable_checks=len(checks.not_compared),
        findings=len(checks.findings),
        unexplained=checks.unexplained_count,
        multicurrency=prefs.uses_multicurrency,
        reconciled=False,
        postable=False,
        engine_verified=False,
        full_database_verified=False,
    )
    if (
        not checks.compared
        or checks.not_compared
        or checks.findings
        or checks.unexplained_count
        or any(item.agreed != item.looked_at for item in checks.compared)
        or prefs.uses_multicurrency
        or unsupported
    ):
        return result
    result.update(_reconcile(company, api, accounts, summaries, prefs))
    result["reconciled"] = True
    return result


@contextmanager
def _open(path):
    try:
        source = Path(path)
        meta = source.lstat()
        require(
            stat.S_ISREG(meta.st_mode)
            and meta.st_size >= 4096
            and meta.st_size % 4096 == 0,
            "invalid_size",
        )
        with tempfile.TemporaryDirectory(prefix="sa17-read-") as root:
            target = Path(root, "source.qbw")
            digest, _ = snapshot(source, target)
            data = target.read_bytes()
        api = _reader()
        company = api.Company.from_bytes(data)
        try:
            result = _inspect(company, api, data)
            after = source.lstat()
            require(
                result["sha256"] == digest
                and all(
                    getattr(after, key) == getattr(meta, key)
                    for key in (
                        "st_dev",
                        "st_ino",
                        "st_mode",
                        "st_ctime_ns",
                        "st_mtime_ns",
                        "st_size",
                    )
                ),
                "unstable_source",
            )
        except Exception:
            company.close()
            raise
    except PreviewError:
        raise
    except Exception:
        raise PreviewError("read_failed") from None
    with company:
        yield company, result


def preview(path):
    with _open(path) as (_, report):
        return report


@contextmanager
def open_verified(path):
    """Yield a private, read-only company handle only after all projection gates."""
    with _open(path) as (company, report):
        require(report["reconciled"], "projection_unverified")
        yield company, report


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("synthetic_qbw")
    args = cli.parse_args()
    try:
        report = preview(args.synthetic_qbw)
    except PreviewError as exc:
        cli.exit(1, f"SA17 preview refused ({exc}).\n")
    print(
        json.dumps({k: v for k, v in report.items() if k != "sha256"}, sort_keys=True)
    )
    if not report["reconciled"]:
        raise SystemExit(1)
