"""Private accrual ledger projection for a disposable SlowBooks lab session.

Trusted Python callers only. No automatic company selection, browser input,
posting or file output. The caller owns the authorized, consistent read
transaction. This projection cannot stand in for a whole company.
"""

from collections import Counter, defaultdict
from contextlib import closing
from datetime import date, datetime
from decimal import Decimal
import os
import sqlite3


def _field(name, domain=20, width=8, scale=0):
    return dict(name=name, domain=domain, width=width, scale=scale, nullable=False)


SCHEMA = {
    "chart": [_field("account_id"), _field("category", 7, 24)],
    "journals": [_field("journal_id"), _field("posted", 6, 4)],
    "postings": [
        _field("line_id"),
        _field("journal_id"),
        _field("account_id"),
        _field("debit", 3, 19, 2),
        _field("credit", 3, 19, 2),
    ],
}


def _money(value):
    # Report routes present floats. Require cent-safe range and compare
    # against the original Decimal lines, never write from report floats.
    result = Decimal(str(value))
    if (
        not result.is_finite()
        or abs(result) >= 10**13
        or result != result.quantize(Decimal(".01"))
    ):
        raise ValueError("amount outside report comparison range")
    return result


def _reports(db, start, end, balances, categories):
    from app.routes.reports import financial

    trial = financial.trial_balance(
        start,
        end,
        db,
        exclude_adjusting=False,
        basis="accrual",
        hide_zero=False,
        as_of_date=None,
    )
    remaining = set(balances)
    for row in trial["items"]:
        key = row["account_id"]
        if key not in remaining or categories[key] != row["account_type"]:
            raise ValueError("trial balance membership differs")
        remaining.remove(key)
        net = balances[key]
        if (
            _money(row["net_balance"]) != net
            or _money(row["total_debit"]) != max(net, 0)
            or _money(row["total_credit"]) != max(-net, 0)
        ):
            raise ValueError("trial balance differs")
    total = sum(max(net, 0) for net in balances.values())
    if (
        remaining
        or _money(trial["total_debit"]) != total
        or _money(trial["total_credit"]) != total
        or _money(trial["difference"])
    ):
        raise ValueError("trial balance totals differ")
    sums = Counter()
    for key, net in balances.items():
        sums[categories[key]] += net
    income = -(sums["income"] + sums["expense"] + sums["cogs"])
    profit = financial.profit_loss(
        start, end, db, basis="accrual", exclude_adjusting=False
    )
    if _money(profit["net_income"]) != income:
        raise ValueError("profit and loss differs")
    sheet = financial.balance_sheet(end, db, basis="accrual")
    if (
        _money(sheet["total_assets"]) != sums["asset"]
        or _money(sheet["total_liabilities"]) != -sums["liability"]
        or _money(sheet["total_equity"]) != income - sums["equity"]
    ):
        raise ValueError("balance sheet differs")


def _project(db, out, end):
    from app.models.transactions import (
        Transaction,
        TransactionLine,
        READ_ACCRUAL,
        LEDGER_BASIS_OPTION,
    )
    from app.models.accounts import Account

    out.executescript("""
        CREATE TABLE chart(account_id INTEGER PRIMARY KEY,category TEXT NOT NULL);
        CREATE TABLE journals(journal_id INTEGER PRIMARY KEY,posted TEXT NOT NULL);
        CREATE TABLE postings(line_id INTEGER PRIMARY KEY,journal_id INTEGER REFERENCES journals,
                              account_id INTEGER REFERENCES chart,debit TEXT,credit TEXT);
    """)
    categories = {}
    for ident, category in db.query(Account.id, Account.account_type).order_by(
        Account.id
    ):
        categories[ident] = category.value
        out.execute("INSERT INTO chart VALUES (?,?)", (ident, category.value))
    lines = (
        db.query(
            TransactionLine.id,
            TransactionLine.transaction_id,
            TransactionLine.account_id,
            TransactionLine.debit,
            TransactionLine.credit,
            Transaction.date,
        )
        .select_from(TransactionLine)
        .outerjoin(Transaction, Transaction.id == TransactionLine.transaction_id)
        .execution_options(**{LEDGER_BASIS_OPTION: READ_ACCRUAL})
        .order_by(TransactionLine.id)
    )
    journals = {}
    balances = defaultdict(Decimal)
    differences = defaultdict(Decimal)
    for line, txn, account, dr, cr, day in lines:
        if day is None or account not in categories:
            raise ValueError("unresolved journal or chart reference")
        if day > end:
            continue
        if not isinstance(dr, Decimal) or not isinstance(cr, Decimal):
            raise ValueError("exact postings required")
        debit, credit = _money(dr), _money(cr)
        if not (debit > 0 and credit == 0 or credit > 0 and debit == 0):
            raise ValueError("unsupported posting")
        if txn not in journals:
            journals[txn] = day
            out.execute("INSERT INTO journals VALUES(?,?)", (txn, day.isoformat()))
        out.execute(
            "INSERT INTO postings VALUES (?,?,?,?,?)",
            (line, txn, account, str(debit), str(credit)),
        )
        balances[account] += debit - credit
        differences[txn] += debit - credit
    if not journals or any(differences.values()):
        raise ValueError("empty projection or unbalanced journal")
    _reports(db, min(journals.values()), end, balances, categories)
    return len(journals), len(balances)


def review_source(db, end):
    if os.environ.get("SLOWBOOKS_QBW_PREVIEW") != "1":
        raise PermissionError("QBW preview disabled")
    if type(end) is not date or db.new or db.dirty or db.deleted:
        raise ValueError("requires a clean session and explicit end date")
    import native_company_writer as writer
    import logical_verify

    with db.no_autoflush, closing(sqlite3.connect(":memory:")) as out:
        journals, active = _project(db, out, end)
        schemas, specs = writer._definitions(out, SCHEMA, (), False)
        stamp = datetime.combine(end, datetime.min.time())
        plan = writer._plan(out, schemas, specs, stamp)
        checked = logical_verify.verify(out, schemas, specs, stamp, plan)
        return dict(
            format="slowbooks-accrual-projection-v1",
            journals=journals,
            trial_accounts=active,
            trial_balance_match=True,
            net_income_match=True,
            balance_sheet_totals_match=True,
            logical_only=True,
            engine_verified=False,
            unsupported=[
                "document details and applications",
                "subledgers",
                "inventory",
                "payroll",
                "cash basis",
                "bank reconciliation",
                "company metadata",
                "names and descriptions",
            ],
            **checked
        )
