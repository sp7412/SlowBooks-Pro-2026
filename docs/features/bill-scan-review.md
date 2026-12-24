# Reviewed bill OCR (initial increment of #1771)

The existing Enter Bill scan uses the local OCR engine and company-scoped
attachment intake. Add `?document_kind=bill` to the existing authenticated
multipart POST /api/ocr/receipt for review metadata. Receipt/default mode
is unchanged apart from an optional null field.

Bill review requires a unique normalized active vendor match. It ranks
accounts from posted (non-draft, non-void) vendor bills in the past 730 days:
distinct bills containing an account / distinct sampled bills, multiplied
by a small-sample penalty (count / 5 capped at 1) and a recency factor
(1 / (1 + days since latest / 365)). It is an evidence score, not the
probability of correctness. Split lines count once per bill/account.
Exact vendor-reference matches include draft and voided bills for review.
Printed labeled due dates and arithmetic reconciliation are suggestions.
They never change the vendor's terms or create a bill. The UI lists the
top account and score; REST returns up to five candidates and source counts.
The existing bill form and attachment workflow preserve user confirmation.

Limitations: first-page OCR only; line items and currency are not inferred,
no AI provider calls, no automatically posted bills. Existing header parser
can mistake dates; verify all fields against the original. The bill save
route remains the accounting authority. Further work: multi-page extraction,
line-level proposals and validated currency/tax extraction.
