"""Read-only liquidity scenarios; the historical cash-flow statement stays unchanged."""

from collections import defaultdict
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal

from sqlalchemy import func
from sqlalchemy.orm import Session

from app.models.accounts import Account
from app.models.invoices import InvoiceStatus
from app.models.transactions import Transaction, TransactionLine
from app.services.accounting import _q
from app.services.cash_flow import _cash_balance
from app.services.contact_balances import home_amount
from app.services.currency import home_currency
from app.services.open_balances import (
    open_bills_as_of,
    open_invoices_as_of,
    unapplied_bill_payments_as_of,
    unapplied_credit_memos_as_of,
    unapplied_payments_as_of,
    unapplied_vendor_credits_as_of,
)
from app.services.payment_terms import document_due_date
from app.services.sub_customers import billed_with_parent

ZERO = Decimal("0.00")


@dataclass
class Event:
    on: date
    amount: Decimal
    kind: str
    label: str
    source_id: int | None = None
    held: bool = False
    credit_offset: Decimal = ZERO
    contact_id: int | None = None
    earliest_date: date | None = None


def _net_credits(events, credits):
    """Planning assumption: apply available credits to earliest due documents.

    Credits never constitute cash receipts. This does not apply them in the ledger.
    """
    for event in sorted(events, key=lambda e: (e.on, e.source_id)):
        available = max(ZERO, credits[event.contact_id])
        offset = min(abs(event.amount), available)
        credits[event.contact_id] -= offset
        event.credit_offset = offset
        event.amount -= offset if event.amount > 0 else -offset
    return events


def collect(db: Session, today: date, end: date):
    """Use the horizon's open documents plus already-booked future cash.

    The future posted settlements are therefore represented once, as actual
    ledger events rather than again in the outstanding amount.
    """
    bank_ids = [a.id for a in db.query(Account.id).filter(Account.bank_kind == "bank")]
    opening = _q(_cash_balance(db, bank_ids, Transaction.date <= today))
    events = []
    for txn_id, on, debit, credit in (
        db.query(
            Transaction.id,
            Transaction.date,
            func.sum(TransactionLine.debit),
            func.sum(TransactionLine.credit),
        )
        .join(TransactionLine, TransactionLine.transaction_id == Transaction.id)
        .filter(
            TransactionLine.account_id.in_(bank_ids),
            Transaction.date > today,
            Transaction.date <= end,
        )
        .group_by(Transaction.id, Transaction.date)
        .all()
    ):
        amount = _q(debit - credit)
        if amount:
            events.append(Event(on, amount, "booked", "Posted bank journal", txn_id))

    routed = billed_with_parent(db)
    ar_credits = defaultdict(Decimal)
    for cm, left in unapplied_credit_memos_as_of(db, end):
        ar_credits[routed.get(cm.customer_id, cm.customer_id)] += _q(left)
    for payment, left in unapplied_payments_as_of(db, end):
        ar_credits[routed.get(payment.customer_id, payment.customer_id)] += home_amount(
            left, payment.exchange_rate
        )
    invoices = [
        Event(
            max(today, inv.date, inv.due_date or document_due_date(db, inv)),
            home_amount(balance, inv.exchange_rate),
            "invoice",
            inv.invoice_number,
            inv.id,
            contact_id=routed.get(inv.customer_id, inv.customer_id),
        )
        for inv, balance in open_invoices_as_of(db, end)
        if inv.status != InvoiceStatus.DRAFT
    ]
    ap_credits = defaultdict(Decimal)
    for credit, left in unapplied_vendor_credits_as_of(db, end):
        ap_credits[credit.vendor_id] += _q(left)
    for payment, left in unapplied_bill_payments_as_of(db, end):
        ap_credits[payment.vendor_id] += home_amount(left, payment.exchange_rate)
    bills = [
        Event(
            max(today, bill.date, bill.due_date or document_due_date(db, bill)),
            -home_amount(balance, bill.exchange_rate),
            "bill",
            bill.bill_number,
            bill.id,
            held=bool(bill.on_hold),
            contact_id=bill.vendor_id,
            earliest_date=max(today, bill.date),
        )
        for bill, balance in open_bills_as_of(db, end)
    ]
    events += _net_credits(invoices, ar_credits) + _net_credits(bills, ap_credits)
    warnings = [
        "Scenario, not a probability or payment authorization. Bank ledger balances "
        "may differ from funds actually available.",
        "Open documents use booked home-currency amounts and due dates; available "
        "unapplied credits through the horizon are assumed to offset earliest dues.",
        "Add unbooked payroll, tax, loan, seasonal receipts, operating expenses, "
        "control-account journals and other commitments manually. Do not repeat "
        "already-booked cash or open documents.",
        "Held bills are retained as due-date obligations, not eligible early payments.",
        "Future exchange rates, bank clearing, discounts, late fees and intraday "
        "liquidity are not predicted.",
    ]
    if not bank_ids:
        warnings.append("No bank accounts in the chart; opening cash is zero.")
    if any(e.kind == "booked" for e in events):
        warnings.append(
            "Future posted bank movements included; outstanding documents "
            "are net of settlements through the horizon."
        )
    return opening, events, warnings


def project(today, days, opening, events, reserve, delay, receipt_percent):
    """Compare due-date, pay-now, and delayed/reduced receipt scenarios."""
    end = today + timedelta(days=days)
    buckets = [defaultdict(Decimal) for _ in range(3)]
    sources = []
    for event in sorted(events, key=lambda e: (e.on, e.kind, e.source_id or 0)):
        if event.on > end:
            continue
        if event.amount:
            buckets[0][event.on] += event.amount
            early = (
                (event.earliest_date or today)
                if event.kind == "bill" and not event.held
                else event.on
            )
            buckets[1][early] += event.amount
            stressed_on, stressed_amount = event.on, event.amount
            if event.amount > 0 and event.kind != "booked":
                stressed_on += timedelta(days=delay)
                stressed_amount = _q(event.amount * receipt_percent / 100)
            buckets[2][stressed_on] += stressed_amount
        sources.append(
            {
                "date": event.on.isoformat(),
                "kind": event.kind,
                "label": event.label,
                "source_id": event.source_id,
                "amount": str(_q(event.amount)),
                "held": event.held,
                "assumed_credit_offset": str(_q(event.credit_offset)),
            }
        )
    keys = ("due_date", "pay_now", "stress")
    balances = [opening] * 3
    minima = balances.copy()
    shortfalls = [today.isoformat() if opening < reserve else None] * 3
    daily = []
    for i in range(days + 1):
        on = today + timedelta(days=i)
        for j, bucket in enumerate(buckets):
            balances[j] += bucket[on]
            minima[j] = min(minima[j], balances[j])
            if balances[j] < reserve and shortfalls[j] is None:
                shortfalls[j] = on.isoformat()
        daily.append(
            {
                "date": on.isoformat(),
                **{name: str(_q(value)) for name, value in zip(keys, balances)},
            }
        )
    return {
        "opening_cash": str(_q(opening)),
        "reserve": str(_q(reserve)),
        "daily": daily,
        "events": sources,
        "scenarios": {
            name: {
                "ending_cash": str(_q(balances[j])),
                "minimum_cash": str(_q(minima[j])),
                "first_below_reserve": shortfalls[j],
            }
            for j, name in enumerate(keys)
        },
    }


def forecast(db, today, params):
    opening, events, warnings = collect(db, today, today + timedelta(days=params.days))
    events += [
        Event(
            e.date,
            e.amount if e.direction == "inflow" else -e.amount,
            "manual",
            e.label,
        )
        for e in params.events
    ]
    return {
        **project(
            today,
            params.days,
            opening,
            events,
            params.reserve,
            params.receipt_delay_days,
            params.receipt_percent,
        ),
        "as_of": today.isoformat(),
        "currency": home_currency(db),
        "warnings": warnings,
    }
