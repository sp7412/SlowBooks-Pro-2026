from datetime import date
import sqlite3
import unittest

import stress_company as stress
import native_company_writer as writer
from snapshot_checks import VerificationError, check_native_report, metrics


class LogicalCompany(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        stress.generate(self.db, 204, 12, 92, date(2023, 12, 31), "services")

    def test_layout_variation(self):
        first = stress.exercise(self.db)
        second = stress.exercise(self.db, free_pages=27, chunk_size=2000)
        for result in (first, second):
            self.assertEqual(result["transactions"], 204)
            self.assertEqual(result["foreign_keys"], 4)
            self.assertEqual(result["descending_indexes"], 1)
            self.assertEqual(result["records"], 636)
            self.assertFalse(result["engine_verified"])
            self.assertTrue(result["logical_only"])
        self.assertEqual(second["free_pages"], 27)
        self.assertGreater(first["long_pages"], second["long_pages"])
        self.assertEqual(
            self.db.execute(
                "SELECT count(distinct substr(posted,1,4)) FROM entries"
            ).fetchone(),
            (2,),
        )

    def test_unbalanced_and_orphaned(self):
        for statement in (
            "UPDATE entries SET applies_to=55 WHERE entry_id=2",
            "UPDATE entries SET customer_id=15 WHERE entry_id=2",
            "UPDATE lines SET amount='0.00' WHERE entry_id=12 AND account_id=1",
            "DELETE FROM lines WHERE entry_id=4",
            "UPDATE lines SET account_id=1000 WHERE account_id=1",
        ):
            with self.subTest(statement=statement):
                self.db.execute("SAVEPOINT t")
                self.db.execute(statement)
                with self.assertRaises(ValueError):
                    stress.exercise(self.db)
                self.db.execute("ROLLBACK TO t")
                self.db.execute("RELEASE t")

    def test_refuse_foreign_key_catalog_loss(self):
        self.db.execute(
            "ALTER TABLE empty_items ADD COLUMN account_id INTEGER REFERENCES accounts(account_id) ON DELETE CASCADE"
        )
        with self.assertRaisesRegex(writer.CompanyError, "unsupported foreign key"):
            schemas = dict(stress.SCHEMA)
            schemas["empty_items"] = [
                *schemas["empty_items"],
                stress.field("account_id"),
            ]
            writer._definitions(self.db, schemas, (), False)

    def test_reject_bad_geometry(self):
        for kw in (dict(chunk_size=4056), dict(chunk_size=0), dict(free_pages=11)):
            with self.assertRaises(writer.CompanyError):
                stress.exercise(self.db, **kw)

    def test_exact_page_boundary(self):
        self.assertEqual(
            [len(g) for g in writer._groups([bytes(4062), bytes(9)])], [1, 1]
        )
        with self.assertRaises(writer.CompanyError):
            list(writer._groups([bytes(4063)]))


class Diagnostics(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        self.db.executescript("""
            CREATE TABLE a(id);
            CREATE TABLE b(id);
            CREATE TABLE _export_report(table_name,table_id,exported,failed,catalog_rows,long_incomplete);
            INSERT INTO _export_report VALUES ('a',1,0,0,0,0),('b',2,0,0,0,0);
            CREATE TABLE _forwarding_report(metric,count);
            INSERT INTO _forwarding_report VALUES ('stubs',2),('resolved',1),('unresolved',0),
                 ('duplicate_roots',0),('chunk_target_conflicts',0);
        """)

    def test_contradictions(self):
        names = {"a": ["id"], "b": ["id"]}
        self.assertEqual(check_native_report(self.db, names), 0)
        with self.assertRaises(VerificationError):
            check_native_report(self.db, {"a": ["id"]}, exact=True)
        for sql in (
            "UPDATE _export_report SET table_id=1",
            "UPDATE _export_report SET long_incomplete=NULL",
            "UPDATE _export_report SET catalog_rows=0.0",
            "UPDATE _forwarding_report SET count=3 WHERE metric='resolved'",
            "INSERT INTO _forwarding_report VALUES('unresolved',0)",
            "DELETE FROM _forwarding_report",
            "INSERT INTO _forwarding_report VALUES('cycles',1)",
        ):
            self.db.execute("SAVEPOINT t")
            self.db.execute(sql)
            with self.subTest(sql=sql), self.assertRaises(VerificationError):
                check_native_report(self.db, names)
            self.db.execute("ROLLBACK TO t")
            self.db.execute("RELEASE t")

    def test_negative_map_offset_only_for_base(self):
        self.db.executescript("""
            CREATE TABLE _allocation_report(metric,count);
            INSERT INTO _allocation_report VALUES ('map_base_delta',-1);
        """)
        self.assertEqual(metrics(self.db, "_allocation_report")["map_base_delta"], -1)
        self.db.execute("INSERT INTO _allocation_report VALUES('free_pages',-1)")
        with self.assertRaises(VerificationError):
            metrics(self.db, "_allocation_report")


class AggregateComparison(unittest.TestCase):
    def test_duplicate_changes_are_aggregated(self):
        from snapshot_checks import RecordDifference, compare_multisets

        a, b = sqlite3.connect(":memory:"), sqlite3.connect(":memory:")
        for db in (a, b):
            self.addCleanup(db.close)
            db.executescript("""
                CREATE TABLE a(id);
                INSERT INTO a VALUES(NULL),(NULL),(X'FF');
                CREATE TABLE b(id);
                INSERT INTO b VALUES('private');
            """)
        names = {"a": ["id"], "b": ["id"]}
        self.assertEqual(
            compare_multisets(a, b, names, lambda fields: tuple)["records"], 4
        )
        b.executescript("DELETE FROM a WHERE rowid=1; UPDATE b SET id='changed';")
        with self.assertRaises(RecordDifference) as caught:
            compare_multisets(a, b, names, lambda fields: tuple)
        self.assertEqual(
            caught.exception.summary,
            dict(
                record_multiset_match=False,
                native_compatible=False,
                missing_records=2,
                additional_records=1,
                differing_tables=2,
            ),
        )

    def test_no_untrusted_labels_or_conflicting_flags(self):
        from snapshot_checks import fixture_metrics

        db = sqlite3.connect(":memory:")
        self.addCleanup(db.close)
        db.executescript("""
            CREATE TABLE _allocation_report(metric,count);
            INSERT INTO _allocation_report VALUES('synthetic_fixture',1);
        """)
        self.assertEqual(fixture_metrics(db), {"synthetic_fixture": 1})
        for key in ("private", "native_candidate", "compatibility_verified"):
            db.execute("INSERT INTO _allocation_report VALUES(?,1)", (key,))
            with self.assertRaises(VerificationError):
                fixture_metrics(db)
            db.execute("DELETE FROM _allocation_report WHERE metric=?", (key,))
