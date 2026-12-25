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


def invoice_projection():
    def line(key, acct, dr, cr):
        return dict(source_target_id=key, source_account_id=acct, debit=dr, credit=cr)

    accounts = [
        dict(source_account_id=i, parent_source_id=None, source_type=kind)
        for i, kind in enumerate(("Accounts Receivable", "Income", "Bank"), 1)
    ]
    invoice = dict(
        source_transaction_id=1,
        source_name_id=10,
        source_kind="Invoice",
        date="2025-01-01",
        reference="I",
        is_paid=False,
        open_cents=125,
        lines=[line(11, 1, "2.50", 0), line(12, 2, 0, "2.50")],
    )
    payment = dict(
        source_transaction_id=2,
        source_name_id=10,
        source_kind="Payment",
        date="2025-02-02",
        reference="P",
        is_paid=True,
        open_cents=0,
        lines=[line(21, 3, "1.25", 0), line(22, 1, 0, "1.25")],
    )
    customer = dict(
        id=10, role="customer", name="private", balance=125, aging=[0, 125, 0, 0, 0]
    )
    detail = dict(
        role="Item",
        item=5,
        quantity="0.25",
        rate="10.00",
        cents=250,
        target=12,
        account=2,
    )
    receipt = dict(
        role="Account",
        item=None,
        quantity=None,
        rate=None,
        cents=125,
        target=22,
        account=1,
    )
    docs = [
        dict(
            id=1,
            kind="Invoice",
            party=10,
            date=invoice["date"],
            number="I",
            due="2025-01-03",
            paid=False,
            total=250,
            open=125,
            control=11,
            details=[detail],
        ),
        dict(
            id=2,
            kind="Payment",
            party=10,
            date=payment["date"],
            number="P",
            due=None,
            paid=True,
            total=125,
            open=0,
            control=22,
            details=[receipt],
        ),
    ]
    sub = dict(party=[customer], item=[dict(id=5, income_account=2)], document=docs)
    plan = dict(
        format="qbw-ledger-stage-v1",
        postable=False,
        native_compatible=False,
        accounts=accounts,
        journals=[invoice, payment],
        posting_lines=4,
        application_links_requiring_mapping=1,
        unmapped_tables={"abmc_transaction_link": 1},
        subledgers=sub,
    )
    links = [
        dict(
            transaction_id=1,
            payment_id=2,
            target_1_id=11,
            target_2_id=22,
            amount_amt="1.25",
        )
    ]
    from migration_catalog import attach_links

    attach_links(
        [
            dict(
                link_id=40,
                transaction_id=1,
                transaction_2_id=2,
                target_1_id=12,
                target_2_id=22,
                amount_amt="-1.25000",
                link_type=4,
                is_t1_source_bool=False,
            ),
            dict(
                link_id=41,
                transaction_id=2,
                transaction_2_id=1,
                target_1_id=22,
                target_2_id=12,
                amount_amt="-1.25000",
                link_type=4,
                is_t1_source_bool=True,
            ),
        ],
        plan["journals"],
        links,
    )
    return plan, links


class Documents(unittest.TestCase):
    def test_reject_unpaired_source_edges(self):
        from migration_catalog import check_links, attach_links

        for field, value in (
            ("link_id", 40),
            ("target_2_id", 11),
            ("amount_amt", "-1.24"),
            ("link_type", 6),
            ("is_t1_source_bool", False),
        ):
            plan, links = invoice_projection()
            links[0]["source_edges"][1][field] = value
            with self.subTest(field=field), self.assertRaises(ValueError):
                check_links(plan["journals"], links)
        with self.assertRaises(ValueError):
            attach_links([], plan["journals"], links)

    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name) / "demo.stage"
        scope = patch.dict(os.environ, SLOWBOOKS_QBW_PREVIEW="1")
        scope.start()
        self.addCleanup(scope.stop)

    def create(self, plan, links):
        return stage.create(
            self.path,
            plan,
            "e" * 64,
            {1: -125, 2: 250, 3: -125},
            links,
            profile="sa17-register",
        )

    def test_document_retention_aging_boundary_and_discard(self):
        plan, links = invoice_projection()
        summary = self.create(plan, links)
        self.assertEqual(summary["subledgers"]["overdue_documents"], 1)
        self.assertEqual(summary["subledgers"]["aging_rows"], 1)
        self.assertIn("inventory", summary["unsupported_scope"])
        self.assertNotIn("private", json.dumps(summary))
        with closing(sqlite3.connect(self.path)) as db:
            for kind, expected in plan["subledgers"].items():
                rows = db.execute(
                    "SELECT data FROM records WHERE kind=? ORDER BY seq", (kind,)
                )
                self.assertEqual([json.loads(data) for data, in rows], expected)
        stage.rollback(self.path)
        self.assertEqual(stage.review(self.path)["state"], "discarded")
        with closing(sqlite3.connect(self.path)) as db:
            self.assertFalse(db.execute("SELECT 1 FROM records").fetchall())

    def test_reject_cross_account_application_even_when_aggregate_matches(self):
        plan, links = invoice_projection()
        plan["accounts"].append(
            dict(
                source_account_id=4,
                parent_source_id=None,
                source_type="Accounts Receivable",
            )
        )
        plan["journals"][1]["lines"][1]["source_account_id"] = 4
        plan["subledgers"]["document"][1]["details"][0]["account"] = 4
        # Together these two accounts still have the expected $1.25 debit.
        # The actual invoice control has $2.50 and the other a $1.25 credit.
        with self.assertRaises(ValueError):
            stage.create(
                self.path,
                plan,
                "e" * 64,
                {1: -250, 2: 250, 3: -125, 4: 125},
                links,
                profile="sa17-register",
            )
        self.assertFalse(self.path.exists())

    def test_reject_control_balance_outside_aging(self):
        plan, links = invoice_projection()
        plan["journals"].append(
            dict(
                source_transaction_id=3,
                source_kind="General Journal",
                date="2025-02-02",
                reference="G",
                lines=[
                    dict(source_target_id=31, source_account_id=1, debit=1, credit=0),
                    dict(source_target_id=32, source_account_id=2, debit=0, credit=1),
                ],
            )
        )
        plan["posting_lines"] += 2
        # The journal balances but its extra dollar has no open document.
        with self.assertRaises(ValueError):
            stage.create(
                self.path,
                plan,
                "e" * 64,
                {1: -225, 2: 350, 3: -125},
                links,
                profile="sa17-register",
            )
        self.assertFalse(self.path.exists())

    def test_bill_and_check_reconcile_to_credit_balance(self):
        plan, links = invoice_projection()
        plan["accounts"][0]["source_type"] = "Accounts Payable"
        plan["accounts"][1]["source_type"] = "Expense"
        sub = plan["subledgers"]
        sub["party"][0].update(role="vendor", balance=-125)
        sub["item"] = []
        sub["document"][0]["details"][0].update(
            role="Account", item=None, quantity=None, rate=None
        )
        for edge in links[0]["source_edges"]:
            edge["link_type"] = 6
        for journal, doc, kind in zip(
            plan["journals"], sub["document"], ("Bill", "Bill Pmt -Check")
        ):
            journal["source_kind"] = doc["kind"] = kind
            for line in journal["lines"]:
                line["debit"], line["credit"] = line["credit"], line["debit"]
        report = stage.create(
            self.path,
            plan,
            "e" * 64,
            {1: 125, 2: -250, 3: 125},
            links,
            profile="sa17-register",
        )
        self.assertEqual(report["subledgers"]["open_bills"], 1)
        self.assertEqual(stage.review(self.path)["state"], "staged")

    def test_reject_mismatches(self):
        cases = [
            ("party", "balance", -125),
            ("party", "aging", [0, 0, 125, 0, 0]),
            ("party", "role", "vendor"),
            ("item", "income_account", 1),
            ("document", "due", "2025-01-02"),
            ("document", "control", 12),
            ("document", "party", 17),
            ("document", "paid", True),
            ("document", "total", 252),
            ("detail", "quantity", "0.25001"),
            ("detail", "rate", "9.99999999"),
            ("detail", "target", 11),
            ("detail", "item", 99),
            ("link", "amount_amt", "1.26"),
            ("link", "target_2_id", 21),
        ]
        for group, key, value in cases:
            plan, links = invoice_projection()
            sub = plan["subledgers"]
            groups = {k: v[0] for k, v in sub.items()}
            groups.update(detail=sub["document"][0]["details"][0], link=links[0])
            groups[group][key] = value
            with self.subTest(group=group, key=key), self.assertRaises(ValueError):
                self.create(plan, links)
            self.assertFalse(self.path.exists())

    def test_review_rechecks_aging_even_with_updated_digest(self):
        self.create(*invoice_projection())
        with closing(sqlite3.connect(self.path)) as db, db:
            data = json.loads(
                db.execute("SELECT data FROM records WHERE kind='party'").fetchone()[0]
            )
            data["aging"] = [125, 0, 0, 0, 0]
            db.execute(
                "UPDATE records SET data=? WHERE kind='party'", (stage._json(data),)
            )
            summary = db.execute("SELECT summary FROM audit").fetchone()[0]
            digest = stage._digest(
                db.execute("SELECT kind,data FROM records ORDER BY seq"), summary
            )
            db.execute("UPDATE audit SET digest=?", (digest,))
        with self.assertRaises(ValueError):
            stage.review(self.path)
