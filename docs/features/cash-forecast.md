# Cash flow forecast (issue #1770)

Reports → Cash Flow Forecast compares the next 30, 60, 90 or 180 days.
The opening amount is the posted general ledger balance of chart accounts
marked as bank accounts, not the live available balance from a bank.

Three scenarios:

* **Pay by due date:** outstanding invoices and vendor bills use their saved
  due dates (overdue balances fall today). Bills on hold are still obligations.
* **Pay eligible bills early:** the same cash amounts, but bills within the
  horizon are modeled on the later of today or their future document date
  as applicable (never before the document date); held bills retain their due
  dates. Compare minimum cash and the reserve breach rather than only the
  ending cash. This is not an instruction to execute payments.
* **Stress:** positive unbooked receipts are reduced by the selected
  percentage and delayed by the selected number of days. Already posted
  transactions and obligations are unchanged. Receipts falling after the
  horizon are not counted.

The report uses the existing open-document services as of the horizon and
includes future-dated **posted** bank journal movements in that horizon
so a future posted payment is not also modeled as unpaid. Transfers between
bank accounts net to zero. Proposed credit offsets use unapplied credits
and payments by customer (including billed-with-parent customers) or vendor,
earliest dues first. This is a planning assumption, not an allocation in
the ledger. Future credits can affect modeled earlier due dates; verify
timing if future-dated credits exist. Source rows disclose assumed offsets.

Examples of **unbooked** events to add manually (home currency):

```text
2027-01-15, inflow, 12000, Corn delivery
2027-01-25, outflow, 3500, Seed deposit
2027-02-01, outflow, 8000, Operating loan installment
```

Do not repeat transactions or balances the report already includes. Recurring
unposted rent, payroll, tax payments, loan principal/interest, agricultural
seasonality, card settlements, unapplied deposits that are not cash and
control-account journal obligations are not automatically scheduled. Reported
open documents use their booked home currency rate; no FX forecast.
No cash movements, accounting postings, tax elections or payment approvals
are made; assumptions are not stored. The comparison is not a probability
model or a guarantee of available funds. Same-day totals do not model
intraday timing, interest, discounts, or penalties.

## Native REST

Authenticated existing company scope:

* GET /api/reports/cash-forecast?days=90&reserve=5000&receipt_delay_days=14&receipt_percent=80
* POST /api/reports/cash-forecast — same options as JSON fields, plus
  `events` (up to 200), each with `date`, `direction` (inflow/outflow),
  cent-precision positive `amount`, `label`. Standard write-role authorization
  is required for this read-only POST; read-only tokens can use GET.

Both return daily cash paths, scenario summaries, currency, source
document IDs, credit offsets and warnings. Money is returned as decimal
strings. The API refuses duplicate manual events, invalid ranges and dates
outside the horizon. Only the active company database is queried.

Future follow-ups: schedule templates, projected recurrence engine, cash
receipt timing derived from history, verified bank available balances,
due-date-aware credits and settlements, and granular authorized source links.
