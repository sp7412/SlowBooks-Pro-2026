# Camera capture at transaction entry (#1780)

On camera-enabled devices, the existing Attachments strip now has a Take
photo file input. Use it when entering an invoice, bill, sales receipt,
expense or bank register entry, and when recording a customer payment
or paying one vendor. The existing general file picker remains available.
Capture front and back as two files if needed. Images are optional and do
not substitute for verified amount, vendor/customer, check number and
account fields. Do not photograph account credentials or unrelated data.

The existing pending attachment endpoint holds the original bytes in the
active company and scopes the token to the uploading sign-in. A saved
document's activity lists attachment name, actor and time. New customer
and vendor payments accept the same `pending_attachments` ids; validation
before posting and binding inside the posting transaction means failure
cannot leave a payment without its selected evidence. Existing retry keys
still work, including requests without attachment ids. The same payment
record can be opened afterward to capture another photo. Multi-vendor
payments must attach photos to each individual payment rather than one
ambiguous batch. A cancelled form discards pending files; a slow upload
returning to a different form is discarded, not attached elsewhere.

No new vault or external OCR provider. Browser camera selection depends
on device support (desktop often opens a file chooser); use JPEG, PNG or
WebP. Original captured timestamps are not verified; the audit records
upload/attachment times, not a claimed moment of writing. Existing audit
events record attachment deletion, but the attachment bytes themselves
are not retained after deletion. Later cleared-check images from the
separate bank-statement integration (#1764) remain distinct evidence;
automatic linking across record types is a follow-up.
