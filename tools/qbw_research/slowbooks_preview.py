"""Produce a private aggregate preview for a known synthetic company.

Run as a separate process with the patched research packages on PYTHONPATH.
No uploaded or arbitrary SQLite files. This is never an application server
handler. The report contains a private digest and is not an authorization.
"""

import argparse
import contextlib
import json
import os
from pathlib import Path
import sqlite3
import tempfile


def summarize(digest, verified, plan):
    from snapshot_checks import DIAGNOSTIC_TABLES

    if (
        verified["record_multiset_match"] is not True
        or verified["native_compatible"] is not False
        or plan["postable"] is not False
        or plan["native_compatible"] is not False
    ):
        raise ValueError("unexpected verification or staging contract")
    # Exclude diagnostics just as verify_discovery does. A link stays unmapped
    # even when both journals it refers to passed their own balance checks.
    unmapped = sum(
        count
        for name, count in plan["unmapped_tables"].items()
        if name not in DIAGNOSTIC_TABLES
    )
    accounts = len(plan["accounts"])
    journals = len(plan["journals"])
    lines = plan["posting_lines"]
    links = plan["application_links_requiring_mapping"]
    if (
        any(type(n) is not int or n < 0 for n in (lines, links, unmapped))
        or links > unmapped
        or (lines and not accounts)
        or any(not j["lines"] for j in plan["journals"])
        or links != plan["unmapped_tables"].get("abmc_transaction_link")
        or lines != sum(len(j["lines"]) for j in plan["journals"])
        # Each staged account has both a user and a balance record.
        or accounts * 2 + journals + lines + unmapped != verified["records"]
    ):
        raise ValueError("staging and verification counts differ")
    return {
        "format": "slowbooks-synthetic-preview-v1",
        "sha256": digest,
        "record_multiset_match": True,
        "tables": verified["tables"],
        "records": verified["records"],
        "accounts": accounts,
        "journals": journals,
        "posting_lines": lines,
        "application_links": links,
        "unmapped_records": unmapped,
        "postable": False,
        "native_compatible": False,
    }


def preview(source, candidate):
    import qbw2012
    from ledger_stage import stage
    from qbw_research import snapshot
    from verify_discovery import verify

    with tempfile.TemporaryDirectory(prefix="qbw-preview-") as directory:
        root = Path(directory)
        image, reference, decoded = (
            root / name for name in ("test.qbw", "reference.sqlite", "read.sqlite")
        )
        digest, _ = snapshot(candidate, image)
        uri = Path(source).resolve().as_uri() + "?mode=ro"
        with contextlib.closing(
            sqlite3.connect(uri, uri=True)
        ) as original, contextlib.closing(sqlite3.connect(reference)) as copy:
            original.backup(copy)
        if qbw2012.main(str(image), str(decoded), fixture=True) != 0:
            raise ValueError("decoder or accounting checks failed")
        # Stage the checked generator snapshot so the known schema's source
        # date forms are preserved. Never reinterpret genuine rows as synthetic.
        verified = verify(reference, decoded)
        return summarize(digest, verified, stage(reference))


def publish(path, report):
    if path.suffix.lower() != ".json":
        raise ValueError("expected JSON destination")
    with tempfile.TemporaryDirectory(dir=path.parent) as directory:
        private = Path(directory) / "staged.json"
        with private.open("x", encoding="utf-8") as stream:
            os.chmod(private, 0o600)
            json.dump(report, stream, sort_keys=True)
        os.link(private, path)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("synthetic_sqlite", type=Path)
    parser.add_argument("fresh_qbw", type=Path)
    parser.add_argument("new_json", type=Path)
    args = parser.parse_args()
    try:
        # Suppress legacy reader and checker diagnostics, which may contain values.
        with open(os.devnull, "w") as sink, contextlib.redirect_stdout(
            sink
        ), contextlib.redirect_stderr(sink):
            report = preview(args.synthetic_sqlite, args.fresh_qbw)
        publish(args.new_json, report)
    except ImportError:
        parser.exit(
            1,
            "Preview requires the patched qbw_tools and qbw_synth packages on PYTHONPATH.\n",
        )
    except FileExistsError:
        parser.exit(1, "Choose a new report path.\n")
    except (Exception, SystemExit):
        parser.exit(
            1,
            "Synthetic preview refused. Check the trusted fixture, accounting and output location.\n",
        )
    print("Private research summary saved. Posting and native export remain disabled.")


if __name__ == "__main__":
    main()
