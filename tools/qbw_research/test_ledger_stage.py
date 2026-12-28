from pathlib import Path
from contextlib import closing
import hashlib
import sqlite3
import tempfile
import unittest
try:
    from qbsynth import Profile, generate_company, write_sqlite
except ModuleNotFoundError as exc:
    if exc.name != "qbsynth": raise
    raise unittest.SkipTest("optional qbsynth package unavailable") from exc
from ledger_stage import stage, StageError, exact_money

class StageTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path=str(Path(self.tmp.name,"fixture.sqlite"))
        profile=Profile(n_customers=4,n_vendors=3,n_employees=1,invoices_per_month=6,bills_per_month=3,checks_per_month=2)
        write_sqlite(generate_company("2024-01-01","2024-04-30",profile,seed=7),self.path)

    def test_stages_exact_balanced_lines_and_source_unchanged(self):
        before=hashlib.sha256(Path(self.path).read_bytes()).digest()
        plan=stage(self.path)
        self.assertFalse(plan["postable"])
        self.assertEqual(plan["posting_lines"],sum(len(g["lines"]) for g in plan["journals"]))
        for g in plan["journals"]:
            self.assertEqual(sum(exact_money(l["credit"])-exact_money(l["debit"]) for l in g["lines"]),0)
        self.assertGreater(plan["application_links_requiring_mapping"],0)
        self.assertIn("abmc_transaction_link",plan["unmapped_tables"])
        self.assertEqual(hashlib.sha256(Path(self.path).read_bytes()).digest(),before)

    def test_failed_report_refuses(self):
        with closing(sqlite3.connect(self.path)) as db:
            db.execute("UPDATE _export_report SET failed=1")
            db.commit()
        with self.assertRaises(StageError): stage(self.path)

    def test_account_balance_mismatch_refuses(self):
        with closing(sqlite3.connect(self.path)) as db:
            db.execute("UPDATE abmc_account_internal SET ending_balance_amt='999999999.99'")
            db.commit()
        with self.assertRaises(StageError): stage(self.path)

    def test_exact_money(self):
        for v in (None,"","0.005"):
            with self.assertRaises(ValueError): exact_money(v)

if __name__=="__main__":
    unittest.main()
