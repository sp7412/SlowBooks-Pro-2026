"""Catalog closure, discovery and negative checks on generated data only."""
from copy import deepcopy
from datetime import datetime
from types import SimpleNamespace
import unittest

import native_company_catalog as catalog
from native_bitmap import Bitmap, decode_bitmap, encode_bitmap
from native_index_writer import build_index
from native_row_writer import encode_row, encode_row_page

try:
    import schema11
    from page11 import Page
except ModuleNotFoundError as exc:
    if exc.name not in {"schema11", "page11"}:
        raise
    schema11 = None


class CatalogTests(unittest.TestCase):
    def setUp(self):
        # Deliberately reorder the tables so bootstrap owners are not 1, 2.
        self.schemas = {"entries": [
            dict(name="item", domain=21, width=4, scale=0, nullable=False),
            dict(name="category", domain=1, width=2, scale=0, nullable=True),
        ], **catalog.SYSTEM}
        self.main = {name: {i} for i, name in enumerate(self.schemas, 10)}
        self.extra = {"entries": {32, 46}}
        self.spec = SimpleNamespace(table="entries", columns=("category", "item"), index=1,
                                    name="by_category", primary=False, unique=False)
        rows = [(10, i, key) for i, key in enumerate([(1, 4), (1, 4), (2, 7)])]
        self.tree = build_index(1, 1, [1, 21], rows, lambda n: range(50, 50+n))
        self.args = (self.schemas, [self.spec], {"entries": len(rows)}, self.main, self.extra,
                     {(1, 1): self.tree}, 129, datetime(2025, 9, 25, 1, 23))
        self.rows = catalog.records(*self.args)

    def test_independent_inventory(self):
        for rows in self.rows.values():
            rows.reverse()
        catalog.validate_records(self.rows, *self.args)
        self.assertEqual([(r["sequence"], r["column_id"]) for r in self.rows["ISYSIDXCOL"]],
                         [(1, 1), (0, 2)])
        self.assertEqual(self.rows["ISYSPHYSIDX"][0]["key_value_count"], 2)
        self.assertEqual(self.rows["ISYSIDX"][0]["unique"], 4)
        self.assertEqual(self.rows["ISYSTAB"][-1]["count"], 3)

    def test_first_pass_allocations_and_no_indexes(self):
        args = (*self.args[:3], {}, {}, {}, *self.args[-2:])
        initial = catalog.records(*args)
        ix = initial["ISYSPHYSIDX"][0]
        self.assertEqual(ix["root"], 0)
        self.assertEqual(decode_bitmap(ix["allocation_bitmap"]).pages, set())
        with self.assertRaises(ValueError):
            catalog.validate_records(initial, *args)
        empty = (self.schemas, [], *self.args[2:5], {}, *self.args[-2:])
        result = catalog.records(*empty)
        self.assertEqual(result["ISYSPHYSIDX"], [])
        catalog.validate_records(result, *empty)

    def test_corruption(self):
        for table, key, bad in [
                ("ISYSTAB", "count", 10), ("ISYSTAB", "ext_page_count", 1),
                ("ISYSTAB", "ext_page_list", encode_bitmap(Bitmap(130, frozenset({32, 46})))),
                ("ISYSTAB", "tab_page_list", encode_bitmap(Bitmap(129, frozenset({11})))),
                ("ISYSTABCOL", "object_id", 1), ("ISYSTABCOL", "domain_id", 2),
                ("ISYSTABCOL", "nulls", "Y"), ("ISYSOBJECT", "object_type", 4),
                ("ISYSOBJECT", "creation_time", None), ("ISYSDBSPACE", "object_id", 1),
                ("ISYSDBFILE", "dbspace_id", 9), ("ISYSIDX", "unique", 1),
                ("ISYSIDX", "phys_index_id", 2), ("ISYSIDXCOL", "sequence", 1),
                ("ISYSIDXCOL", "order", "D"), ("ISYSPHYSIDX", "root", 42),
                ("ISYSPHYSIDX", "allocation_bitmap", b""), ("ISYSPHYSIDX", "depth", 0),
                ("ISYSPHYSIDX", "leaf_page_count", 3), ("ISYSPHYSIDX", "key_value_count", 3)]:
            with self.subTest(table=table, key=key), self.assertRaises(ValueError):
                changed = deepcopy(self.rows)
                changed[table][0][key] = bad
                catalog.validate_records(changed, *self.args)

    def test_duplicate_omission_or_orphan(self):
        for name in self.rows:
            with self.subTest(name=name, issue="missing"), self.assertRaises(ValueError):
                catalog.validate_records({k: v for k, v in self.rows.items() if k != name}, *self.args)
            if not self.rows[name]:
                continue
            with self.subTest(name=name, issue="empty"), self.assertRaises(ValueError):
                catalog.validate_records(dict(self.rows, **{name: []}), *self.args)
            with self.subTest(name=name, issue="duplicate"), self.assertRaises(ValueError):
                catalog.validate_records(dict(self.rows, **{name: self.rows[name]*2}), *self.args)
        self.rows["ISYSOBJECT"].append(dict(self.rows["ISYSOBJECT"][0], object_id=1000))
        for row in self.rows["ISYSTAB"]:
            if row["table_name"] == "ISYSOBJECT":
                row["count"] += 1
        with self.assertRaisesRegex(ValueError, "orphan"):
            catalog.validate_records(self.rows, *self.args)

    def test_reject_cross_claim_even_if_source_inventory_agrees(self):
        self.extra["entries"] = {self.tree.root}
        rows = catalog.records(*self.args)
        with self.assertRaisesRegex(ValueError, "conflicting page claims"):
            catalog.validate_records(rows, *self.args)

    def test_mixed_column_directions(self):
        self.spec.descending = (True, False)
        rows = catalog.records(*self.args)
        self.assertEqual([r["order"] for r in rows["ISYSIDXCOL"]], ["D", "A"])
        catalog.validate_records(rows, *self.args)
        rows["ISYSIDXCOL"][0]["order"] = "A"
        with self.assertRaises(ValueError):
            catalog.validate_records(rows, *self.args)
        for flags in [(True,), (False, 1), None]:
            self.spec.descending = flags
            with self.subTest(flags=flags), self.assertRaises(ValueError):
                catalog.records(*self.args)

    def foreign_args(self, primary=True, nullable=True):
        # Child references parent columns 3 and 1 in that order. The parent
        # is declared after the child, with a different local index ID.
        schemas = deepcopy(self.schemas)
        schemas["entries"][1]["nullable"] = nullable
        schemas["items"] = [
            dict(name="id", domain=21, width=4, scale=0, nullable=False),
            dict(name="flag", domain=19, width=1, scale=0, nullable=True),
            dict(name="kind", domain=1, width=2, scale=0, nullable=False),
        ]
        parent = SimpleNamespace(table="items", columns=("kind", "id"), index=2,
                                 name="identity", primary=primary, unique=True)
        child = deepcopy(self.spec)
        child.foreign = SimpleNamespace(table="items", columns=parent.columns, index=2)
        rows = [(25, 0, (1, 4)), (25, 1, (2, 7))]
        tree = build_index(len(schemas), 2, [1, 21], rows, lambda n: range(60, 60+n), unique=True)
        return (schemas, [child, parent], {"entries": 3, "items": 2}, {**self.main, "items": {25}},
                self.extra, {(1, 1): self.tree, (len(schemas), 2): tree}, *self.args[-2:])

    def test_foreign_key_catalog_links(self):
        self.assertEqual(catalog.PRIMARY["ISYSFKEY"], ("foreign_table_id", "foreign_index_id"))
        self.assertEqual(self.rows["ISYSFKEY"], [])
        for primary in [True, False]:
            for nullable in [True, False]:
                with self.subTest(primary=primary, nullable=nullable):
                    args = self.foreign_args(primary, nullable)
                    rows = catalog.records(*args)
                    catalog.validate_records(rows, *args)
                    self.assertEqual(rows["ISYSFKEY"], [dict(
                        foreign_table_id=1, foreign_index_id=1, primary_table_id=len(args[0]),
                        primary_index_id=2, match_type=1, check_on_commit="N", nulls="Y")])
                    self.assertEqual([(r["index_category"], r["unique"]) for r in rows["ISYSIDX"]],
                                     [(2, 4), (1, 1) if primary else (3, 2)])
                    self.assertEqual([r["primary_column_id"] for r in rows["ISYSIDXCOL"]],
                                     [3, 1, None, None])
                    raw = encode_row(rows["ISYSFKEY"][0], catalog.SYSTEM["ISYSFKEY"])
                    if schema11:
                        self.assertEqual(schema11._walk(raw, catalog.SYSTEM["ISYSFKEY"], max_drop=0),
                                         rows["ISYSFKEY"][0])

    def test_reject_foreign_key_corruption(self):
        args = self.foreign_args()
        original = catalog.records(*args)
        for name, i, column, bad in [
                ("ISYSFKEY", 0, "foreign_index_id", 2), ("ISYSFKEY", 0, "primary_table_id", 1),
                ("ISYSFKEY", 0, "primary_index_id", 3), ("ISYSFKEY", 0, "match_type", 2),
                ("ISYSFKEY", 0, "check_on_commit", "Y"), ("ISYSFKEY", 0, "nulls", "N"),
                ("ISYSIDX", 0, "index_category", 3), ("ISYSIDX", 1, "unique", 4),
                ("ISYSIDXCOL", 0, "primary_column_id", 1), ("ISYSIDXCOL", 1, "sequence", 0),
                ("ISYSIDXCOL", 2, "primary_column_id", 1), ("ISYSIDXCOL", 3, "order", "D")]:
            with self.subTest(table=name, column=column), self.assertRaises(ValueError):
                rows = deepcopy(original)
                rows[name][i][column] = bad
                catalog.validate_records(rows, *args)

    def test_reject_ineligible_foreign_keys(self):
        for change in ("nullable", "width", "missing", "nonunique", "order", "descending"):
            args = self.foreign_args(primary=False)
            child, parent = args[1]
            if change == "nullable":
                args[0]["items"][0]["nullable"] = True
            elif change == "width":
                args[0]["entries"][1]["width"] = 1
            elif change == "missing":
                child.foreign.index = 3
            elif change == "nonunique":
                parent.unique = False
            elif change == "order":
                child.foreign.columns = ("id", "kind")
            else:
                child.descending = (True, False)
            with self.subTest(change=change), self.assertRaises(ValueError):
                catalog.records(*args)

    @unittest.skipUnless(schema11, "requires native reader")
    def test_reopen_typed_rows_and_discover_bootstrap_owners(self):
        decoded = {}
        pages = []
        for tid, (name, cols) in enumerate(self.schemas.items(), 1):
            if name not in catalog.SYSTEM:
                continue
            raw = [encode_row(row, cols) for row in self.rows[name]]
            decoded[name] = [schema11._walk(r, cols, max_drop=0) for r in raw]
            for start in range(0, len(raw), 24):
                pn = len(pages) + 1
                logical = encode_row_page(pn, tid, raw[start:start+24])
                pages.append(Page(pn, logical, s7_ok=True))
        tab, col, names, schemas = schema11.discover_catalogs(pages)
        self.assertEqual((tab, col), (2, 3))
        self.assertEqual(names, dict(enumerate(self.schemas, 1)))
        self.assertEqual(schemas[1][0]["name"], "item")
        catalog.validate_records(decoded, *self.args)


if __name__ == "__main__":
    unittest.main()
