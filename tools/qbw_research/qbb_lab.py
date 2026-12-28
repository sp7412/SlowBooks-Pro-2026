"""End-to-end public synthetic backup tests. See QBB_IMPORT.md."""

import argparse
from contextlib import closing
from decimal import Decimal
import sqlite3
import io
import json
import os
from pathlib import Path
import tempfile
import zlib

import desktop_readback
import qbb_import
from test_qbb_import import wrap


def check(ok):
    if not ok:
        raise ValueError("public synthetic backup regression")


def check_projection(path):
    """Expected cents from the public Rust one_currency scenario, independent of qbw."""
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as db:

        def rows(kind):
            return [
                json.loads(data)
                for data, in db.execute(
                    "SELECT data FROM records WHERE kind=?", (kind,)
                )
            ]

        accounts = rows("account")
        journals = rows("journal")
        links = rows("application")
    check((len(accounts), len(journals), len(links)) == (7, 5, 2))
    check(
        {a["account"]["source_account_id"]: a["ending_cents"] for a in accounts}
        == {1: -50500, 3: -7000, 7: 1500, 10: 50000, 11: 0, 12: 12000, 15: -6000}
    )
    check(
        sorted(
            (
                j["source_transaction_id"],
                line["source_account_id"],
                (Decimal(line["debit"]) - Decimal(line["credit"])) * 100,
            )
            for j in journals
            for line in j["lines"]
        )
        == [
            (100, 1, 50000),
            (100, 10, -50000),
            (200, 7, -6000),
            (200, 15, 6000),
            (300, 1, -4500),
            (300, 7, 4500),
            (400, 3, 12000),
            (400, 12, -12000),
            (500, 1, 5000),
            (500, 3, -5000),
        ]
    )
    check(
        sorted(
            (
                r["transaction_id"],
                r["payment_id"],
                r["target_1_id"],
                r["target_2_id"],
                Decimal(r["amount_amt"]) * 100,
            )
            for r in links
        )
        == [(200, 300, 201, 302, 4500), (400, 500, 401, 502, 5000)]
    )
    check(
        sorted(
            (
                e["transaction_id"],
                e["target_1_id"],
                e["transaction_2_id"],
                e["target_2_id"],
            )
            for lnk in links
            for e in lnk["source_edges"]
        )
        == [
            (200, 201, 300, 302),
            (300, 302, 200, 201),
            (400, 402, 500, 502),
            (500, 502, 400, 402),
        ]
    )
    check(
        {
            j["source_transaction_id"]: j["open_cents"]
            for j in journals
            if j["source_transaction_id"] in (200, 400) and j["is_paid"] is False
        }
        == {200: 1500, 400: 7000}
    )


def run(fixtures):
    import olefile
    import migration_stage

    check(os.environ.get("SLOWBOOKS_QBW_PREVIEW") == "1")
    data = (fixtures / "one_currency.qbw").read_bytes()
    with tempfile.TemporaryDirectory(prefix="synthetic-qbb-") as d:
        root = Path(d)
        source = root / "test.qbb"
        for sector in (512, 4096):
            source.write_bytes(wrap(data, sector=sector, nested=data[:5000]))
            bundle = root / f"{sector}.qbb.sqlite"
            preserved = qbb_import.inspect(source, bundle=bundle)
            check(preserved["auxiliary_streams_preserved"] == 2)
            contents = source.read_bytes()
            with olefile.OleFileIO(
                io.BytesIO(contents), raise_defects=olefile.DEFECT_INCORRECT
            ) as other:
                with closing(
                    sqlite3.connect(bundle.as_uri() + "?mode=ro", uri=True)
                ) as db:
                    streams = other.listdir()
                    check(
                        len(streams)
                        == db.execute(
                            "SELECT count(*) FROM entries WHERE kind=2"
                        ).fetchone()[0]
                    )
                    for components in streams:
                        parent = 0
                        for component in components:
                            parent, payload = db.execute(
                                "SELECT id,raw FROM entries WHERE name=? AND parent=?",
                                (component, parent),
                            ).fetchone()
                        check(other.openstream(components).read() == payload)
                check(
                    other.openstream("Compression_Header")
                    .read()
                    .startswith(b"Compression_Format=Deflate_ZLIB;")
                )
                check(
                    zlib.decompress(other.openstream("file_COMPANY_FILE").read())
                    == data
                )
            dest = root / f"{sector}.qbw"
            result = qbb_import.inspect(source, destination=dest)
            check(
                dest.read_bytes() == data and result["auxiliary_streams_omitted"] == 2
            )
            report = qbb_import.inspect(source, sa17=True)
            check(report["reader"]["reconciled"] is True)
            stage = root / f"{sector}.stage"
            migration_stage.from_sa17(source, stage)
            summary = migration_stage.review(stage)
            check(
                summary["accounts_checked"] == 7
                and summary["journals_checked"] == 5
                and summary["posting_lines"] == 10
                and summary["postable"] is False
            )
            check(
                summary["subledgers"]
                == dict(
                    customers=1,
                    vendors=1,
                    service_items=1,
                    documents=4,
                    document_lines=4,
                    payments=2,
                    open_invoices=1,
                    open_bills=1,
                    overdue_documents=2,
                    aging_rows=2,
                )
            )
            check_projection(stage)
            migration_stage.rollback(stage)
            after = migration_stage.review(stage)
            check(after["state"] == "discarded" and len(after["audit"]) == 2)
            with closing(sqlite3.connect(stage.as_uri() + "?mode=ro", uri=True)) as db:
                check(db.execute("SELECT count(*) FROM records").fetchone() == (0,))
            comparison = desktop_readback.compare(source, dest)
            check(comparison["matching"] and not comparison["identical_input_bytes"])
            check(comparison["reference"]["auxiliary_streams_excluded"] == 2)
            check(comparison["candidate"]["cells"] == 47081)
            check(source.read_bytes() == contents and dest.read_bytes() == data)
        for invalid in ("damaged_books.qbw", "books.qbw", "not_a_company.db"):
            source.write_bytes(wrap((fixtures / invalid).read_bytes()))
            target = root / "invalid.stage"
            try:
                migration_stage.from_sa17(source, target)
            except ValueError:
                check(not target.exists())
            else:
                raise ValueError("invalid fixture reached staging")
    return dict(
        compound_variants=2,
        closed_readbacks=2,
        company_bytes=len(data),
        stage_rollbacks=2,
        rejected_fixtures=3,
        engine_verified=False,
        postable=False,
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("fixtures", type=Path)
    print(json.dumps(run(parser.parse_args().fixtures), sort_keys=True))
