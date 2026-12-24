"""Explainable, non-posting suggestions for the existing OCR bill intake."""

from collections import defaultdict
from datetime import date, timedelta
from decimal import Decimal, InvalidOperation
import re
import unicodedata

from app.models.accounts import Account
from app.models.bills import Bill, BillLine, BillStatus
from app.models.contacts import Vendor
from app.services.ocr_service import parse_date


def _normal(text):
    return " ".join(unicodedata.normalize("NFKC", text or "").casefold().split())


def review_bill_scan(db, extracted, raw_text, multi_page, today=None):
    today = today or date.today()
    warnings = ["Review the original invoice and every account before saving."]
    name = extracted["merchant"]["value"]
    # Exact normalized name only; a fuzzy match is not proof of identity.
    matches = [
        vendor
        for vendor in db.query(Vendor).filter(Vendor.is_active.is_(True))
        if name and _normal(vendor.name) == _normal(name)
    ]
    vendor = matches[0] if len(matches) == 1 else None
    if not vendor:
        warnings.append("No unique active vendor match; select the vendor manually.")
    due_dates = {
        parsed
        for line in raw_text.splitlines()
        if re.match(r"^\s*(?:payment\s+)?due(?:\s+date|\s+on)?\s*[:\s]", line, re.I)
        for parsed in [parse_date(line)]
        if parsed
    }
    due_date = next(iter(due_dates)) if len(due_dates) == 1 else None
    if len(due_dates) > 1:
        warnings.append("Conflicting printed due dates; verify manually.")
    total, subtotal, tax = (extracted.get(k) for k in ("total", "subtotal", "tax"))
    reconciled = None
    if total is not None and subtotal is not None and tax is not None:
        try:
            reconciled = Decimal(total) == Decimal(subtotal) + Decimal(tax)
        except InvalidOperation:
            reconciled = False
    if reconciled is not True:
        warnings.append("Subtotal, tax and total not independently reconciled.")
    if multi_page:
        warnings.append("Only the first page was scanned; review every page.")
    duplicates = []
    suggestions = []
    sample_size = 0
    if vendor:
        reference = extracted.get("reference")
        # Include drafts and voided bills as evidence, not as automatic blocks.
        if reference:
            duplicates = [
                {"id": b.id, "number": b.bill_number, "status": b.status.value}
                for b in db.query(Bill).filter(Bill.vendor_id == vendor.id)
                if _normal(b.bill_number) == _normal(reference)
            ]
        if duplicates:
            warnings.append("A bill with this vendor and reference already exists.")
        today_start = today - timedelta(days=730)
        samples = (
            db.query(Bill.id, Bill.date, BillLine.account_id, Account.name)
            .join(BillLine, BillLine.bill_id == Bill.id)
            .join(Account, Account.id == BillLine.account_id)
            .filter(
                Bill.vendor_id == vendor.id,
                Bill.status.notin_([BillStatus.DRAFT, BillStatus.VOID]),
                Bill.date >= today_start,
                Bill.date <= today,
                Account.is_active.is_(True),
                BillLine.amount > 0,
            )
            .distinct()
            .all()
        )
        # Count distinct documents, not the number of split lines.
        seen = defaultdict(dict)
        names = {}
        for bill_id, on, account_id, account_name in samples:
            seen[account_id][bill_id] = on
            names[account_id] = account_name
        sample_size = len({bill_id for docs in seen.values() for bill_id in docs})
        for account_id, docs in seen.items():
            count = len(docs)
            recent = max(docs.values())
            # Weight support, frequency and recency; explicitly not a probability.
            score = (
                (count / sample_size)
                * min(count / 5, 1)
                * (1 / (1 + (today - recent).days / 365))
            )
            suggestions.append(
                {
                    "account_id": account_id,
                    "account_name": names[account_id],
                    "matching_bills": count,
                    "last_seen": recent.isoformat(),
                    "confidence": round(score, 3),
                }
            )
        suggestions.sort(key=lambda item: (-item["confidence"], item["account_id"]))
    if not suggestions:
        warnings.append("Insufficient account history; choose accounts manually.")
    return {
        "review_required": True,
        "vendor_id": vendor.id if vendor else None,
        "printed_due_date": due_date,
        "amounts_reconciled": reconciled,
        "duplicates": duplicates,
        "historical_bill_count": sample_size,
        "account_suggestions": suggestions[:5],
        "warnings": warnings,
        "limitations": "Header/total extraction only; no currency inference or line-item extraction.",
    }
