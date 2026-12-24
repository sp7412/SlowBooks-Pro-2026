"""Capture at entry uses the same company-scoped file store as saved records."""

from pathlib import Path

import pytest

from app.models.bills import BillPayment
from app.models.payments import Payment
from app.models.contacts import Customer, Vendor


@pytest.mark.parametrize("kind", ["payment", "bill_payment"])
def test_payment_photo_bound_atomically_and_retry_safe(
    client, db_session, seed_accounts, kind
):
    customer = Customer(name="Farm customer")
    vendor = Vendor(name="Farm vendor")
    db_session.add_all([customer, vendor])
    db_session.commit()
    route = "/api/payments" if kind == "payment" else "/api/bill-payments"
    model = Payment if kind == "payment" else BillPayment
    owner = (
        {"customer_id": customer.id} if kind == "payment" else {"vendor_id": vendor.id}
    )
    image = b"\x89PNG\r\n\x1a\ncheck-evidence"
    held = client.post(
        "/api/attachments/pending",
        files={"file": ("check-front.png", image, "image/png")},
    )
    assert held.status_code == 201, held.text
    blob_id = held.json()["id"]
    data = {
        **owner,
        "date": "2026-12-01",
        "amount": "25.00",
        "method": "check",
        "check_number": "561",
        "allocations": [],
        "pending_attachments": [blob_id],
    }
    headers = {"Idempotency-Key": "photo-" + kind}
    # An accounting validation failure must leave the pending photo reusable.
    bad_owner = {key: 999999 for key in owner}
    refused = client.post(route, json={**data, **bad_owner}, headers=headers)
    assert refused.status_code == 404, refused.text
    assert db_session.query(model).count() == 0
    response = client.post(route, json=data, headers=headers)
    assert response.status_code == 201, response.text
    record = response.json()["id"]
    retry = client.post(route, json=data, headers=headers)
    assert retry.status_code == 201, retry.text
    assert retry.json()["id"] == record
    attachments = client.get(f"/api/attachments/{kind}/{record}").json()
    assert len(attachments) == 1 and attachments[0]["filename"] == "check-front.png"
    assert attachments[0]["uploaded_at"]
    download = client.get(f"/api/attachments/download/{attachments[0]['id']}")
    assert download.status_code == 200 and download.content == image
    activity = client.get(f"/api/activity?type={kind}&id={record}").json()
    assert "check-front.png attached" in str(activity)
    count = db_session.query(model).count()
    stale = client.post(route, json={**data, "check_number": "562"})
    assert stale.status_code == 400, stale.text
    assert db_session.query(model).count() == count


def test_capture_camera_paths_present():
    root = Path(__file__).resolve().parents[1] / "app/static/js"
    utils = (root / "utils.js").read_text()
    assert 'capture="environment"' in utils
    assert "PendingFiles.add(this)" in utils
    assert "RecordAttachments.upload(this, true)" in utils
    for filename in ("payments.js", "bills.js"):
        text = (root / filename).read_text()
        assert "PendingFiles.stripHtml()" in text
        assert "pending_attachments: PendingFiles.ids()" in text
        assert "PendingFiles.saved();" in text
        assert "onClose: () => PendingFiles.discard()" in text
