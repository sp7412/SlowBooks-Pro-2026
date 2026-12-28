import sqlite3,unittest
from native_import_preview import gate,PreviewError,REQUIRED

class PreviewTests(unittest.TestCase):
    def setUp(self):
        self.db=sqlite3.connect(":memory:")
        self.db.executescript("""
          CREATE TABLE _export_report(table_name,table_id,exported,failed,catalog_rows,long_incomplete);
          CREATE TABLE _allocation_report(metric,count);
          CREATE TABLE _forwarding_report(metric,count);
          INSERT INTO _allocation_report VALUES ('verified_layout',1),('free_pages',0);
          INSERT INTO _forwarding_report VALUES ('stubs',0),('resolved',0),('unresolved',0),('duplicate_roots',0),('chunk_target_conflicts',0);
        """)
        for i,t in enumerate(sorted(REQUIRED)):
            self.db.execute('CREATE TABLE "'+t+'"(id)')
            self.db.execute('INSERT INTO _export_report VALUES (?,?,0,0,0,0)',(t,i))
    def tearDown(self):self.db.close()
    def test_complete_gate(self):
        self.assertEqual(gate(self.db)["rows"],0)
    def test_fail_closed_on_alloc_or_forwarding(self):
        for table,key in (("_allocation_report","verified_layout"),("_forwarding_report","unresolved"),("_forwarding_report","chunk_target_conflicts")):
            self.db.execute("SAVEPOINT t")
            self.db.execute("UPDATE "+table+" SET count=1-count WHERE metric=?",(key,))
            with self.assertRaises(PreviewError):gate(self.db)
            self.db.execute("ROLLBACK TO t");self.db.execute("RELEASE t")
    def test_explicit_synthetic_cannot_pass_native_preview(self):
        self.db.execute("INSERT INTO _allocation_report VALUES ('synthetic_fixture',1),('native_candidate',0)")
        with self.assertRaises(PreviewError):gate(self.db)
        self.db.execute("UPDATE _allocation_report SET count=0 WHERE metric='synthetic_fixture'")
        with self.assertRaises(PreviewError):gate(self.db)
        self.db.execute("UPDATE _allocation_report SET count=1 WHERE metric='native_candidate'")
        self.assertEqual(gate(self.db)["rows"],0)
    def test_detect_unreported_or_changed_rows(self):
        t=next(iter(REQUIRED))
        self.db.execute('INSERT INTO "'+t+'" VALUES (1)')
        with self.assertRaises(PreviewError):gate(self.db)
    def test_reject_unreported_table(self):
        self.db.execute("CREATE TABLE extra(id)")
        with self.assertRaises(PreviewError):gate(self.db)

if __name__=="__main__":unittest.main()
