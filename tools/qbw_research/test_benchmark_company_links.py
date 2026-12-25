"""Exercise the benchmark against a tiny synthetic set and an orphan."""
from contextlib import closing
import hashlib
from pathlib import Path
import sqlite3
import tempfile
import unittest

from benchmark_company_links import benchmark


class LinkBenchmarkTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.source = Path(temp.name) / "data.sqlite"
        with closing(sqlite3.connect(self.source)) as db:
            for name in ("invoice","bill"):
                db.executescript(f"""
                CREATE TABLE abmc_{name}_header(transaction_id,transaction_date);
                CREATE TABLE abmc_{name}_lineitem(target_id,transaction_id,transaction_date);
                INSERT INTO abmc_{name}_header VALUES(1,'2025-09-01');
                INSERT INTO abmc_{name}_lineitem VALUES
                    (2,1,'2025-09-01'),(3,1,'2025-09-01');
                """)

    def test_readonly_projection(self):
        before = hashlib.sha256(self.source.read_bytes()).digest()
        result = benchmark(self.source)
        self.assertEqual((result["tables"],result["rows"],result["data_indexes"]), (4,6,8))
        self.assertEqual(result["foreign_values_checked"],4)
        self.assertFalse(result["engine_verified"])
        self.assertEqual(before,hashlib.sha256(self.source.read_bytes()).digest())

    def test_failed_relation_is_not_discarded(self):
        with closing(sqlite3.connect(self.source)) as db:
            db.execute("UPDATE abmc_invoice_lineitem SET transaction_id=8 WHERE target_id=2")
            db.commit()
        with self.assertRaises(sqlite3.IntegrityError):
            benchmark(self.source)
        self.assertEqual(list(self.source.parent.iterdir()), [self.source])


if __name__=="__main__":
    unittest.main()
