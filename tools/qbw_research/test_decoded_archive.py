from contextlib import closing
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch
try:
    from qbsynth.qbw.reader import export_sqlite
except ModuleNotFoundError as exc:
    if exc.name != "qbsynth": raise
    raise unittest.SkipTest("optional qbsynth package unavailable") from exc
from decoded_archive import archive, restore, records, ArchiveError

class ArchiveTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.src=Path(self.temp.name,"src.sqlite")
        self.out=Path(self.temp.name,"envelope.qbw")
        with closing(sqlite3.connect(self.src)) as d:
            d.execute('CREATE TABLE "weird name" ("unmapped field", payload, count)')
            d.executemany('INSERT INTO "weird name" VALUES (?,?,?)',[
                (None,b'\x00\xff'*2200,2**62),("","漢字",-2**62),(-0.5,3.14159,0),
                ("12.34",b"",None),("12.34",b"",None)])
            d.execute("CREATE TABLE empty (col)")
            d.commit()

    def test_exact_values_and_schema(self):
        r=archive(self.src,self.out)
        self.assertEqual((r["tables"],r["rows"]),(2,5))
        self.assertTrue(r["exact_decoded_values"])
        self.assertFalse(r["native_compatible"])
        rb=Path(self.temp.name,"read.sqlite")
        export_sqlite(str(self.out),str(rb))
        with closing(sqlite3.connect(rb)) as db, closing(sqlite3.connect(":memory:")) as dst, closing(sqlite3.connect(self.src)) as orig:
            restore(db,dst)
            self.assertEqual(list(records(orig)),list(records(dst)))

    def test_no_clobber(self):
        self.out.write_bytes(b'unchanged')
        with self.assertRaises(ValueError):
            archive(self.src,self.out)
        self.assertEqual(self.out.read_bytes(),b'unchanged')

    def test_reader_failure(self):
        with patch("qbsynth.qbw.reader.export_sqlite",side_effect=ValueError("failure")):
            with self.assertRaises(ValueError): archive(self.src,self.out)
        self.assertFalse(self.out.exists())

    def test_invalid_chunk(self):
        with closing(sqlite3.connect(":memory:")) as db, closing(sqlite3.connect(":memory:")) as dest:
            db.execute("CREATE TABLE archive_chunks(record_id,chunk_id,value)")
            db.execute("INSERT INTO archive_chunks VALUES(0,1,'AAAA')")
            with self.assertRaises(ArchiveError): restore(db,dest)

if __name__ == "__main__":
    unittest.main()
