"""Standalone readback against disposable images. SQLite only creates the inputs."""
from contextlib import closing, redirect_stderr, redirect_stdout
import io
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

import verify_company_indexes as verifier

try:
    import native_company_writer as writer
    import schema11
except ModuleNotFoundError as exc:
    if exc.name not in {"qbsynth", "schema11", "verified_export", "export11"}:
        raise
    raise unittest.SkipTest("requires the generator and native reader to build test inputs") from exc


def generate(folder, sql, **kwargs):
    source, target = folder / "source.sqlite", folder / "candidate.qbw"
    with closing(sqlite3.connect(source)) as db:
        db.executescript(sql)
        db.commit()
    writer.write_company(source, target, **kwargs)
    source.unlink()
    return target


def reopen(raw):
    """Find pages solely by decoding the freshly written bytes."""
    physical = verifier.physical
    data, c7, decoded = physical.decode(raw)
    ds = verifier.resolve_dataset(data, decoded)
    pages = {pn: p.raw for pn, p in decoded.items()}
    for pn in range(1, ds.allocation.page_count):
        if pn not in pages:
            reader = (physical.read_index if data[pn*4096+0xff2] & 0xbf in (1, 3)
                      else physical.read_map)
            pages[pn] = reader(data, c7, pn)
    return ds, pages


def change(ds, pages, name, column, value):
    """Alter a non-key field of a catalog record while preserving slot validity."""
    for pn, p in ds.pages.items():
        if ds.names[p.owner] == name and p.kind == 1:
            _, row, _ = next(p.rows())
            fields = ds.schemas[p.owner]
            item = schema11._walk(row, fields, max_drop=0)
            for c in fields:
                if c["domain"] in schema11.BINARY and isinstance(item[c["name"]], str):
                    item[c["name"]] = writer.rw.text_bytes(item[c["name"]])
            item[column] = value
            replaced = [writer.rw.encode_row(item, fields)] + [r for i, r, _ in p.rows() if i]
            logical = writer.rw.encode_row_page(pn, p.owner, replaced, physical_type=p.physical_type)
            return {**pages, pn: logical}
    raise AssertionError("test record missing")


class ReopenTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        temp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(temp.cleanup)
        cls.candidate = generate(Path(temp.name), """
            CREATE TABLE orders(order_id INTEGER PRIMARY KEY, code_id INTEGER NOT NULL UNIQUE);
            CREATE TABLE lines(line_id INTEGER PRIMARY KEY, code_id INTEGER REFERENCES orders(code_id),
                               value TEXT);
            CREATE INDEX mixed ON lines(code_id ASC, line_id DESC);
            INSERT INTO orders VALUES (10,20),(11,21);
            INSERT INTO lines VALUES (1,20,'ok'),(2,NULL,'other'),(3,21,'last');
            WITH RECURSIVE n(x) AS (VALUES(4) UNION ALL SELECT x+1 FROM n WHERE x<500)
            INSERT INTO lines SELECT x, 20, 'entry' FROM n;
            UPDATE lines SET value=printf('%0800d',1) WHERE line_id=4;
        """)
        cls.raw = cls.candidate.read_bytes()
        cls.ds, cls.pages = reopen(cls.raw)

    def altered(self, pages):
        return writer.physical.encode(self.raw[:4096], pages, 23)

    def test_standalone_without_plan_source_or_sqlite(self):
        with patch.object(writer, "_plan", side_effect=AssertionError), \
             patch.object(writer.catalog, "records", side_effect=AssertionError), \
             patch.object(sqlite3, "connect", side_effect=AssertionError):
            result = verifier.validated_image(self.raw)
            r = result.report
        self.assertNotIn("orders", repr(result))
        self.assertNotIn("orders", json.dumps(r))
        self.assertTrue(r["indexes_verified"])
        self.assertFalse(r["engine_verified"] or r["source_equivalence_verified"])
        self.assertEqual((r["tables"], r["system_tables"], r["rows"]), (2, 9, 502))
        self.assertEqual((r["data_indexes"], r["descending_indexes"]), (5, 1))
        self.assertEqual((r["foreign_keys"], r["foreign_values_checked"]), (1, 499))
        self.assertGreater(r["max_depth"], 1)
        self.assertGreater(r["long_pages"], 1)
        self.assertGreater(r["index_pages"], r["leaf_pages"])

    def test_well_formed_catalog_tampering_is_rejected(self):
        for name, field, value in [
            ("ISYSIDXCOL", "sequence", 4), ("ISYSPHYSIDX", "leaf_page_count", 81),
            ("ISYSPHYSIDX", "root", 0), ("ISYSTABCOL", "object_id", 1),
            ("ISYSFKEY", "primary_index_id", 888), ("ISYSFKEY", "match_type", 8),
            ("ISYSIDX", "phys_index_id", 99), ("ISYSOBJECT", "object_type", 18),
        ]:
            with self.subTest(name=name, field=field):
                pages = change(self.ds, self.pages, name, field, value)
                altered = self.altered(pages)
                with self.assertRaises(ValueError):
                    verifier.verify_image(altered)

    def test_row_and_leaf_disagree(self):
        altered = self.altered(change(self.ds, self.pages, "orders", "order_id", 15))
        with self.assertRaisesRegex(ValueError, "unexpected key"):
            verifier.verify_image(altered)

    def test_orphan_after_reindexing_the_parent(self):
        # The parent tree remains correct for the altered records. Only the
        # independent foreign-key join can expose the now missing target.
        read = verifier.validated_image(self.raw)
        links = read.tables["ISYSFKEY"]
        ref, = links.values()
        tid, iid = ref["primary_table_id"], ref["primary_index_id"]
        pages = change(self.ds, self.pages, "orders", "code_id", 99)
        physical = read.tables["ISYSPHYSIDX"][tid, iid]
        source = [(p, slot, (99 if item["code_id"] == 20 else item["code_id"],))
                  for p, slot, item in read.records[tid]]
        tree = verifier.ix.build_index(tid, iid, (2,), source, lambda n: [physical["root"]],
                                       unique=True)
        pages.update(tree.pages)
        altered = self.altered(pages)
        with self.assertRaisesRegex(verifier.VerificationError, "unresolved foreign key value"):
            verifier.verify_image(altered)

    def test_index_and_map_corruption(self):
        for marker, position in ((5, 48), (2, 3950), (20, 3850), (21, 3800)):
            pn, page = next((pn, page) for pn, page in self.pages.items() if page[16] == marker)
            corrupt = bytearray(page)
            corrupt[position] ^= 0x40
            altered = self.altered({**self.pages, pn: bytes(corrupt)})
            with self.subTest(marker=marker), self.assertRaises(ValueError):
                verifier.verify_image(altered)

    def test_explicit_collation_and_cli(self):
        weights = {"A": 17, "a": 17, "B": 80}
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            image = generate(root, """
                CREATE TABLE items(memo TEXT, line_id INTEGER);
                INSERT INTO items VALUES ('a',3),('A',1),('B',2);
            """, indexes=[dict(table="items", name="by_code", columns=["memo","line_id"],
                              collations={"0": weights})])
            for spec in (None, {"items":{"by_code":{"0": {"A": 1}}}},
                         {"items":{"by_code":{"0": {**weights,"B": 77}}}},
                         {"items":{"by_code":{"0": weights}, "extra":{"0": weights}}}):
                with self.assertRaises(ValueError):
                    verifier.verify_company(image, collations=spec)
            config = root / "weights.json"
            config.write_text(json.dumps({"items": {"by_code":{"0": weights}}}), encoding="utf-8")
            out, err = io.StringIO(), io.StringIO()
            with redirect_stdout(out), redirect_stderr(err):
                self.assertEqual(verifier.main([str(image), "--collations", str(config)]), 0)
            self.assertEqual(json.loads(out.getvalue())["data_indexes"], 1)
            self.assertFalse(err.getvalue())
            config.write_text('{"items": {}, "items": {}}', encoding="utf-8")
            with redirect_stderr(err):
                self.assertEqual(verifier.main([str(image), "--collations", str(config)]), 1)
            self.assertFalse(json.loads(err.getvalue())["indexes_verified"])

    def test_malformed_input_refuses_without_echoing_path(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "sensitive-test-name.qbw"
            path.write_bytes(self.raw[:-1])
            out, err = io.StringIO(), io.StringIO()
            with redirect_stdout(out), redirect_stderr(err):
                self.assertEqual(verifier.main([str(path)]), 1)
            self.assertFalse(out.getvalue())
            self.assertNotIn(path.name, err.getvalue())
            self.assertFalse(json.loads(err.getvalue())["engine_verified"])


if __name__ == "__main__":
    unittest.main()
