"""Data-free tests of logical readback and refusal of damaged plans."""

from dataclasses import replace
from datetime import date, datetime
from decimal import localcontext
import sqlite3
import unittest

import native_company_writer as writer
import stress_company as stress
from logical_verify import verify


class LogicalTests(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        self.created = datetime(2026, 1, 1)
        stress.generate(self.db, 100, 10, 123, date(2024, 12, 31), "services")
        self.schemas, self.specs = writer._definitions(
            self.db, stress.SCHEMA, (), False
        )
        self.plan = writer._plan(
            self.db, self.schemas, self.specs, self.created, chunk_size=2000
        )
        _, self.pages, self.trees, self.main, self.extra, _, self.free, _ = self.plan

    def check(self):
        return verify(self.db, self.schemas, self.specs, self.created, self.plan)

    def corrupt(self, pn, offset):
        raw = self.pages[pn]
        damaged = bytearray(raw)
        damaged[offset] ^= 1
        self.pages[pn] = bytes(damaged)
        try:
            with self.subTest(pn=pn, offset=offset), self.assertRaises(ValueError):
                self.check()
        finally:
            self.pages[pn] = raw

    def test_stress(self):
        with localcontext() as ctx:
            ctx.prec = 5
            stats = self.check()
        self.assertEqual(stats["logical_rows_checked"], 320)
        self.assertEqual(stats["logical_foreign_values_checked"], 575)
        self.assertEqual(stats["logical_cells_checked"], 1440)
        self.assertEqual(stats["logical_indexes_checked"], len(self.trees))
        self.assertEqual(stats["logical_long_values_checked"], 2)
        self.assertEqual(stats["logical_pages_checked"], len(self.pages) + 1)
        self.assertEqual(
            stats["logical_index_entries_checked"],
            sum(t.row_count for t in self.trees.values()),
        )

    def test_index_audited_even_when_writer_and_plan_agree(self):
        tree = next(iter(self.trees.values()))
        damaged = bytearray(self.pages[tree.root])
        damaged[52] ^= 1
        tree.pages[tree.root] = self.pages[tree.root] = bytes(damaged)
        with self.assertRaises(ValueError):
            self.check()

    def test_coherent_but_orphaned_rows_and_trees(self):
        # The schema was checked before this edit. Rebuilding consistent trees
        # must not conceal a changed link from the separate logical audit.
        self.db.execute("UPDATE entries SET customer_id=999 WHERE entry_id=1")
        plan = writer._plan(self.db, self.schemas, self.specs, self.created)
        with self.assertRaisesRegex(ValueError, "unresolved logical foreign key"):
            verify(self.db, self.schemas, self.specs, self.created, plan)

    def test_wrong_index_statistics(self):
        key = next(iter(self.trees))
        tree = self.trees[key]
        self.trees[key] = replace(tree, key_value_count=tree.key_value_count + 1)
        with self.assertRaisesRegex(ValueError, "statistics"):
            self.check()

    def test_directory_owner_padding_and_stash(self):
        pn = min(self.main["accounts"])
        for offset in (0, 4, 6, 16, 17, 18, 20, 22, 24, 28, 1000, 4082):
            self.corrupt(pn, offset)

    def test_metadata_and_ownership(self):
        for pn, raw in self.pages.items():
            if raw[16] in (20, 21):
                self.corrupt(pn, 24)
            if raw[16] == 2:
                for offset in (20, 528, 2560, 4082):
                    self.corrupt(pn, offset)
        self.corrupt(next(iter(self.free)), 22)
        self.main["accounts"].add(next(iter(self.free)))
        with self.assertRaisesRegex(ValueError, "ownership"):
            self.check()

    def test_short_and_cyclic_chunks(self):
        pn = min(self.extra["entries"])
        raw = self.pages[pn]
        start = 28 + int.from_bytes(raw[28:30], "little")
        self.corrupt(pn, start + 2)
        self.corrupt(pn, start + 7)
        self.pages[pn] = raw[: start + 3] + pn.to_bytes(4, "little") + raw[start + 7 :]
        with self.assertRaisesRegex(ValueError, "cyclic"):
            self.check()

    def test_source_difference_without_changing_counts(self):
        self.db.execute("UPDATE lines SET amount='0.01' WHERE entry_id=1")
        with self.assertRaisesRegex(ValueError, "record differs"):
            self.check()

    def test_duplicates_binary_and_nullable_boundaries(self):
        field = stress.field
        fields = [
            field("n", 24, 1),
            field("f", 4),
            field("d", 5, 8),
            field("day", 6),
            field("t", 14, 8),
            field("money", 27, 36, scale=9),
            field("txt", 7, 500),
            field("raw", 11, 255),
        ]
        fields.extend(field(f"opt{i}", 1, 2, nullable=True) for i in range(10))
        values = (
            1,
            1.5,
            -0.0,
            "2024-02-29",
            "2024-02-29T23:59:59.999999",
            "123456789012345678901234567.123456789",
            "€\x81" * 100,
            bytes(range(255)),
            *([None, 0] * 5),
        )
        self.db.execute(
            "CREATE TABLE example(" + ",".join(c["name"] for c in fields) + ")"
        )
        self.db.executemany(
            "INSERT INTO example VALUES(" + ",".join("?" * len(fields)) + ")",
            [values, values],
        )
        schemas, specs = writer._definitions(
            self.db, dict(stress.SCHEMA, example=fields), (), False
        )
        plan = writer._plan(self.db, schemas, specs, self.created)
        stats = verify(self.db, schemas, specs, self.created, plan)
        self.assertEqual(stats["logical_rows_checked"], 322)
        self.db.execute("UPDATE example SET d=0.0 WHERE rowid=1")
        with self.assertRaisesRegex(ValueError, "record differs"):
            verify(self.db, schemas, specs, self.created, plan)


if __name__ == "__main__":
    unittest.main()
