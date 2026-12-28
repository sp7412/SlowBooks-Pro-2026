"""Compare a reviewed SDK batch against two closed, verified SA17 projections."""

from collections import Counter
from contextlib import closing
import json
from pathlib import Path
import sqlite3
import tempfile

from migration_stage import _cents, from_sa17
from quickbooks_validation import require


def project(path):
    with tempfile.TemporaryDirectory(prefix="sdk-projection-") as tmp:
        private = Path(tmp).resolve() / "company.stage"
        from_sa17(path, private)
        accounts, journals, other = {}, {}, Counter()
        with closing(sqlite3.connect(private.as_uri() + "?mode=ro", uri=True)) as db:
            for kind, raw in db.execute("SELECT kind,data FROM records"):
                row = json.loads(raw)
                if kind == "account":
                    account = row["account"]
                    key = account["source_account_id"]
                    require(key not in accounts, "duplicate account")
                    accounts[key] = row
                elif kind == "journal":
                    key = row["source_transaction_id"]
                    require(key not in journals, "duplicate journal")
                    journals[key] = row
                elif kind != "source":
                    other[kind, raw] += 1
        return accounts, journals, other


def expected(before, batch, names):
    accounts, journals, _ = before
    targets = {}
    for key, record in accounts.items():
        account = record["account"]
        label = account["name"]
        require(
            account["parent_source_id"] is None
            and label not in targets
            and ":" not in label,
            "flat and unique account names required",
        )
        targets[label] = key
    existing = {j["reference"] for j in journals.values()}
    balances = {key: r["ending_cents"] for key, r in accounts.items()}
    additions = {}
    for j in batch:
        require(
            j.reference not in existing and j.reference not in additions,
            "ambiguous reference",
        )
        types = dict(j.accounts)
        lines = Counter()
        for side, ident, cents in j.lines:
            key = targets[names[ident]]
            account = accounts[key]["account"]
            require(
                not account["inactive"] and account["source_type"] == types[ident],
                "account mismatch",
            )
            amount = cents if side == "Debit" else -cents
            lines[key, amount] += 1
            balances[key] -= amount
        additions[j.reference] = (j.day.isoformat(), lines)
    return balances, additions


def check(before, after, plan):
    accounts, journals, other = before
    new_accounts, new_journals, new_other = after
    balances, additions = plan
    require(
        other == new_other and accounts.keys() == new_accounts.keys(),
        "unexpected subledger or account change",
    )
    for key, account in accounts.items():
        require(
            new_accounts[key] == dict(account, ending_cents=balances[key]),
            "unexpected account change",
        )
    require(
        all(new_journals.get(k) == v for k, v in journals.items()),
        "previous journal changed",
    )
    found = {}
    for key in new_journals.keys() - journals.keys():
        journal = new_journals[key]
        reference = journal["reference"]
        require(
            reference not in found
            and journal["source_kind"] == "General Journal"
            and journal["source_name_id"] is None,
            "unexpected transaction",
        )
        lines = Counter()
        for line in journal["lines"]:
            require(
                line["source_name_id"] is None and line["description"] in (None, ""),
                "unexpected line details",
            )
            lines[
                line["source_account_id"],
                _cents(line["debit"]) - _cents(line["credit"]),
            ] += 1
        found[reference] = (journal["date"], lines)
    require(found == additions, "native journal mismatch")
