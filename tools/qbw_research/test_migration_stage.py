"""Synthetic staging and failure cases without vendor or generator dependencies."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, nullcontext
from copy import deepcopy
import json
import os
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import migration_stage as stage
from migration_sa17 import _check_registers, _pages


def sample():
    def journal(tx):
        def line(target, account, dr, cr):
            return dict(
                source_target_id=target, source_account_id=account, debit=dr, credit=cr
            )

        lines = [
            line(tx * 10, 1, "1.20", "0"),
            line(tx * 10 + 1, 2, "0", "0.60"),
            line(tx * 10 + 2, 2, "0", "0.60"),
        ]
        return dict(
            source_transaction_id=tx,
            source_kind="General Journal",
            reference="private",
            date="2024-01-31",
            lines=lines if tx == 1 else lines[::-1],
        )

    return dict(
        format="qbw-ledger-stage-v1",
        postable=False,
        native_compatible=False,
        accounts=[dict(source_account_id=i, parent_source_id=None) for i in (1, 2)],
        journals=[journal(1), journal(2)],
        posting_lines=6,
        application_links_requiring_mapping=0,
        unmapped_tables={"abmc_transaction_link": 0, "_export_report": 3, "parties": 4},
    )


class Stage(unittest.TestCase):
    def setUp(self):
        work = TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.path = Path(work.name, "test.stage")
        scope = patch.dict(os.environ, SLOWBOOKS_QBW_PREVIEW="1")
        scope.start()
        self.addCleanup(scope.stop)
        self.plan = sample()
        self.balances = {1: -240, 2: 240}

    def create(self, links=()):
        return stage.create(self.path, self.plan, "e" * 64, self.balances, links)

    def test_duplicate_occurrences_and_rollback(self):
        report = self.create()
        self.assertEqual(report, stage.review(self.path))
        self.assertFalse(report["postable"])
        self.assertNotIn("private", json.dumps(report))
        self.assertNotIn("e" * 64, json.dumps(report))
        self.assertEqual(report["posting_lines"], 6)
        self.assertEqual(report["unmapped_projection_records"], 4)
        self.assertEqual(report["possible_duplicate_journals"], 1)
        with closing(sqlite3.connect(self.path)) as db:
            journals = [
                json.loads(data)
                for data, in db.execute(
                    "SELECT data FROM records WHERE kind='journal' ORDER BY seq"
                )
            ]
        self.assertEqual(journals, self.plan["journals"])
        rolled = stage.rollback(self.path)
        self.assertEqual(rolled, stage.review(self.path))
        self.assertEqual(
            [x["action"] for x in rolled["audit"]], ["staged", "discarded"]
        )
        with closing(sqlite3.connect(self.path)) as db:
            self.assertEqual(
                db.execute("SELECT count(*) FROM records").fetchone()[0], 0
            )
        with self.assertRaises(ValueError):
            stage.rollback(self.path)

    def test_publication_race(self):
        def publish(_):
            try:
                self.create()
            except FileExistsError:
                return False
            return True

        with ThreadPoolExecutor(max_workers=2) as pool:
            self.assertEqual(sum(pool.map(publish, range(2))), 1)
        self.assertEqual(stage.review(self.path)["state"], "staged")

    def test_malformed_or_unbalanced(self):
        for key, bad in (
            ("debit", "1.201"),
            ("debit", "NaN"),
            ("debit", 1.2),
            ("debit", "0.80"),
            ("credit", "1.20"),
            ("source_target_id", 21),
            ("source_account_id", 0),
        ):
            self.plan = sample()
            self.plan["journals"][0]["lines"][0][key] = bad
            with self.subTest(key=key, value=bad), self.assertRaises(ValueError):
                self.create()
            self.assertFalse(self.path.exists())

    def test_inconsistent_plan(self):
        for change in (
            lambda p: p.update(postable=True),
            lambda p: p.update(posting_lines=5),
            lambda p: p["accounts"][0].update(parent_source_id=1),
            lambda p: p["accounts"][0].update(parent_source_id=9),
            lambda p: p["accounts"][1].update(source_account_id=1),
            lambda p: p["journals"][1].update(source_transaction_id=1),
            lambda p: p["journals"][1].update(date="2024-02-30"),
            lambda p: p["journals"][0].update(lines=[]),
            lambda p: self.balances.update({2: 239}),
        ):
            self.plan = sample()
            change(self.plan)
            with self.assertRaises(ValueError):
                self.create()
            self.assertFalse(self.path.exists())

    def test_applications_must_resolve(self):
        self.plan.update(
            application_links_requiring_mapping=1,
            unmapped_tables={"abmc_transaction_link": 1},
        )
        link = dict(transaction_id=1, target_1_id=10, target_2_id=21, amount_amt="0.05")
        with self.assertRaises(ValueError):
            self.create()
        for key, bad in (
            ("target_1_id", 20),
            ("target_2_id", 100),
            ("transaction_id", 3),
            ("amount_amt", "0.0001"),
        ):
            with self.assertRaises(ValueError):
                self.create([{**link, key: bad}])
        self.assertEqual(self.create([link])["application_links_requiring_mapping"], 1)

    def test_paired_transaction_and_link_identity(self):
        self.plan.update(
            application_links_requiring_mapping=2,
            unmapped_tables={"abmc_transaction_link": 2},
        )
        first = dict(
            transaction_id=1,
            target_1_id=10,
            target_2_id=21,
            amount_amt="0.05",
            link_id=1,
            transaction_2_id=2,
        )
        second = dict(
            transaction_id=2,
            target_1_id=21,
            target_2_id=10,
            amount_amt="0.05",
            link_id=2,
            transaction_2_id=1,
        )
        for key, invalid in (
            ("transaction_id", 1),
            ("transaction_2_id", 2),
            ("payment_id", 2),
            ("transaction_2_id", True),
            ("payment_id", None),
            ("link_id", 1),
            ("link_id", None),
        ):
            with self.subTest(key=key, invalid=invalid), self.assertRaises(ValueError):
                self.create([first, {**second, key: invalid}])
            self.assertFalse(self.path.exists())
        self.assertEqual(
            self.create([first, second])["application_links_requiring_mapping"], 2
        )

    def test_flag_and_corruption(self):
        self.create()
        with patch.dict(os.environ, SLOWBOOKS_QBW_PREVIEW="0"):
            for op in (
                self.create,
                lambda: stage.review(self.path),
                lambda: stage.rollback(self.path),
            ):
                with self.assertRaises(PermissionError):
                    op()
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("DELETE FROM records WHERE seq=2")
        for op in (stage.rollback, stage.review):
            with self.assertRaises(ValueError):
                op(self.path)
        with closing(sqlite3.connect(self.path)) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM audit").fetchone()[0], 1)

    def test_bad_audit_labels_and_linked_discard(self):
        self.create()
        alias = self.path.with_name("alias.stage")
        os.link(self.path, alias)
        with self.assertRaises(ValueError):
            stage.rollback(alias)
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("UPDATE audit SET created='unexpected name'")
        with self.assertRaises(ValueError):
            stage.review(self.path)

    def test_rollback_refuses_other_database(self):
        with closing(sqlite3.connect(self.path)) as db:
            db.execute("CREATE TABLE records(id)")
            db.commit()
        before = self.path.read_bytes()
        with self.assertRaises(ValueError):
            stage.rollback(self.path)
        self.assertEqual(before, self.path.read_bytes())

    def test_destination_reuses_existing_service(self):
        self.create()
        session = SimpleNamespace(new=set(), dirty=set(), deleted=set())
        with patch(
            "slowbooks_destination.compare_destination",
            return_value={"postable": False},
        ) as service:
            self.assertFalse(
                stage.review_destination(self.path, session, {})["destination"][
                    "postable"
                ]
            )
            self.assertEqual(
                service.call_args.args[1]["journals"], self.plan["journals"]
            )
            stage.rollback(self.path)
            with self.assertRaises(ValueError):
                stage.review_destination(self.path, session, {})
            service.assert_called_once()


class Registers(unittest.TestCase):
    def test_arrow_and_register_membership(self):
        reg = {1: [(10, SimpleNamespace(line_id=2), 505)]}
        row = dict(transaction_id=1, account_id=10, line_id=2, home_amount=5)

        def check(rows):
            company = SimpleNamespace(
                ledger_arrow=lambda: nullcontext(
                    [SimpleNamespace(to_pylist=lambda: rows)]
                )
            )
            _check_registers(company, reg)

        from decimal import Decimal

        row["home_amount"] = Decimal("5.05000")
        check([row])
        for bad in (
            [],
            [row, row],
            [{**row, "account_id": 11}],
            [{**row, "home_amount": Decimal("5.051")}],
        ):
            with self.assertRaises(ValueError):
                check(bad)

    def test_partial_pagination(self):
        good = SimpleNamespace(rows=0, pages=0, unread_tables=0)
        page = SimpleNamespace(total_count=2, rows=[1], left_out=good)
        other = deepcopy(page)
        other.rows = [2]

        def read():
            return list(_pages(lambda offset, limit: page if offset == 0 else other))

        self.assertEqual(read(), [1, 2])
        other.left_out.pages = 1
        with self.assertRaises(ValueError):
            read()
        other.left_out = good
        other.rows = []
        with self.assertRaises(ValueError):
            read()
