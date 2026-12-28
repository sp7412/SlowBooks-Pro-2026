from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from research_lab import GEN, TOOLS, PATCHES, LabError, prepare


class Preparation(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.source = self.root / "source"
        self.source.mkdir()
        self.patches = []
        for i in range(2):
            patch = self.root / f"{i}.patch"
            patch.write_text(f"--- a/state\n+++ b/state\n@@ -1 +1 @@\n-{i}\n+{i+1}\n")
            self.patches.append(patch)

    def test_clean_partial_and_fully_patched(self):
        for i in range(3):
            with self.subTest(i=i):
                source = self.source / "state"
                source.write_text(f"{i}\n")
                dest = self.root / str(i)
                self.assertEqual(prepare(self.source, dest, self.patches), i)
                self.assertEqual(source.read_text(), f"{i}\n")
                self.assertEqual((dest / "state").read_text(), "2\n")

    def test_incompatible_does_not_leave_destination(self):
        (self.source / "state").write_text("different\n")
        with self.assertRaises(LabError):
            prepare(self.source, self.root / "out", self.patches)
        self.assertFalse((self.root / "out").exists())

    def test_patches_present(self):
        self.assertEqual({p.stem for p in PATCHES.glob("*.patch")}, set(GEN + TOOLS))

    def test_distinct_baselines_and_output_digests(self):
        from research_lab import check_legacy, check_result, digest

        for catalogs, pages, tree_pages, checker in (
            (8, 249, 72, check_legacy),
            (9, 250, 73, check_result),
        ):
            with self.subTest(catalogs=catalogs):
                # Only exercise report validation, not the missing physical codecs.
                candidate = self.root / "dummy"
                candidate.write_bytes(bytes(pages * 4096))
                summary = dict(
                    rows=11245,
                    cells=121536,
                    pages=pages,
                    index_pages=tree_pages,
                    index_entries=12069,
                    regional_maps=1,
                    catalog_passes=3,
                    tables=30,
                    system_tables=catalogs,
                    indexes=29 + catalogs,
                    data_indexes=29,
                    long_pages=2,
                    free_pages=12,
                    max_depth=2,
                    record_multiset_match=True,
                    engine_verified=False,
                    sha256=digest(candidate),
                )
                comparison = dict(
                    records=11245,
                    cells=121536,
                    tables=30,
                    record_multiset_match=True,
                    allocation_report=dict(complete_catalog_map_pairs=30 + catalogs),
                )
                checker("small", summary, comparison, candidate)
                for field, bad in (("rows", 1), ("sha256", ""), ("system_tables", 10)):
                    with self.assertRaises(LabError):
                        checker("small", {**summary, field: bad}, comparison, candidate)
                comparison["allocation_report"]["complete_catalog_map_pairs"] -= 1
                with self.assertRaises(LabError):
                    checker("small", summary, comparison, candidate)


class Coverage(unittest.TestCase):
    def setUp(self):
        import sqlite3
        from collections import namedtuple

        self.db = sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        self.db.executescript("""
            CREATE TABLE abmc_account_internal(account_id,ending_balance_amt);
            CREATE TABLE abmc_customer_internal(customer_id,end_balance_amt);
            CREATE TABLE abmc_vendor_internal(vendor_id,end_balance_amt);
            CREATE TABLE abmc_invoice_header(transaction_id,is_paid_bool);
            CREATE TABLE abmc_bill_header(transaction_id,is_paid_bool);
            INSERT INTO abmc_account_internal VALUES(1,'-1.20');
            INSERT INTO abmc_customer_internal VALUES(8,'-1.20'),(9,'0.00');
            INSERT INTO abmc_vendor_internal VALUES(10,'0.00');
            INSERT INTO abmc_invoice_header VALUES(77,0);
            INSERT INTO abmc_bill_header VALUES(78,1);
        """)
        Item = namedtuple("Item", "side transaction_id party_id open")
        self.items = [Item("AR", 77, 8, -120), Item("AP", 78, 10, 0)]

    def test_missing_or_duplicated_ledger_items(self):
        from benchmark_accounting import coverage

        self.assertEqual(coverage(self.db, self.items)["customer_open_balances"], 2)
        for items in (
            self.items[:1],
            self.items * 2,
            [self.items[0]._replace(party_id=11), self.items[1]],
        ):
            with self.assertRaises(ValueError):
                coverage(self.db, items)

    def test_omitted_header_paid_state_and_balance(self):
        from benchmark_accounting import coverage

        for sql in (
            "INSERT INTO abmc_invoice_header VALUES(79,1)",
            "INSERT INTO abmc_bill_header VALUES(78,1)",
            "UPDATE abmc_invoice_header SET is_paid_bool=1",
            "UPDATE abmc_invoice_header SET is_paid_bool=NULL",
            "UPDATE abmc_customer_internal SET end_balance_amt='-1.201'",
            "UPDATE abmc_customer_internal SET end_balance_amt='0'",
            "INSERT INTO abmc_vendor_internal VALUES(10,'0')",
        ):
            self.db.execute("SAVEPOINT t")
            self.db.execute(sql)
            with self.subTest(sql=sql), self.assertRaises(ValueError):
                coverage(self.db, self.items)
            self.db.execute("ROLLBACK TO t")
            self.db.execute("RELEASE t")
