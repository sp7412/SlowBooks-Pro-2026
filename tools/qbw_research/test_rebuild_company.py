"""Logical round trips without source templates or saved writer settings."""
from contextlib import closing
from datetime import datetime
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

import rebuild_company as rebuild
from native_company_writer import write_company
from verify_company_indexes import validated_image


class RebuildTests(unittest.TestCase):
    def setUp(self):
        space = tempfile.TemporaryDirectory()
        self.addCleanup(space.cleanup)
        self.root = Path(space.name)
        self.src = self.root/"snapshot.sqlite"
        self.first = self.root/"first.qbw"
        self.second = self.root/"second.qbw"

    def make(self, *, text=False):
        with closing(sqlite3.connect(self.src)) as db:
            db.executescript("""
            CREATE TABLE lines(line_id INTEGER PRIMARY KEY, dept_id INTEGER,
                customer_id INTEGER, note TEXT,
                FOREIGN KEY(dept_id,customer_id) REFERENCES customers(dept_id,customer_id));
            CREATE TABLE customers(customer_id INTEGER NOT NULL, dept_id INTEGER NOT NULL,
                UNIQUE(dept_id,customer_id));
            CREATE INDEX mixed ON lines(dept_id ASC,customer_id DESC,line_id ASC);
            CREATE TABLE empty(item_id INTEGER PRIMARY KEY);
            INSERT INTO customers VALUES(1,2),(3,2);
            """)
            db.executemany("INSERT INTO lines VALUES(?,?,?,?)", [
                (1,2,3,"AA"), (2,2,1,"A"), (3,None,6,"BA"), (4,2,1,"AA" if text else "é"*1290)])
            db.commit()
        schemas = {table: [dict(name=n, domain=7 if n=="note" else 2, scale=0,
                                width=2000 if n=="note" else 4,nullable=True) for n in names]
                   for table,names in (
                       ("lines", ["line_id","dept_id","customer_id","note"]),
                       ("customers", ["customer_id","dept_id"]),("empty",["item_id"]))}
        extra = [dict(table="lines",columns=["note"],name="notes",descending=[True],
                      collations={0:{"A":10,"B":20}})] if text else []
        write_company(self.src,self.first,schemas=schemas,indexes=extra,
                      seed=29,created_at=datetime(2011,1,1))
        self.src.unlink()

    def test_fresh_image_preserves_schema_relations_and_all_values(self):
        self.make()
        raw = self.first.read_bytes()
        result = rebuild.rebuild_company(self.first,self.second,seed=97,
                                         created_at=datetime(2024,2,29))
        self.assertTrue(result["physical_bytes_changed"])
        self.assertEqual(self.first.read_bytes(),raw)
        self.assertTrue(result["logical_schema_match"])
        self.assertTrue(result["indexes_verified"])
        self.assertFalse(result["engine_verified"])
        self.assertEqual((result["rows"],result["tables"],result["foreign_keys"],
                          result["foreign_values_checked"],result["descending_indexes"]),
                         (6,3,1,3,1))
        after = validated_image(self.second.read_bytes())
        tid = next(t for t,name in after.ds.names.items() if name=="lines")
        self.assertEqual(after.records[tid][-1][2]["note"],"é"*1290)
        self.assertEqual(set(self.root.iterdir()),{self.first,self.second})

    def test_text_index_requires_matching_weights(self):
        self.make(text=True)
        for weights in (None, {"lines":{"notes":{"0":{"A":10,"B":21}}}}):
            with self.assertRaises(ValueError):
                rebuild.rebuild_company(self.first,self.second,collations=weights)
            self.assertFalse(self.second.exists())
        result = rebuild.rebuild_company(self.first,self.second,seed=44,
                    collations={"lines":{"notes":{"0":{"A":10,"B":20}}}})
        self.assertEqual(result["descending_indexes"],2)

    def test_changed_stream_and_corruption_refused(self):
        self.make()
        original = self.first.read_bytes()
        self.first.write_bytes(original[:-1])
        with self.assertRaises(ValueError):
            rebuild.rebuild_company(self.first,self.second)
        self.first.write_bytes(original)
        stage = rebuild.writer.stage_company
        def change(*args,**kwargs):
            result = stage(*args,**kwargs)
            self.first.write_bytes(original + b"x")
            return result
        with patch.object(rebuild.writer,"stage_company",side_effect=change):
            with self.assertRaisesRegex(ValueError,"input changed"):
                rebuild.rebuild_company(self.first,self.second)
        self.assertEqual(set(self.root.iterdir()),{self.first})

    def test_inconsistent_export_rejected_before_rebuilding(self):
        self.make()
        import export11
        export = export11.export
        def alter(data,c7,out,**kwargs):
            export(data,c7,out,**kwargs)
            with closing(sqlite3.connect(out)) as db:
                db.execute("UPDATE lines SET note='X' WHERE line_id=2")
                db.commit()
        with patch.object(export11,"export",side_effect=alter):
            with self.assertRaisesRegex(ValueError,"typed catalog walk disagree"):
                rebuild.rebuild_company(self.first,self.second)
        self.assertFalse(self.second.exists())

    def test_no_overwrite_or_alias(self):
        self.make()
        original = self.first.read_bytes()
        self.second.write_bytes(b"untouched")
        for path in (self.first,self.second):
            with self.assertRaises(ValueError):
                rebuild.rebuild_company(self.first,path)
        self.assertEqual(self.first.read_bytes(),original)
        self.assertEqual(self.second.read_bytes(),b"untouched")


if __name__ == "__main__":
    unittest.main()
