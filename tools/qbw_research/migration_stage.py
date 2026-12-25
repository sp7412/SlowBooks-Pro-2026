"""Private transactional staging of a verified synthetic ledger projection.

Local lab only. Never open an uploaded stage or attach a production company.
"""

import argparse
from collections import Counter
from contextlib import closing, nullcontext, redirect_stderr, redirect_stdout
from datetime import date
import hashlib
import json
import os
from pathlib import Path
import re
import sqlite3
import tempfile

from snapshot_checks import DIAGNOSTIC_TABLES

SCHEMA = (
    "CREATE TABLE records(seq INTEGER PRIMARY KEY, kind TEXT NOT NULL, data TEXT NOT NULL)",
    "CREATE TABLE audit(seq INTEGER PRIMARY KEY, action TEXT NOT NULL, created TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP, digest TEXT NOT NULL, summary TEXT NOT NULL)",
)
FORMAT = "slowbooks-synthetic-stage-v1"


def _require(ok):
    if not ok:
        raise ValueError("invalid or inconsistent migration stage")


def _enabled():
    if os.environ.get("SLOWBOOKS_QBW_PREVIEW") != "1":
        raise PermissionError("QBW preview disabled")


def _json(obj):
    return json.dumps(obj, sort_keys=True, allow_nan=False, separators=(",", ":"))


def _cents(value):
    # Accept trailing decimal zeros from a fixed-scale column without rounding.
    _require(type(value) in (str, int))
    match = re.fullmatch(r"(-?)([0-9]{1,19})(?:\.([0-9]{1,2})0*)?", str(value))
    _require(match)
    amount = int(match[2]) * 100 + int((match[3] or "").ljust(2, "0"))
    return -amount if match[1] else amount


def _validate(plan, balances, applications):
    _require(
        plan["format"] == "qbw-ledger-stage-v1"
        and plan["postable"] is False
        and plan["native_compatible"] is False
    )
    accounts = {}
    for a in plan["accounts"]:
        key, parent = a["source_account_id"], a["parent_source_id"]
        _require(type(key) is int and key not in accounts)
        _require(parent is None or type(parent) is int)
        accounts[key] = parent
    _require(accounts and balances.keys() == accounts.keys())
    _require(all(type(k) is type(v) is int for k, v in balances.items()))
    done = set()
    for node in accounts:
        path = set()
        while node is not None and node not in done:
            _require(node in accounts and node not in path)
            path.add(node)
            node = accounts[node]
        done.update(path)

    transactions, targets, signatures = set(), {}, set()
    net = Counter()
    for journal in plan["journals"]:
        key, day = journal["source_transaction_id"], journal["date"]
        _require(type(key) is int and key not in transactions)
        _require(date.fromisoformat(day).isoformat() == day)
        transactions.add(key)
        parts = []
        for line in journal["lines"]:
            target, account = line["source_target_id"], line["source_account_id"]
            _require(type(target) is int and target not in targets)
            _require(type(account) is int and account in accounts)
            targets[target] = key
            dr, cr = _cents(line["debit"]), _cents(line["credit"])
            _require((dr > 0 and cr == 0) or (cr > 0 and dr == 0))
            net[account] += cr - dr
            parts.append((account, dr, cr))
        _require(parts and sum(cr - dr for _, dr, cr in parts) == 0)
        # Potential duplicates are retained. Sorting preserves repeated lines.
        signatures.add(
            (day, journal["source_kind"], journal["reference"], tuple(sorted(parts)))
        )
    _require(all(net[k] == v for k, v in balances.items()))
    _require(
        type(plan["posting_lines"]) is int and plan["posting_lines"] == len(targets)
    )
    unmapped = plan["unmapped_tables"]
    _require(all(type(n) is int and n >= 0 for n in unmapped.values()))
    _require(
        type(plan["application_links_requiring_mapping"]) is int
        and len(applications)
        == plan["application_links_requiring_mapping"]
        == unmapped["abmc_transaction_link"]
    )
    link_ids = set()
    for link in applications:
        txn, a, b = link["transaction_id"], link["target_1_id"], link["target_2_id"]
        _require(all(type(k) is int for k in (txn, a, b)))
        _require(a in targets and b in targets and targets[a] != targets[b])
        _require(txn == targets[a])
        for field in ("payment_id", "transaction_2_id"):
            if field in link:
                _require(type(link[field]) is int and link[field] == targets[b])
        if "link_id" in link:
            key = link["link_id"]
            _require(type(key) is int and key not in link_ids)
            link_ids.add(key)
        _cents(link["amount_amt"])
    return dict(
        format=FORMAT,
        postable=False,
        native_compatible=False,
        accounts_checked=len(accounts),
        journals_checked=len(transactions),
        posting_lines=len(targets),
        possible_duplicate_journals=len(transactions) - len(signatures),
        application_links_requiring_mapping=len(applications),
        unmapped_projection_records=sum(
            n for name, n in unmapped.items() if name not in DIAGNOSTIC_TABLES
        ),
    )


def _rows(plan, source_sha256, balances, applications):
    yield "source", dict(sha256=source_sha256, unmapped=plan["unmapped_tables"])
    for a in plan["accounts"]:
        yield "account", dict(account=a, ending_cents=balances[a["source_account_id"]])
    for j in plan["journals"]:
        yield "journal", j
    for link in applications:
        yield "application", link
    if "subledgers" in plan:
        for kind in ("party", "item", "document"):
            for row in plan["subledgers"][kind]:
                yield kind, row


def _digest(records, summary):
    h = hashlib.sha256(summary.encode())
    for kind, data in records:
        h.update(_json([kind, data]).encode() + b"\n")
    return h.hexdigest()


def create(
    path, plan, source_sha256, balances, applications=(), *, profile="synthetic-stage"
):
    """Trusted in-process input. Use credit-positive integer cents for balances."""
    _enabled()
    dest = Path(path)
    _require(dest.suffix == ".stage" and re.fullmatch("[0-9a-f]{64}", source_sha256))
    report = _validate(plan, balances, applications)
    _require(profile in ("sa17-register", "synthetic-stage"))
    report["profile"] = profile
    _require(("subledgers" in plan) == (profile == "sa17-register"))
    if profile == "sa17-register":
        from migration_documents import check, OMISSIONS

        report["subledgers"] = check(
            plan["subledgers"], plan["accounts"], plan["journals"], applications
        )
        report["unsupported_scope"] = OMISSIONS
    summary = _json(report)
    with tempfile.TemporaryDirectory(dir=dest.parent) as tmp:
        staged = Path(tmp, "private.stage")
        with closing(sqlite3.connect(staged)) as db, db:
            os.chmod(staged, 0o600)
            db.execute("BEGIN IMMEDIATE")
            for stmt in SCHEMA:
                db.execute(stmt)
            rows = _rows(plan, source_sha256, balances, applications)
            db.executemany(
                "INSERT INTO records(kind,data) VALUES (?,?)",
                ((kind, _json(data)) for kind, data in rows),
            )
            expected = _digest(
                (
                    (kind, _json(data))
                    for kind, data in _rows(plan, source_sha256, balances, applications)
                ),
                summary,
            )
            db.execute(
                "INSERT INTO audit(action,digest,summary) VALUES ('staged',?,?)",
                (expected, summary),
            )
        result = review(staged)
        os.link(staged, dest)
    return result


def _report(events):
    # Never echo arbitrary labels or values from a damaged stage.
    counts = {
        "accounts_checked",
        "journals_checked",
        "posting_lines",
        "possible_duplicate_journals",
        "application_links_requiring_mapping",
        "unmapped_projection_records",
    }
    report = json.loads(events[0][3])
    extra = set()
    if "subledgers" in report:
        from migration_documents import COUNTS, OMISSIONS

        extra = {"subledgers", "unsupported_scope"}
        _require(
            report["profile"] == "sa17-register"
            and report["unsupported_scope"] == OMISSIONS
            and set(report["subledgers"]) == COUNTS
            and all(
                type(value) is int and value >= 0
                for value in report["subledgers"].values()
            )
        )
    _require(
        set(report)
        == counts | extra | {"format", "profile", "postable", "native_compatible"}
        and all(type(report[n]) is int and report[n] >= 0 for n in counts)
        and report["profile"] in ("sa17-register", "synthetic-stage")
        and report["format"] == FORMAT
        and report["postable"] is False
        and report["native_compatible"] is False
    )
    for _, timestamp, digest, _ in events:
        _require(
            re.fullmatch(
                r"[0-9]{4}-[0-9]{2}-[0-9]{2} [0-9]{2}:[0-9]{2}:[0-9]{2}", timestamp
            )
            and re.fullmatch("[0-9a-f]{64}", digest)
        )
    return report


def _open(path, discard, compare=None):
    _enabled()
    path = Path(path)
    _require(path.suffix == ".stage" and path.is_file() and not path.is_symlink())
    _require(not discard or path.stat().st_nlink == 1)
    mode = "rw" if discard else "ro"
    with closing(
        sqlite3.connect(path.resolve().as_uri() + "?mode=" + mode, uri=True)
    ) as db, db:
        db.execute("PRAGMA trusted_schema=OFF")
        db.execute("BEGIN IMMEDIATE" if discard else "BEGIN")
        _require(
            tuple(
                s for s, in db.execute("SELECT sql FROM sqlite_schema ORDER BY rowid")
            )
            == SCHEMA
        )
        _require(db.execute("PRAGMA integrity_check").fetchall() == [("ok",)])
        events = db.execute(
            "SELECT action,created,digest,summary FROM audit ORDER BY seq"
        ).fetchall()
        actions = [e[0] for e in events]
        _require(actions in (["staged"], ["staged", "discarded"]))
        _, _, expected, summary = events[0]
        report = _report(events)
        if len(events) == 1:
            _require(
                _digest(
                    db.execute("SELECT kind,data FROM records ORDER BY seq"), summary
                )
                == expected
            )
            if "subledgers" in report:
                from migration_documents import check

                def records(kind):
                    return [
                        json.loads(data)
                        for data, in db.execute(
                            "SELECT data FROM records WHERE kind=? ORDER BY seq",
                            (kind,),
                        )
                    ]

                _require(
                    check(
                        {k: records(k) for k in ("party", "item", "document")},
                        [r["account"] for r in records("account")],
                        records("journal"),
                        records("application"),
                    )
                    == report["subledgers"]
                )
            if compare is not None:
                plan = dict(
                    format="qbw-ledger-stage-v1",
                    postable=False,
                    native_compatible=False,
                    accounts=[],
                    journals=[],
                )
                for kind, data in db.execute(
                    "SELECT kind,data FROM records WHERE kind IN ('account','journal') ORDER BY seq"
                ):
                    item = json.loads(data)
                    if kind == "account":
                        plan["accounts"].append(item["account"])
                    else:
                        plan["journals"].append(item)
                report["destination"] = compare(plan)
            if discard:
                db.execute("PRAGMA secure_delete=ON")
                db.execute("DELETE FROM records")
                db.execute(
                    "INSERT INTO audit(action,digest,summary) VALUES ('discarded',?,?)",
                    (expected, summary),
                )
                events = db.execute(
                    "SELECT action,created,digest,summary FROM audit ORDER BY seq"
                ).fetchall()
        else:
            _require(compare is None and not discard and events[1][2:] == events[0][2:])
            _require(db.execute("SELECT 1 FROM records LIMIT 1").fetchone() is None)
        return dict(
            report,
            state=events[-1][0],
            audit=[dict(action=a, utc=t) for a, t, _, _ in events],
        )


def review(path):
    return _open(path, False)


def review_destination(path, db, kind_names):
    """Caller provides a clean authorized company-scoped read session."""
    from slowbooks_destination import compare_destination

    _require(not db.new and not db.dirty and not db.deleted)
    return _open(path, False, lambda plan: compare_destination(db, plan, kind_names))


def rollback(path):
    """Discard only private staging rows, keeping aggregate history."""
    return _open(path, True)


def _candidate(source):
    from qbb_import import company

    source = Path(source)
    if source.suffix.lower() == ".qbb":
        return company(source)
    _require(source.suffix.lower() == ".qbw")
    return nullcontext((source, None))


def from_sa17(source, dest):
    _enabled()
    from sa17_preview import open_verified
    from migration_sa17 import project

    with _candidate(source) as (image, _), open_verified(image) as (company, report):
        plan, balances, links = project(company, report)
        digest = report["sha256"]
        from migration_catalog import check

        check(image, digest, company.table_names(), plan, links)
    return create(dest, plan, digest, balances, links, profile="sa17-register")


def from_generator(source, candidate, dest):
    _enabled()
    from ledger_stage import stage
    from qbw_research import snapshot
    from slowbooks_preview import preview

    with tempfile.TemporaryDirectory() as tmp:
        image, source_copy = Path(tmp, "test.qbw"), Path(tmp, "source.sqlite")
        with _candidate(candidate) as (materialized, _):
            digest, _ = snapshot(materialized, image)
        with closing(
            sqlite3.connect(Path(source).resolve().as_uri() + "?mode=ro", uri=True)
        ) as src, closing(sqlite3.connect(source_copy)) as db:
            src.backup(db)
            verified = preview(source_copy, image)
            _require(
                verified["sha256"] == digest
                and verified["record_multiset_match"] is True
            )
            plan = stage(source_copy)
            balances = {}
            for key, amount in db.execute(
                "SELECT account_id,ending_balance_amt FROM abmc_account_internal"
            ):
                _require(key not in balances)
                balances[key] = _cents(amount)
            db.row_factory = sqlite3.Row
            links = [
                dict(row) for row in db.execute("SELECT * FROM abmc_transaction_link")
            ]
        return create(dest, plan, digest, balances, links)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    setup = commands.add_parser("stage")
    setup.add_argument("source")
    setup.add_argument("candidate")
    setup.add_argument("destination")
    sa = commands.add_parser("sa17")
    sa.add_argument("candidate")
    sa.add_argument("destination")
    for name in ("review", "rollback"):
        commands.add_parser(name).add_argument("path")
    args = parser.parse_args()
    try:
        with open(os.devnull, "w") as sink, redirect_stdout(sink), redirect_stderr(
            sink
        ):
            if args.command == "stage":
                result = from_generator(args.source, args.candidate, args.destination)
            elif args.command == "sa17":
                result = from_sa17(args.candidate, args.destination)
            elif args.command == "rollback":
                result = rollback(args.path)
            else:
                result = review(args.path)
    except ImportError:
        parser.exit(
            1,
            "Missing external dependency. Check SA17 reader or generator and decoder installation.\n",
        )
    except (Exception, SystemExit):
        parser.exit(1, "Staging operation refused. No company ledger was changed.\n")
    print(_json(result))


if __name__ == "__main__":
    main()
