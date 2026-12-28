"""Require complete open-item coverage on trusted synthetic benchmark snapshots."""

from collections import Counter
from contextlib import closing, redirect_stdout, redirect_stderr
from decimal import Decimal, InvalidOperation
import json
import os
from pathlib import Path
import sqlite3
import sys

LARGE = dict(
    account_balances=30,
    customer_balances=312,
    vendor_balances=122,
    invoice_states=19933,
    bill_states=6972,
    customer_open_balances=312,
)


def _balances(db, entity):
    amount = "ending_balance_amt" if entity == "account" else "end_balance_amt"
    result = {}
    for key, value in db.execute(
        f"SELECT {entity}_id,{amount} FROM abmc_{entity}_internal"
    ):
        if type(key) is not int or key in result or type(value) not in (int, str):
            raise ValueError("missing or ambiguous balance")
        n = Decimal(value)
        if not n.is_finite() or abs(n) >= 10**20 or n != n.quantize(Decimal(".01")):
            raise ValueError("inexact balance")
        result[key] = int(n * 100)
    return result


def coverage(db, items):
    """Reject headers absent from the ledger even when matched items all agree."""
    balances = {k: _balances(db, k) for k in ("account", "customer", "vendor")}
    counts = {k + "_balances": len(v) for k, v in balances.items()}
    open_by_key = {}
    customer = Counter()
    for item in items:
        key = (item.side, item.transaction_id)
        if (
            item.side not in ("AR", "AP")
            or type(item.transaction_id) is not int
            or key in open_by_key
            or type(item.open) is not int
        ):
            raise ValueError("ambiguous open item")
        entity = "customer" if item.side == "AR" else "vendor"
        if type(item.party_id) is not int or item.party_id not in balances[entity]:
            raise ValueError("unresolved open item party")
        open_by_key[key] = item.open
        if item.side == "AR":
            customer[item.party_id] += item.open
    seen = set()
    for side, kind in (("AR", "invoice"), ("AP", "bill")):
        count = 0
        for txn, paid in db.execute(
            f"SELECT transaction_id,is_paid_bool FROM abmc_{kind}_header"
        ):
            key = side, txn
            if (
                type(txn) is not int
                or txn in seen
                or key not in open_by_key
                or type(paid) is not int
                or paid not in (0, 1)
                or (open_by_key[key] == 0) != bool(paid)
            ):
                raise ValueError("unresolved or contradictory paid state")
            seen.add(txn)
            count += 1
        counts[kind + "_states"] = count
    if any(customer[k] != v for k, v in balances["customer"].items()):
        raise ValueError("customer open balance disagreement")
    counts["customer_open_balances"] = len(balances["customer"])
    return counts


def check(path, size):
    from native_import_preview import reconciliation
    import ledger11

    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        db.execute("PRAGMA trusted_schema=OFF")
        db.execute("BEGIN")
        result = reconciliation(db)
        _, items = ledger11.open_items(db, ledger11.entries(db), ledger11.Names(db))
        counts = coverage(db, items)
        if ledger11.NOT_CENTS or (size == "large" and counts != LARGE):
            raise ValueError("benchmark coverage mismatch")
        return {**result, **counts}


if __name__ == "__main__":
    if len(sys.argv) != 3 or sys.argv[2] not in ("small", "large"):
        sys.exit("Provide benchmark SQLite path and small or large.")
    try:
        with open(os.devnull, "w") as sink, redirect_stdout(sink), redirect_stderr(
            sink
        ):
            report = check(Path(sys.argv[1]), sys.argv[2])
    except (
        OSError,
        sqlite3.Error,
        ValueError,
        InvalidOperation,
        KeyError,
        TypeError,
        ImportError,
    ):
        sys.exit("Accounting verification failed or patched decoder missing.")
    print(json.dumps(report, sort_keys=True))
