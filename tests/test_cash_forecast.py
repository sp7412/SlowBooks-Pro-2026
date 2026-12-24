"""Forecasts are scenario calculations, never ledger writes."""

from collections import defaultdict
from datetime import date, timedelta
from decimal import Decimal

from app.models.accounts import Account, AccountType
from app.models.bills import Bill, BillStatus
from app.models.contacts import Customer, Vendor
from app.models.invoices import Invoice, InvoiceStatus
from app.models.transactions import Transaction, TransactionLine
from app.services.cash_forecast import Event, _net_credits, project


def test_three_scenarios_with_held_bill_stress_and_reserve():
    today = date(2026, 1, 1)
    events = [
        Event(today + timedelta(days=2), Decimal("500"), "invoice", "AR", 1),
        Event(today + timedelta(days=4), Decimal("-800"), "bill", "AP", 2),
        Event(today + timedelta(days=5), Decimal("-100"), "bill", "held", 3, held=True),
        Event(today + timedelta(days=6), Decimal("300"), "booked", "bank", 4),
        Event(today + timedelta(days=7), Decimal("1000"), "manual", "grain"),
    ]
    r = project(today, 7, Decimal("1000"), events, Decimal("350"), 3, 50)
    assert r["scenarios"]["due_date"]["ending_cash"] == "1900.00"
    assert r["scenarios"]["pay_now"]["minimum_cash"] == "200.00"
    assert r["scenarios"]["pay_now"]["first_below_reserve"] == today.isoformat()
    assert r["scenarios"]["stress"]["ending_cash"] == "650.00"
    assert r["scenarios"]["stress"]["minimum_cash"] == "200.00"


def test_credit_assumptions_do_not_create_cash_or_cross_contacts():
    today = date(2026, 1, 1)
    events = [
        Event(today, Decimal("-100"), "bill", "a", 1, contact_id=8),
        Event(today, Decimal("-40"), "bill", "b", 2, contact_id=9),
        Event(today + timedelta(days=2), Decimal("-80"), "bill", "c", 3, contact_id=8),
    ]
    net = _net_credits(events, defaultdict(Decimal, {8: Decimal("150")}))
    assert [x.amount for x in net] == [0, -40, -30]
    assert [x.credit_offset for x in net] == [100, 0, 50]


def _journal(db, bank, other, on, amount):
    txn = Transaction(date=on, source_type="journal")
    db.add(txn)
    db.flush()
    db.add_all(
        [
            TransactionLine(
                transaction_id=txn.id, account_id=bank.id, debit=amount, credit=0
            ),
            TransactionLine(
                transaction_id=txn.id, account_id=other.id, debit=0, credit=amount
            ),
        ]
    )


def test_forecast_api_ledger_open_documents_manual_events_and_no_writes(
    client, db_session
):
    today = date.today()
    bank = Account(
        name="Farm checking", account_type=AccountType.ASSET, bank_kind="bank"
    )
    equity = Account(name="Farm equity", account_type=AccountType.EQUITY)
    customer = Customer(name="Grain elevator")
    vendor = Vendor(name="Seed merchant")
    db_session.add_all([bank, equity, customer, vendor])
    db_session.flush()
    _journal(db_session, bank, equity, today, Decimal("1000"))
    _journal(db_session, bank, equity, today + timedelta(days=3), Decimal("50"))
    db_session.add_all(
        [
            Invoice(
                invoice_number="INV1",
                customer_id=customer.id,
                status=InvoiceStatus.PARTIAL,
                date=today,
                due_date=today + timedelta(days=2),
                total=500,
                balance_due=300,
                amount_paid=200,
                exchange_rate=1,
            ),
            Invoice(
                invoice_number="INV-DRAFT",
                customer_id=customer.id,
                status=InvoiceStatus.DRAFT,
                date=today,
                due_date=today,
                total=999,
                balance_due=999,
            ),
            Bill(
                bill_number="B1",
                vendor_id=vendor.id,
                status=BillStatus.UNPAID,
                date=today,
                due_date=today + timedelta(days=4),
                total=400,
                balance_due=400,
                exchange_rate=1,
            ),
            Bill(
                bill_number="B-DRAFT",
                vendor_id=vendor.id,
                status=BillStatus.DRAFT,
                date=today,
                total=999,
                balance_due=999,
            ),
            Bill(
                bill_number="B-FUTURE",
                vendor_id=vendor.id,
                status=BillStatus.UNPAID,
                date=today + timedelta(days=5),
                due_date=today + timedelta(days=7),
                total=20,
                balance_due=20,
                exchange_rate=1,
            ),
        ]
    )
    db_session.commit()
    before = db_session.query(Transaction).count()
    response = client.get("/api/reports/cash-forecast?days=10&reserve=700")
    assert response.status_code == 200, response.text
    r = response.json()
    assert r["opening_cash"] == "1000.00"
    assert r["scenarios"]["due_date"]["ending_cash"] == "930.00"
    assert r["scenarios"]["pay_now"]["minimum_cash"] == "600.00"
    assert r["daily"][0]["pay_now"] == "600.00"
    assert r["daily"][5]["pay_now"] == "930.00"
    assert {e["label"] for e in r["events"]} == {
        "INV1",
        "B1",
        "B-FUTURE",
        "Posted bank journal",
    }
    body = {
        "days": 10,
        "events": [
            {
                "date": (today + timedelta(days=6)).isoformat(),
                "direction": "outflow",
                "amount": "50.13",
                "label": "Fuel",
            }
        ],
    }
    response = client.post("/api/reports/cash-forecast", json=body)
    assert response.status_code == 200, response.text
    assert response.json()["scenarios"]["due_date"]["ending_cash"] == "879.87"
    assert db_session.query(Transaction).count() == before
    body["events"].append(body["events"][0])
    assert client.post("/api/reports/cash-forecast", json=body).status_code == 422
    assert client.get("/api/reports/cash-forecast?days=181").status_code == 422
    assert (
        client.post("/api/reports/cash-forecast", json={"reserve": "-1"}).status_code
        == 422
    )
