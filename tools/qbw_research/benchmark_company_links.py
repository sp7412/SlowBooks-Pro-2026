"""Exercise relational indexes on the synthetic bench/generate.py company only.

Project invoice and bill IDs and dates into four tables. The source fixture
has no declared keys. This test adds them to an isolated copy, validates all
links, then throws the copies away. It is not a migration of accounting data.
"""
import argparse
from contextlib import closing
from datetime import datetime
import json
from pathlib import Path
import sqlite3
import tempfile
from time import monotonic

from native_company_writer import require, write_company
from qbsynth.fileio import open_sqlite_readonly
from verify_company_indexes import verify_company


def benchmark(path):
    with tempfile.TemporaryDirectory(prefix="qbw-links-") as directory:
        source = Path(directory) / "projection.sqlite"
        candidate = Path(directory) / "projection.qbw"
        children = total = 0
        with closing(open_sqlite_readonly(path)) as db, closing(sqlite3.connect(source)) as dest:
            db.execute("BEGIN")
            dest.execute("PRAGMA foreign_keys=ON")
            for name in ("invoice", "bill"):
                head = "abmc_"+name+"_header"
                lines = "abmc_"+name+"_lineitem"
                dest.execute(f"CREATE TABLE {head}(transaction_id INTEGER PRIMARY KEY, transaction_date TEXT)")
                dest.execute(f"CREATE TABLE {lines}(target_id INTEGER PRIMARY KEY, "
                             f"transaction_id INTEGER NOT NULL REFERENCES {head}(transaction_id), "
                             "transaction_date TEXT)")
                dest.execute(f"CREATE INDEX {name}_recent ON {lines}"
                             "(transaction_date DESC, transaction_id ASC, target_id DESC)")
                for table,fields in ((head,"transaction_id,transaction_date"),
                                     (lines,"target_id,transaction_id,transaction_date")):
                    cols = fields.split(",")
                    require(not db.execute(f"SELECT 1 FROM {table} WHERE {cols[0]} IS NULL LIMIT 1").fetchone(),
                            "missing synthetic ID")
                    placeholders = ",".join("?" for _ in cols)
                    result = dest.executemany(f"INSERT INTO {table} VALUES({placeholders})",
                                              db.execute(f"SELECT {fields} FROM {table}"))
                    require(result.rowcount > 0,"empty benchmark table")
                    total += result.rowcount
                    if table == lines:
                        children += result.rowcount
            dest.commit()
        start = monotonic()
        written = write_company(source,candidate,seed=53,created_at=datetime(2026,1,1))
        middle = monotonic()
        source.unlink()
        independent = verify_company(candidate)
        end = monotonic()
        require(written["record_multiset_match"] and written["rows"] == independent["rows"] == total
                and independent["foreign_values_checked"] == children
                and independent["foreign_keys"] == independent["descending_indexes"] == 2
                and independent["data_indexes"] == 8, "relational benchmark disagrees")
        return dict(independent, writer_seconds=round(middle-start,3),
                    verifier_seconds=round(end-middle,3), fixture_record_match=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("synthetic_snapshot",type=Path)
    print(json.dumps(benchmark(parser.parse_args().synthetic_snapshot),sort_keys=True))
