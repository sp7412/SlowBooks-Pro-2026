"""Decoded envelope storage checks independent of the external v1 codec."""
import base64
import sqlite3
import unittest

from decoded_archive import ArchiveError, VERSION, blob, restore, unpack


class RestoreTests(unittest.TestCase):
    def setUp(self):
        self.source = sqlite3.connect(":memory:")
        self.target = sqlite3.connect(":memory:")
        self.addCleanup(self.source.close)
        self.addCleanup(self.target.close)
        self.source.execute("CREATE TABLE archive_chunks(record_id,chunk_id,value)")
        self.target.executescript("CREATE TABLE original(id); BEGIN; INSERT INTO original VALUES(1)")

    def load(self, records):
        self.source.executemany("INSERT INTO archive_chunks VALUES(?,0,?)",
                                ((i, base64.b64encode(blob(r)).decode("ascii"))
                                 for i, r in enumerate(records)))

    def test_truncated_envelope_rolls_back_schema_and_data(self):
        self.load([["format", VERSION], ["table", "sample", ["id"]], ["row", [["i", "2"]]]])
        with self.assertRaises(ArchiveError):
            restore(self.source, self.target)
        self.assertEqual(self.target.execute("SELECT name FROM sqlite_master").fetchall(), [("original",)])
        self.assertEqual(self.target.execute("SELECT * FROM original").fetchall(), [(1,)])

    def test_success_does_not_commit_caller_transaction(self):
        self.load([["format", VERSION], ["table", "sample", ["id"]], ["row", [["i", "2"]]], ["end"]])
        restore(self.source, self.target)
        self.assertEqual(self.target.execute("SELECT * FROM sample").fetchall(), [(2,)])
        self.target.rollback()
        self.assertEqual(self.target.execute("SELECT * FROM original").fetchall(), [])

    def test_lossy_cell_forms_refused(self):
        for cell in (["i", 1.2], ["i", True], ["f", "7ff8000000000000"], ["b", "AB=="], "n"):
            with self.subTest(cell=cell), self.assertRaises(ArchiveError):
                unpack(cell)
