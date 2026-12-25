"""Offline gate tests. Run sa17_lab.py separately for the actual reader."""

from collections import Counter
from decimal import Decimal
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace as Row
import unittest
from unittest.mock import patch, MagicMock

import sa17_preview as sa


def money(cents):
    return Row(amount=str(Decimal(cents) / 100), currency_id=0)


def complete(**fields):
    return Row(**fields, left_out=Row(rows=0, pages=0, unread_tables=0))


class ProjectionTests(unittest.TestCase):
    def test_missing_coverage(self):
        for key in ("rows", "pages", "unread_tables"):
            item = complete()
            setattr(item.left_out, key, 1)
            with self.assertRaisesRegex(sa.PreviewError, "partial_read"):
                sa._complete(item)

    def test_duplicate_identity_or_partial_pages(self):
        with self.assertRaisesRegex(sa.PreviewError, "ambiguous_id"):
            sa._map([Row(id=1), Row(id=1)])
        api = Row(transactions=lambda **kw: complete(total_count=2, rows=[]))
        with self.assertRaisesRegex(sa.PreviewError, "pagination"):
            list(sa._transactions(api, 2))

    def test_cent_precision(self):
        self.assertEqual(sa._cents(Decimal("-0.01000")), -1)
        for v in ("NaN", "Infinity", "12.345", "0.00001", "1e24"):
            with self.assertRaises(sa.PreviewError):
                sa._cents(Decimal(v))

    def test_wrong_side_amount_date_or_multiplicity(self):
        summaries = {5: Row(date=22, kind="Bill")}
        base = dict(date=22, kind="Bill", transaction_id=5, currency_id=0)
        a = dict(
            base,
            line_id=1,
            account_id=21,
            amount=Decimal(1),
            home_amount=Decimal(1),
            debit=Decimal(1),
            credit=None,
        )
        b = dict(
            base,
            line_id=2,
            account_id=22,
            amount=Decimal(-1),
            home_amount=Decimal(-1),
            debit=None,
            credit=Decimal(1),
        )

        def walk(rows):
            return sa._ledger(rows, {21, 22}, summaries, 0)

        self.assertEqual(walk([a, b]), (Counter({21: 100, 22: -100}), 2))
        failures = [
            [a, b, a],
            [a],
            [b, {**a, "date": 42}],
            [a, {**b, "account_id": 5}],
            [a, {**b, "home_amount": Decimal("0.005")}],
            [a, {**b, "credit": Decimal("0.99")}],
            [a, {**b, "debit": Decimal(1)}],
        ]
        for rows in failures:
            with self.assertRaises(sa.PreviewError):
                walk(rows)

    def test_trial_and_stored_disagreement(self):
        activity = Counter({1: 100, 2: -100})
        accounts = {
            k: Row(stored=Row(home_amount=money(n))) for k, n in activity.items()
        }
        report = Row(
            rows=[
                Row(account_id=1, balance=money(100), debit=money(100), credit=None),
                Row(account_id=2, balance=money(-100), debit=None, credit=money(100)),
            ],
            debits=money(100),
            credits=money(100),
        )
        sa._verify_trial(report, activity, accounts, 0)
        accounts[1].stored.home_amount = money(99)
        with self.assertRaisesRegex(sa.PreviewError, "account_balance"):
            sa._verify_trial(report, activity, accounts, 0)
        report.rows[1].account_id = 1
        with self.assertRaisesRegex(sa.PreviewError, "trial_reference"):
            sa._verify_trial(report, activity, accounts, 0)

    def test_reciprocal_applications_and_paid_status(self):
        invoice = Row(
            id=1,
            kind="Invoice",
            date=8,
            name_id=9,
            origin=1,
            is_paid=False,
            currency_id=0,
            open=money(30),
            total=money(50),
            damage=[],
        )
        payment = Row(
            id=2,
            kind="Payment",
            date=10,
            name_id=9,
            origin=2,
            is_paid=True,
            currency_id=0,
            open=money(0),
            total=money(20),
            damage=[],
        )
        summaries = {1: invoice, 2: payment}
        links = {
            1: complete(
                transaction_id=1,
                links=[
                    Row(
                        transaction_id=2,
                        kind="Payment",
                        date=10,
                        name_id=9,
                        amount=money(20),
                        relation="paid by",
                    )
                ],
            ),
            2: complete(
                transaction_id=2,
                links=[
                    Row(
                        transaction_id=1,
                        kind="Invoice",
                        date=8,
                        name_id=9,
                        amount=money(20),
                        relation="applied to",
                    )
                ],
            ),
        }
        company = Row(transaction=summaries.get, links=links.get)
        self.assertEqual(sa._documents(company, summaries, 0), (1, {1: 30}))
        invoice.is_paid = True
        with self.assertRaisesRegex(sa.PreviewError, "payment_state"):
            sa._documents(company, summaries, 0)
        invoice.is_paid = False
        links[1].links.clear()
        with self.assertRaisesRegex(sa.PreviewError, "asymmetric_links"):
            sa._documents(company, summaries, 0)

    def test_snapshot_refuses_alias_and_replacement(self):
        with TemporaryDirectory() as d:
            file = Path(d) / "file"
            file.write_bytes(bytes(4096))
            alias = Path(d) / "alias"
            alias.symlink_to(file)
            with patch.object(sa, "_reader") as reader:
                with self.assertRaisesRegex(sa.PreviewError, "invalid_size"):
                    sa.preview(alias)
                reader.assert_not_called()

                def replace(company, api, data):
                    other = Path(d) / "other"
                    other.write_bytes(data)
                    other.replace(file)
                    return {"sha256": sa.sha256(data).hexdigest()}

                with patch.object(sa, "_inspect", replace):
                    with self.assertRaisesRegex(sa.PreviewError, "unstable_source"):
                        sa.preview(file)
                reader.return_value.Company.from_bytes.return_value.close.assert_called_once()

    def test_reader_errors_redacted(self):
        with TemporaryDirectory() as d:
            file = Path(d) / "file"
            file.write_bytes(bytes(4096))
            api = MagicMock()
            api.Company.from_bytes.side_effect = RuntimeError("sensitive")
            with patch.object(sa, "_reader", return_value=api):
                with self.assertRaisesRegex(sa.PreviewError, "^read_failed$"):
                    sa.preview(file)
