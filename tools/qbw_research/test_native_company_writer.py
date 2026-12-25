"""End-to-end tests using only newly constructed SQLite source records."""
from contextlib import closing, redirect_stdout
from datetime import datetime
from decimal import Decimal
import io
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

try:
    import export11
    import native_company_writer as writer
except ModuleNotFoundError as exc:
    if exc.name not in ("qbsynth", "export11", "verified_export"):
        raise
    raise unittest.SkipTest("requires generator, native reader and verified export") from exc


class CompanyWriterTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name)
        self.source = self.base / "in #1.sqlite"
        self.target = self.base / "out.qbw"

    def sql(self, statements, insert=None, rows=()):
        with closing(sqlite3.connect(self.source)) as db:
            db.executescript(statements)
            if insert:
                db.executemany(insert, rows)
            db.commit()

    def write(self, **kwargs):
        before = self.source.read_bytes()
        result = writer.write_company(self.source, self.target, **kwargs)
        self.assertIs(result["engine_verified"], False)
        self.assertEqual(self.source.read_bytes(), before)
        return result

    def rejected(self, **kwargs):
        before = self.source.read_bytes()
        with self.assertRaises(ValueError):
            writer.write_company(self.source, self.target, **kwargs)
        self.assertEqual(set(self.base.iterdir()), {self.source})
        self.assertEqual(self.source.read_bytes(), before)

    def export(self):
        # Go back through the ordinary accounting reader, with no seed, source
        # rows, index definitions, schemas or generator parameters supplied.
        data, c7, _ = writer.physical.decode(self.target.read_bytes())
        output = self.base / "readback.sqlite"
        with redirect_stdout(io.StringIO()):
            export11.export(data, c7, str(output))
        db = sqlite3.connect(output)
        self.addCleanup(db.close)
        return db

    def test_primary_and_composite_indexes_split_and_export(self):
        rows = [(i, i % 7, "line " + str(i)) for i in range(1300, 0, -1)]
        self.sql("""
            CREATE TABLE lines(line_id INTEGER PRIMARY KEY, account_id INTEGER, memo TEXT);
            CREATE INDEX by_account ON lines(account_id, line_id);
            CREATE TABLE empty(item_id INTEGER PRIMARY KEY, name TEXT);
        """, "INSERT INTO lines VALUES (?,?,?)", rows)
        report = self.write(seed=93)
        self.assertEqual((report["tables"], report["rows"], report["cells"]), (2, 1300, 3900))
        self.assertGreaterEqual(report["max_depth"], 2)
        self.assertEqual(report["indexes"], len(writer.catalog.PRIMARY) + 3)
        db = self.export()
        self.assertEqual(db.execute("SELECT line_id, account_id, memo FROM lines ORDER BY line_id")
                         .fetchall(), sorted(rows))
        self.assertEqual(db.execute("SELECT count(*) FROM empty").fetchone()[0], 0)

    def test_typed_cells_nulls_dates_and_long_chain(self):
        payload = "€é–" * 1220
        self.sql("""
            CREATE TABLE journal (
                transaction_id INTEGER, transaction_date TEXT, edit_tms TEXT,
                net_amt TEXT, value TEXT, paid_bool INTEGER);
        """, "INSERT INTO journal VALUES (?,?,?,?,?,?)",
            [(5, "2024-02-29", "2024-02-29T15:59:58.123456", "-903002104031.09", payload, 1),
             (6, None, None, "0.00", "", 0), (7, None, None, None, None, None)])
        result = self.write(id_indexes=True)
        self.assertEqual((result["rows"], result["cells"]), (3, 18))
        self.assertEqual(result["indexes"], len(writer.catalog.PRIMARY) + 1)
        self.assertGreaterEqual(result["long_pages"], 2)
        rows = self.export().execute("SELECT * FROM journal ORDER BY transaction_id").fetchall()
        self.assertEqual(datetime.fromisoformat(rows[0][1]), datetime(2024, 2, 29))
        self.assertEqual(datetime.fromisoformat(rows[0][2]), datetime(2024, 2, 29, 15, 59, 58, 123456))
        self.assertEqual(Decimal(rows[0][3]), Decimal("-903002104031.09"))
        self.assertEqual(rows[0][4:], (payload, 1))
        self.assertEqual(Decimal(rows[1][3]), 0)
        self.assertEqual(rows[1][4:], ("", 0))
        self.assertEqual(rows[2], (7, None, None, None, None, None))

    def test_empty_table_deterministic_creation_and_seed(self):
        self.sql("CREATE TABLE items(item_id INTEGER PRIMARY KEY, name TEXT);")
        created = datetime(2025, 9, 19, 15, 16)
        result = self.write(seed=24, created_at=created)
        self.assertEqual((result["rows"], result["cells"], result["tables"]), (0, 0, 1))
        image = self.target.read_bytes()
        self.assertEqual(len(image) % 4096, 0)
        self.assertEqual(int.from_bytes(image[28:32], "little"), len(image) // 4096)
        delta = created - datetime(1600, 2, 29)
        self.assertEqual(int.from_bytes(image[42:46], "little"), delta.days*1440 + delta.seconds//60)
        self.target = self.base / "copy.qbw"
        self.write(seed=24, created_at=created)
        self.assertEqual(self.target.read_bytes(), image)
        self.target = self.base / "different.qbw"
        self.write(seed=42, created_at=created)
        changed = self.target.read_bytes()
        self.assertEqual(changed[:4096], image[:4096])
        self.assertNotEqual(changed[4096:], image[4096:])

    def test_explicit_schema_and_text_weights(self):
        self.sql("""CREATE TABLE custom(code TEXT, count_num INTEGER);
                    INSERT INTO custom VALUES ('a', 1), ('A', 2), ('b', 3);""")
        schema = {"custom": [
            dict(name="code", domain=7, width=12, scale=0, nullable=False),
            dict(name="count_num", domain=1, width=2, scale=0, nullable=True)]}
        index = dict(table="custom", columns=["code"], name="by_code",
                     collations={"0": {"a": 17, "A": 17, "b": 28}})
        self.rejected(schemas=schema, indexes=[dict(index, unique=True)])
        self.rejected(schemas=schema, indexes=[dict(index, collations={})])
        self.rejected(schemas={"custom": schema["custom"][::-1]})
        report = self.write(schemas=schema, indexes=[index])
        self.assertEqual(report["indexes"], len(writer.catalog.PRIMARY) + 1)
        self.assertEqual(self.export().execute("SELECT * FROM custom ORDER BY count_num").fetchall(),
                         [("a", 1), ("A", 2), ("b", 3)])

    def test_unsupported_index_kinds_leave_no_output(self):
        self.sql("CREATE TABLE lines(line_id INTEGER, amount_amt TEXT, name TEXT);")
        for sql in ("(line_id DESC)", "(name COLLATE NOCASE)", "(line_id + 1)",
                    "(amount_amt)", "(name)", "(line_id) WHERE line_id > 0"):
            with self.subTest(sql=sql):
                self.sql(f"CREATE INDEX bad_key ON lines{sql};")
                self.rejected()
                self.sql("DROP INDEX bad_key;")
        for columns in ([], ["missing"], ["line_id", "line_id"]):
            with self.subTest(columns=columns):
                self.rejected(indexes=[dict(table="lines", name="invalid", columns=columns)])

    def test_bad_source_precision_or_incomplete_report(self):
        self.sql("CREATE TABLE lines(line_id INTEGER, net_amt, edit_tms TEXT, name TEXT);")
        for amount, stamp, name in (("123.456", None, None), ("10000000000000000", None, None),
                                    (1.25, None, None), ("NaN", None, None),
                                    (1, "2020-01-01T12:00:00.1234567", None),
                                    (1, "2020-01-01T12:00:00+01:00", None),
                                    (1, None, "A"*256), (1, None, "🍂")):
            with self.subTest(amount=amount, stamp=stamp):
                self.sql("DELETE FROM lines;", "INSERT INTO lines VALUES (1,?,?,?)",
                         [(amount, stamp, name)])
                self.rejected()
        self.sql("""
            DELETE FROM lines;
            CREATE TABLE _export_report(table_name, exported, failed, catalog_rows, long_incomplete);
            INSERT INTO _export_report VALUES ('lines',0,0,NULL,0);
        """)
        self.rejected()
        self.sql("UPDATE _export_report SET catalog_rows=0, long_incomplete=1;")
        self.rejected()

    def test_no_overwrite_even_if_destination_appears_during_write(self):
        self.sql("CREATE TABLE accounts(account_id INTEGER PRIMARY KEY);")
        old = b"existing file"
        self.target.write_bytes(old)
        with self.assertRaises(ValueError):
            self.write()
        self.assertEqual(self.target.read_bytes(), old)
        self.target.unlink()
        encode = writer.physical.encode

        def concurrent(*args, **kwargs):
            image = encode(*args, **kwargs)
            self.target.write_bytes(old)
            return image

        with patch.object(writer.physical, "encode", side_effect=concurrent):
            with self.assertRaises(FileExistsError):
                self.write()
        self.assertEqual(self.target.read_bytes(), old)
        self.assertEqual(set(self.base.iterdir()), {self.source, self.target})

    def test_corrupt_physical_image_is_rejected_before_publication(self):
        self.sql("""CREATE TABLE lines(line_id INTEGER PRIMARY KEY, memo TEXT);
                    INSERT INTO lines VALUES (11,'hello'),(12,'world');""")
        encode = writer.physical.encode

        def corrupted(header, pages, seed):
            image = bytearray(encode(header, pages, seed))
            pn = next(n for n, page in pages.items() if page[16] == 5)
            # First sector contains the index page identity, marker, physical
            # ID and start of the key stream. No alternate layout is valid.
            image[pn*4096:pn*4096+512] = bytes(512)
            return bytes(image)

        with patch.object(writer.physical, "encode", side_effect=corrupted) as mocked:
            self.rejected()
            mocked.assert_called_once()

    def test_forged_value_with_valid_page_structure_rejected(self):
        self.sql("""CREATE TABLE lines(line_id INTEGER PRIMARY KEY, memo TEXT);
                    INSERT INTO lines VALUES (11,'original'),(12,'unaltered');""")
        encode = writer.physical.encode

        def replaced(header, pages, seed):
            fresh = dict(pages)
            pn, = [n for n, page in fresh.items() if b"original" in page]
            fresh[pn] = fresh[pn].replace(b"original", b"mutated!")
            return encode(header, fresh, seed)

        with patch.object(writer.physical, "encode", side_effect=replaced):
            with self.assertRaisesRegex(ValueError, r"row page [0-9]+ differs"):
                self.write()
        self.assertEqual(set(self.base.iterdir()), {self.source})

    def test_reopened_value_mismatch_blocks_publication(self):
        self.sql("""CREATE TABLE lines(line_id INTEGER, memo TEXT);
                    INSERT INTO lines VALUES (11,'same'),(11,'same'),(12,'other');""")
        export = export11.export

        def changed_counts(data, c7, out, **kwargs):
            result = export(data, c7, out, **kwargs)
            with closing(sqlite3.connect(out)) as db:
                # Preserve both the number of rows and the set of distinct
                # values, but move one occurrence from one record to another.
                db.execute("""UPDATE lines SET line_id=12, memo='other'
                              WHERE rowid=(SELECT min(rowid) FROM lines WHERE line_id=11)""")
                db.commit()
            return result

        with patch.object(export11, "export", side_effect=changed_counts):
            with self.assertRaisesRegex(ValueError, "record multiset"):
                self.write()
        self.assertEqual(set(self.base.iterdir()), {self.source})


if __name__ == "__main__":
    unittest.main()
