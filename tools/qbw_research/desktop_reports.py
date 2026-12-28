"""Compare a trusted synthetic SA17 projection with US Desktop accrual reports."""

import argparse
from collections import Counter
from decimal import Decimal
import json
import os
from pathlib import Path
import shutil
import tempfile
from xml.etree import ElementTree as ET

import quickbooks_validation as qb
from quickbooks_validation import require
import sa17_preview as sa


def _put(rows, name, amounts):
    require(
        name and name.strip() == name and name not in rows, "ambiguous report label"
    )
    rows[name] = amounts


def _project(company, parties):
    day = company.transaction_days().end
    start = company.fiscal_year(day).start
    require(company.transaction_days().start >= start, "prior fiscal activity")
    scope = qb._scope(start.isoformat(), day.isoformat(), "Accrual")
    currency = sa._complete(company.preferences()).home_currency_id

    def cents(value):
        return sa._amount(value, currency)

    accounts = sa._map(company.accounts())
    trial = sa._complete(company.trial_balance(day))
    tb = {"TOTAL": (cents(trial.debits), cents(trial.credits))}
    for row in trial.rows:
        net = cents(row.balance)
        _put(tb, accounts[row.account_id].full_name, (max(net, 0), max(-net, 0)))

    sheet = sa._complete(company.balance_sheet(day))
    pnl = sa._complete(company.profit_and_loss(start, day))
    assets, debt, equity = sheet.assets, sheet.liabilities, sheet.equity
    bs = {
        "TOTAL ASSETS": (cents(assets.total),),
        "TOTAL LIABILITIES & EQUITY": (cents(sheet.liabilities_and_equity),),
        "Net Income": (cents(equity.net_income),),
    }
    pl = {"Net Income": (cents(pnl.net_income),)}
    optional_bs = {
        "Total Current Assets": (cents(assets.current_assets),),
        "Total Current Liabilities": (cents(debt.current_liabilities),),
        "Total Liabilities": (cents(debt.total),),
        "Total Equity": (cents(equity.total),),
    }
    optional_pl = {
        "Gross Profit": (cents(pnl.gross_profit),),
        "Net Ordinary Income": (cents(pnl.net_ordinary_income),),
        "Net Other Income": (cents(pnl.net_other_income),),
    }

    def sections(required, optional, groups):
        for label, group in groups.items():
            optional["Total " + label] = (cents(group.total),)
            for account in group.accounts:
                require(not account.children, "nested statement accounts")
                _put(required, account.account_full_name, (cents(account.amount),))
        require(required.keys().isdisjoint(optional), "statement label collision")

    sections(
        bs,
        optional_bs,
        {
            "Checking/Savings": assets.bank,
            "Accounts Receivable": assets.accounts_receivable,
            "Other Current Assets": assets.other_current_assets,
            "Fixed Assets": assets.fixed_assets,
            "Other Assets": assets.other_assets,
            "Accounts Payable": debt.accounts_payable,
            "Credit Cards": debt.credit_cards,
            "Other Current Liabilities": debt.other_current_liabilities,
            "Long Term Liabilities": debt.long_term_liabilities,
        },
    )
    for account in equity.accounts.accounts:
        require(not account.children, "nested equity")
        _put(bs, account.account_full_name, (cents(account.amount),))
    require(bs.keys().isdisjoint(optional_bs), "equity label collision")
    sections(
        pl,
        optional_pl,
        {
            "Income": pnl.income,
            "Cost of Goods Sold": pnl.cost_of_goods_sold,
            "Expense": pnl.expense,
            "Other Income": pnl.other_income,
            "Other Expense": pnl.other_expense,
        },
    )
    expected = dict(
        zip(qb.REPORTS, [(tb, {}), (bs, optional_bs), (pl, optional_pl)], strict=True)
    )
    if parties:
        scope["parties"] = True
        side = sa._reader().Side
        for name, which in zip(
            qb.SUPPLEMENTAL[:2], (side.Receivable, side.Payable), strict=True
        ):
            items = sa._complete(company.open_items(which))
            balances = Counter()
            names = {}
            for item in items.items:
                require(
                    item.name_id is not None
                    and names.setdefault(item.name_id, item.name) == item.name,
                    "party conflict",
                )
                balances[item.name_id] += cents(item.home_open)
            rows = {"TOTAL": (cents(items.home_total),)}
            for key, amount in balances.items():
                _put(rows, names[key], (amount,))
            expected[name] = rows, {}
    return scope, expected


def _rows(report, trial):
    # qb._parse has already checked envelope, IDs, basis, precision and row counts.
    desc = {d.get("colID"): d for d in report.findall("ColDesc")}
    money = [key for key, d in desc.items() if d.get("dataType") == "AMTTYPE"]
    require(len(money) == (2 if trial else 1), "unexpected amount columns")
    text = desc.keys() - set(money)
    require(
        len(text) == 1 and qb._text(desc[next(iter(text))], "ColType") == "Label",
        "missing label column",
    )
    if not trial:
        require(
            qb._text(desc[money[0]], "ColType") == "Amount", "missing amount column"
        )
    if trial:
        kinds = {qb._text(desc[k], "ColType"): k for k in money}
        require(set(kinds) == {"Debit", "Credit"}, "trial columns")
        money = [kinds["Debit"], kinds["Credit"]]
    rows = {}
    for row in qb._one(report, "ReportData"):
        cells = {c.get("colID"): c.get("value") for c in row.findall("ColData")}
        for c in row.findall("ColData"):
            kind = desc[c.get("colID")].get("dataType")
            require(
                c.get("dataType", kind) == kind and kind in {"AMTTYPE", "STRTYPE"},
                "unsupported cell type",
            )
        if not any(cells.get(k) for k in money):
            require(row.tag == "TextRow", "blank report line")
            continue
        require(row.tag != "TextRow", "amount on heading")
        label = cells.get(next(iter(text)))
        identities = row.findall("RowData")
        require(len(identities) <= 1, "duplicate row identity")
        if identities:
            identity = identities[0]
            full = identity.get("value")
            require(
                full and label in (None, full, full.split(":")[-1]),
                "conflicting labels",
            )
            if full == "Net Income" and not trial:
                require(identity.get("rowType") != "account", "ambiguous income")
            label = full
        require(label, "missing label")
        values = tuple(sa._cents(Decimal(cells.get(k) or "0")) for k in money)
        if trial:
            if row.tag == "TotalRow":
                require(label == "TOTAL", "unexpected trial total")
            else:
                require(
                    row.tag == "DataRow"
                    and label != "TOTAL"
                    and identities
                    and identities[0].get("rowType") == "account",
                    "trial hierarchy",
                )
                require(min(values) == 0, "invalid trial sides")
        _put(rows, label, values)
    if trial:
        debit = sum(v[0] for k, v in rows.items() if k != "TOTAL")
        credit = sum(v[1] for k, v in rows.items() if k != "TOTAL")
        require(
            len(rows) > 1 and debit == credit and rows.get("TOTAL") == (debit, credit),
            "invalid trial totals",
        )
    return rows


def _compare(xml, scope, expected):
    parsed = qb._parse(xml, scope)
    require(
        parsed["host"]["Country"] == "US" and set(parsed["reports"]) == set(expected),
        "report coverage",
    )
    root = ET.fromstring(xml)
    reports = {}
    for index, name in enumerate(qb._names(scope), 2):
        node = root.find(
            f"./QBXMLMsgsRs/GeneralSummaryReportQueryRs[@requestID='{index}']/ReportRet"
        )
        actual = _rows(node, name == "TrialBalance")
        required, optional = expected[name]
        known = required | optional
        common = actual.keys() & known.keys()
        different = sum(actual[k] != known[k] for k in common)
        reports[name] = dict(
            matched=len(common) - different,
            different=different,
            missing=len(required.keys() - actual.keys()),
            extra=len(actual.keys() - known.keys()),
        )
    match = all(
        not any(r[k] for k in ("different", "missing", "extra"))
        for r in reports.values()
    )
    return dict(
        format="sa17-desktop-comparison-v1",
        reports=reports,
        matched=match,
        postable=False,
        full_database_verified=False,
    )


def capture(source, *, parties=False, confirm=input):
    """Only a temporary duplicate may be opened in Desktop. Never save raw responses."""
    import sdk_export as sdk

    require(os.name == "nt", "Windows required")
    source = qb._source(source)
    sdk._local(source)
    sdk._closed(source)
    with sa.open_verified(source) as (company, info):
        scope, expected = _project(company, parties)
    with tempfile.TemporaryDirectory(prefix="sa17-reports-") as root:
        work = Path(root, "ReportTrial.qbw")
        sdk._local(work)
        shutil.copyfile(source, work)
        identity = work.stat()
        require(qb._digest(work) == info["sha256"], "source changed")
        try:
            require(
                confirm(
                    f"Open ONLY this disposable copy in single-user US Desktop: {work}\n"
                    "Run Verify Data. If clean without repair or upgrade, enter CLEAN: "
                )
                == "CLEAN",
                "verification refused",
            )
            with sdk._session(work, identity) as call:
                result = _compare(call(qb._request(scope)), scope, expected)
        finally:
            confirm("Close this disposable company in Desktop and press Enter. ")
            sdk._closed(work)
        require(qb._digest(source) == info["sha256"], "source changed")
        return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("synthetic_qbw")
    parser.add_argument("--parties", action="store_true")
    args = parser.parse_args()
    try:
        output = capture(args.synthetic_qbw, parties=args.parties)
    except Exception:
        parser.exit(2, "Desktop report comparison unavailable or refused.\n")
    print(json.dumps(output, sort_keys=True))
    raise SystemExit(0 if output["matched"] else 1)
