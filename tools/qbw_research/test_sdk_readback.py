"""Closed SDK journal comparison without a live Desktop or private data."""

from collections import Counter
from copy import deepcopy
from datetime import date
import unittest

from quickbooks_validation import ValidationError
from sdk_export import Journal
import sdk_readback as native


class JournalTests(unittest.TestCase):
    def setUp(self):
        accounts = {
            i: dict(
                account=dict(
                    parent_source_id=None, name=name, source_type=kind, inactive=False
                ),
                ending_cents=0,
            )
            for i, name, kind in [(1, "Checking", "Bank"), (2, "Sales", "Income")]
        }
        self.before = accounts, {10: dict(reference="existing")}, Counter({"party": 2})
        self.after = deepcopy(self.before)
        self.after[0][1]["ending_cents"] = -100
        self.after[0][2]["ending_cents"] = 100
        self.batch = (
            Journal(
                date(2025, 1, 3),
                "SB1",
                (("Debit", "A", 100), ("Credit", "B", 50), ("Credit", "B", 50)),
                (("A", "Bank"), ("B", "Income")),
            ),
        )
        self.names = dict(A="Checking", B="Sales")
        self.plan = native.expected(self.before, self.batch, self.names)
        self.lines = [
            dict(
                source_account_id=i,
                source_name_id=None,
                description=None,
                debit=d,
                credit=c,
            )
            for i, d, c in [(2, "0", "0.50"), (1, "1", "0"), (2, "0", "0.50")]
        ]
        self.after[1][11] = dict(
            reference="SB1",
            source_kind="General Journal",
            source_name_id=None,
            date="2025-01-03",
            lines=self.lines,
        )

    def test_duplicate_split_and_net(self):
        native.check(self.before, self.after, self.plan)
        self.lines.pop()
        self.lines[0]["credit"] = "1.00"
        with self.assertRaises(ValidationError):
            native.check(self.before, self.after, self.plan)

    def test_unrelated_edits(self):
        for modify in [
            lambda a: a[0][2].update(ending_cents=99),
            lambda a: a[1][10].update(reference="changed"),
            lambda a: a[2].update(["party"]),
            lambda a: a[1][11].update(date="2025-02-03"),
            lambda a: a[1][11]["lines"][0].update(source_name_id=1),
        ]:
            after = deepcopy(self.after)
            modify(after)
            with self.assertRaises(ValidationError):
                native.check(self.before, after, self.plan)

    def test_conflicting_targets(self):
        for change in [
            dict(inactive=True),
            dict(parent_source_id=1),
            dict(source_type="Expense"),
            dict(name="Checking"),
        ]:
            before = deepcopy(self.before)
            before[0][2]["account"].update(change)
            with self.assertRaises(ValidationError):
                native.expected(before, self.batch, self.names)
