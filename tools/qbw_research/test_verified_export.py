import hashlib
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

try:
    from qbsynth.qbw.reader import export_sqlite
except ModuleNotFoundError as exc:
    if exc.name != "qbsynth":
        raise
    raise unittest.SkipTest("optional qbsynth research package is not installed") from exc
from verified_export import verified_export


class ExportTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.src = Path(self.tmp.name, "native.sqlite")
        self.dest = Path(self.tmp.name, "new.qbw")
        with sqlite3.connect(self.src) as db:
            db.execute("CREATE TABLE records (record_id, total_amt, transaction_date, memo)")
            db.executemany("INSERT INTO records VALUES (?,?,?,?)", [
                (1, "-123.4500", "2024-01-01 00:00:00", None),
                (1, "-123.4500", "2024-01-01 00:00:00", None),
                (2, None, None, ""),
                (3, "0", "2024-02-29", "cafè"),
            ])
            db.execute("CREATE TABLE _export_report(table_name, exported, failed, catalog_rows, long_incomplete)")
            db.execute("INSERT INTO _export_report VALUES ('records',4,0,4,0)")

    def change(self, sql):
        with sqlite3.connect(self.src) as db:
            db.execute(sql)

    def reject(self):
        with self.assertRaises((ValueError, sqlite3.Error)):
            verified_export(self.src, self.dest)
        self.assertFalse(self.dest.exists())

    def test_equal_and_source_unchanged(self):
        digest = hashlib.sha256(self.src.read_bytes()).digest()
        result = verified_export(self.src, self.dest)
        self.assertEqual((result["tables"], result["rows"], result["semantic_match"]), (1,4,True))
        self.assertFalse(result["native_compatible"])
        self.assertEqual(hashlib.sha256(self.src.read_bytes()).digest(), digest)
        replay = Path(self.tmp.name, "replay.sqlite")
        export_sqlite(str(self.dest), str(replay))
        with sqlite3.connect(replay) as db:
            self.assertEqual(db.execute("SELECT * FROM records ORDER BY rowid").fetchall(),
                [(1,"-123.45","2024-01-01",None),(1,"-123.45","2024-01-01",None),
                 (2,None,None,""),(3,"0.00","2024-02-29","cafè")])

    def test_subcent(self):
        self.change("UPDATE records SET total_amt='1.001' WHERE record_id=2")
        self.reject()

    def test_blank_decimal(self):
        self.change("UPDATE records SET total_amt='' WHERE record_id=2")
        self.reject()

    def test_unknown_column(self):
        self.change("ALTER TABLE records ADD COLUMN arbitrary")
        self.reject()

    def test_nonmidnight_date(self):
        self.change("UPDATE records SET transaction_date='2024-01-01 01:00:00' WHERE record_id=2")
        self.reject()

    def test_missing_native_report(self):
        self.change("DROP TABLE _export_report")
        self.reject()

    def test_failed_rows(self):
        self.change("UPDATE _export_report SET failed=1")
        self.reject()

    def test_incomplete_long_values(self):
        self.change("UPDATE _export_report SET long_incomplete=1")
        self.reject()

    def test_catalog_difference(self):
        self.change("UPDATE _export_report SET catalog_rows=5")
        self.reject()

    def test_report_count_mismatch(self):
        self.change("UPDATE _export_report SET exported=3,catalog_rows=3")
        self.reject()

    def test_never_overwrite(self):
        self.dest.write_bytes(b"existing file")
        with self.assertRaises(ValueError):
            verified_export(self.src, self.dest)
        self.assertEqual(self.dest.read_bytes(), b"existing file")

    def test_reader_failure_rollback(self):
        with patch("verified_export.export_sqlite", side_effect=ValueError("reader failed")):
            self.reject()

    def test_reader_mismatch_rollback(self):
        def tamper(qbw, replay):
            counts = export_sqlite(qbw, replay)
            with sqlite3.connect(replay) as db:
                db.execute("UPDATE records SET memo='changed'")
            return counts
        with patch("verified_export.export_sqlite", side_effect=tamper):
            self.reject()


if __name__ == "__main__":
    unittest.main()
