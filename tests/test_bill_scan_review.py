from datetime import date, timedelta

from app.models.accounts import Account, AccountType
from app.models.bills import Bill, BillLine, BillStatus
from app.models.contacts import Vendor
from app.services.bill_scan_review import review_bill_scan


def test_bill_review_counts_distinct_bills_and_ignores_drafts(db_session):
    today = date.today()
    vendor = Vendor(name="Seed Supply LLC")
    other = Vendor(name="Different vendor")
    expense = Account(name="Seed", account_type=AccountType.EXPENSE)
    db_session.add_all([vendor, other, expense])
    db_session.flush()
    for num, owner, status in [
        ("A", vendor, BillStatus.UNPAID),
        ("B", vendor, BillStatus.PAID),
        ("C", vendor, BillStatus.DRAFT),
        ("D", other, BillStatus.UNPAID),
    ]:
        bill = Bill(
            bill_number=num,
            vendor_id=owner.id,
            status=status,
            date=today - timedelta(days=1),
            total=30,
        )
        db_session.add(bill)
        db_session.flush()
        db_session.add_all(
            [
                BillLine(bill_id=bill.id, account_id=expense.id, amount=15)
                for _ in range(2)
            ]
        )
    db_session.commit()
    extract = {
        "merchant": {"value": " seed supply LLC "},
        "reference": "a",
        "subtotal": "25.00",
        "tax": "5.00",
        "total": "30.00",
    }
    result = review_bill_scan(
        db_session, extract, "Due date: January 15, 2027", True, today
    )
    assert result["vendor_id"] == vendor.id
    assert result["historical_bill_count"] == 2
    assert result["account_suggestions"][0]["matching_bills"] == 2
    assert result["duplicates"][0]["number"] == "A"
    assert result["printed_due_date"] == "2027-01-15"
    assert result["amounts_reconciled"] is True
    assert result["review_required"] is True
    assert any("first page" in w for w in result["warnings"])
    assert db_session.query(Bill).count() == 4


def test_ambiguous_vendor_does_not_suggest_accounts(db_session):
    db_session.add_all([Vendor(name="Oak"), Vendor(name="OAK")])
    db_session.commit()
    result = review_bill_scan(
        db_session,
        {"merchant": {"value": "Oak"}, "total": "20", "subtotal": "10", "tax": "4"},
        "",
        False,
    )
    assert result["vendor_id"] is None
    assert result["account_suggestions"] == []
    assert result["amounts_reconciled"] is False


def test_opt_in_bill_review_in_existing_scan_endpoint(client, monkeypatch, db_session):
    from app.services import ocr_service

    db_session.add(Vendor(name="ACME OFFICE SUPPLY CO."))
    db_session.commit()
    monkeypatch.setattr(ocr_service, "tesseract_available", lambda: True)
    monkeypatch.setattr(ocr_service, "ocr_language", lambda: "eng")
    monkeypatch.setattr(
        ocr_service,
        "ocr_image_words",
        lambda data, lang=None: (
            "ACME OFFICE SUPPLY CO.\nInvoice #: 88312\nDate: 08/14/2026\n"
            "Subtotal $71.73\nTax $5.20\nTOTAL $76.93",
            [],
        ),
    )
    files = {"file": ("receipt.png", b"\x89PNG\r\n\x1a\nfake", "image/png")}
    response = client.post("/api/ocr/receipt?document_kind=bill", files=files)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["intake_id"]
    assert body["bill_review"]["review_required"]
    assert body["bill_review"]["vendor_id"] is not None
    assert client.post("/api/ocr/receipt", files=files).json()["bill_review"] is None
    assert db_session.query(Bill).count() == 0
