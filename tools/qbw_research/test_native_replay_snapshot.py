"""Codec-independent SQLite gates before source-layout replay."""
import sqlite3
from types import SimpleNamespace
import unittest

from native_replay import replay_tables


class ReplaySnapshotTests(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        self.db.executescript("""
            CREATE TABLE entries(id, net);
            INSERT INTO entries VALUES(1, '1.25');
            CREATE TABLE empty(id);
            CREATE TABLE _export_report(table_name,table_id,exported,failed,catalog_rows,long_incomplete);
            INSERT INTO _export_report VALUES('entries',40,1,0,1,0),('empty',50,0,0,0,0);
            CREATE TABLE _forwarding_report(metric,count);
        """)
        self.forward = dict(stubs=0, resolved=0, duplicate_roots=0, unresolved=0)
        self.db.executemany("INSERT INTO _forwarding_report VALUES(?,?)",
                            dict(self.forward, chunk_target_conflicts=0).items())
        self.dataset = SimpleNamespace(
            table_owner=11, column_owner=22,
            names={11: "ISYSTAB", 22: "ISYSTABCOL", 40: "entries", 50: "empty"},
            schemas={40: [{"name": "id"}, {"name": "net"}], 50: [{"name": "id"}]},
            evidence=SimpleNamespace(counts={11: 4, 22: 3, 40: 1, 50: 0}),
            pages={100: SimpleNamespace(owner=40)},
        )

    def test_complete_inventory(self):
        self.assertEqual(replay_tables(self.db, self.dataset, self.forward),
                         {"entries": 40, "empty": 50})

    def test_truncated_or_rewritten_inventory_refused(self):
        for sql in (
            "DELETE FROM _export_report",
            "DELETE FROM _export_report WHERE table_id=40; DROP TABLE entries",
            "DELETE FROM _export_report WHERE table_id=50; DROP TABLE empty",
            "DELETE FROM entries; UPDATE _export_report SET exported=0,catalog_rows=0",
            "ALTER TABLE entries RENAME COLUMN net TO other",
            "CREATE TABLE extra(id)",
            "UPDATE _export_report SET table_id=11 WHERE table_id=40",
            "UPDATE _forwarding_report SET count=1 WHERE metric='chunk_target_conflicts'",
        ):
            with self.subTest(sql=sql):
                self.db.executescript("SAVEPOINT trial;" + sql)
                with self.assertRaises(ValueError):
                    replay_tables(self.db, self.dataset, self.forward)
                self.db.execute("ROLLBACK TO trial")
                self.db.execute("RELEASE trial")

    def test_forward_counts_must_match_independent_walk(self):
        with self.assertRaises(ValueError):
            replay_tables(self.db, self.dataset, dict(self.forward, stubs=1, resolved=1))
