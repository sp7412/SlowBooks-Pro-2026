"""Negative tests for the synthetic catalog comparison. No dependency wheels."""

import unittest
from types import SimpleNamespace as NS

from sa17_catalog import compare, fingerprint, manifest, physical
from sa17_preview import PreviewError


class Catalog(unittest.TestCase):
    def setUp(self):
        self.rows = [(9, "a", 3, 4), (18, "b", 1, 0), (5, "c", 2, 7)]
        self.tables = manifest(self.rows)

    def test_order_independent_manifest_binds_every_field(self):
        digest = fingerprint(self.tables)
        self.assertEqual(digest, fingerprint(manifest(reversed(self.rows))))
        for other in ((10, "a", 3, 4), (9, "A", 3, 4), (9, "a", 2, 4), (9, "a", 3, 5)):
            self.assertNotEqual(digest, fingerprint(manifest([other] + self.rows[1:])))

    def test_reject_ambiguous_manifest(self):
        for extra in (
            (9, "z", 1, 1),
            (8, "A", 1, 1),
            (6, "x", 0, 0),
            (7, "y", 1, -1),
            (4, "x\ny", 1, 0),
        ):
            with self.subTest(extra=extra), self.assertRaises(PreviewError):
                manifest(self.rows + [extra])

    def test_omissions_remain_visible(self):
        out = compare(self.tables, ["b", "c", "a"], [(9, "a", 1)])
        self.assertEqual(out["omitted_empty"], 1)
        self.assertEqual(out["omitted_populated"], 1)
        self.assertEqual(out["rows_in_omitted_tables"], 7)
        self.assertEqual(out["secondary_column_count_disagreements"], 1)
        self.assertFalse(out["complete_agreement_proven"])

    def test_ambiguous_cross_reader_identity(self):
        for inventory in ([(9, "a", 3)] * 2, [(9, "c", 3)], [(31, "z", 2)]):
            with self.assertRaises(PreviewError):
                compare(self.tables, ["a", "b", "c"], inventory)
        with self.assertRaises(PreviewError):
            compare(self.tables, ["a", "b", "b"], [])

    def test_descriptor_and_row_disagreement(self):
        col = NS(name="id", id=1, domain=21, width=4, scale=0, nullable=False)
        definition = {
            "table_id": 2,
            "column_id": 1,
            "column_name": "id",
            "domain_id": 21,
            "width": 4,
            "scale": 0,
            "nulls": "N",
        }
        entry = {"table_id": 2, "table_name": "x", "count": 1}
        records = [NS(column_count=lambda: 1)]
        table = NS(id=2, name="x", row_count=1, columns=[col], rows=lambda: records)
        verification = NS(
            is_sound=True,
            problems=[],
            catalog_problems=0,
            unreadable_rows=0,
            unreadable_pages=0,
            differing_tables=0,
            damaged_pages=0,
            tables=1,
            rows=1,
        )
        db = NS(
            verify=lambda: verification,
            tables=lambda: [table],
            table=lambda name: NS(
                rows=lambda: [
                    NS(to_dict=lambda: entry if name == "ISYSTAB" else definition)
                ]
            ),
        )
        self.assertEqual(physical(db), {2: ("x", 1, 1)})
        definition["width"] = 8
        with self.assertRaisesRegex(PreviewError, "column_disagreement"):
            physical(db)
        definition["width"] = 4
        records.clear()
        with self.assertRaisesRegex(PreviewError, "row_count"):
            physical(db)
        verification.damaged_pages = 1
        with self.assertRaisesRegex(PreviewError, "incomplete_read"):
            physical(db)
