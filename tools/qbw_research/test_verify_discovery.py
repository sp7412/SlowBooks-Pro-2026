"""Verification harness negative tests; no genuine company data."""
import sqlite3
import tempfile
from pathlib import Path
import unittest

try:
    from verify_discovery import verify, VerificationError, digest
except ModuleNotFoundError as exc:
    if exc.name!="qbsynth":
        raise
    raise unittest.SkipTest("optional qbsynth research package unavailable") from exc


class VerifyDiscovery(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.source=Path(self.tmp.name)/"source.sqlite"
        self.decoded=Path(self.tmp.name)/"decoded.sqlite"
        for path in (self.source,self.decoded):
            with sqlite3.connect(path) as db:
                db.execute("CREATE TABLE samples(account_id,ending_balance_amt,name)")
                db.executemany("INSERT INTO samples VALUES(?,?,?)",[
                    (1,"1.20",None),(1,"1.20",None),(2,"-3.15","example")])
        with sqlite3.connect(self.decoded) as db:
            db.execute("CREATE TABLE _allocation_report(metric,count)")
            db.executemany("INSERT INTO _allocation_report VALUES(?,?)",[("synthetic_fixture",1),("verified_layout",1)])
            db.execute("CREATE TABLE _forwarding_report(metric,count)")
            db.executemany("INSERT INTO _forwarding_report VALUES(?,0)",
                           [(k,) for k in ("stubs","resolved","unresolved","duplicate_roots","chunk_target_conflicts")])
            db.execute("CREATE TABLE _export_report(table_name,exported,failed,catalog_rows,long_incomplete)")
            db.execute("INSERT INTO _export_report VALUES('samples',3,0,3,0)")
    def tearDown(self):
        self.tmp.cleanup()
    def test_matching_multiset(self):
        self.assertEqual(verify(self.source,self.decoded)["cells"],9)
    def test_changed_record(self):
        with sqlite3.connect(self.decoded) as db:
            db.execute("UPDATE samples SET name='wrong' WHERE account_id=2")
        with self.assertRaises(VerificationError):verify(self.source,self.decoded)
    def test_duplicate_lost(self):
        with sqlite3.connect(self.decoded) as db:
            db.execute("DELETE FROM samples WHERE rowid=1")
        with self.assertRaises(VerificationError):verify(self.source,self.decoded)
    def test_catalog_mismatch(self):
        with sqlite3.connect(self.decoded) as db:
            db.execute("UPDATE _export_report SET catalog_rows=2")
        with self.assertRaises(VerificationError):verify(self.source,self.decoded)
    def test_not_labeled_synthetic(self):
        with sqlite3.connect(self.decoded) as db:
            db.execute("DELETE FROM _allocation_report WHERE metric='synthetic_fixture'")
        with self.assertRaises(VerificationError):verify(self.source,self.decoded)

    def test_unmarked_fixture_external_provenance(self):
        fixture=Path(self.tmp.name)/"case.qbw"
        fixture.write_bytes(bytes(4096))
        manifest={"format":"qbsynth-discovery","sha256":digest(fixture),
                  "pages":1,"reference_verified":True}
        with sqlite3.connect(self.decoded) as db:
            db.execute("UPDATE _allocation_report SET count=0 WHERE metric='synthetic_fixture'")
            db.execute("INSERT INTO _allocation_report VALUES('native_candidate',1)")
        self.assertEqual(verify(self.source,self.decoded,fixture_path=fixture,manifest=manifest)["records"],3)
        fixture.write_bytes(b"X"+bytes(4095))
        with self.assertRaises(VerificationError):
            verify(self.source,self.decoded,fixture_path=fixture,manifest=manifest)


if __name__=="__main__":
    unittest.main()
