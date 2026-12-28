# Disposable QBW accounting staging

Use only local, trusted synthetic fixtures and a private lab outside Git.
This experiment follows the separation between import review and company
changes described in [Tillhouse's migration guide](https://github.com/turbogizzmo/LocalBooks/blob/main/docs/guide/desktop-migration.md).
Its checks use the [public qbw API](https://github.com/2xf-org/qbw/tree/main/docs/python)
and the existing SlowBooks research contracts. No vendor engine has validated these fixtures.

## Run

Set up the [SA17 reader and synthetic fixtures](SA17.md) first, including the pinned sa17 package. From
`tools/qbw_research`, with FIXTURES pointing to the generated directory, run

```sh
set -eu
umask 077
export SLOWBOOKS_QBW_PREVIEW=1
lab=$(mktemp -d)
python migration_stage.py sa17 "$FIXTURES/one_currency.qbw" "$lab/demo.stage"
python migration_stage.py review "$lab/demo.stage"
python migration_stage.py rollback "$lab/demo.stage"
python migration_stage.py review "$lab/demo.stage"
python -m unittest test_migration_stage
```

The sample stages seven accounts, five journals, ten lines, one customer,
one vendor, one service item, four documents and two payment applications. A supported synthetic `.qbb` can replace the `.qbw`. Only
the company stream is examined. Backup auxiliaries are excluded. The
temporary QBW is checked and closed before the stage is published.

For an SA11 research fixture use the [private generator lab](NATIVE_COMPANY_WRITER.md)
and its patched packages. The following command verifies a fresh candidate
against the matching generator snapshot via `slowbooks_preview` before staging.
It requires both inputs, and does not accept a genuine company as the reference.

```sh
python migration_stage.py stage "$source_sqlite" "$fresh_qbw" "$lab/generator.stage"
```

## Checks and limits

- The SA17 profile requires a successful `sa17_preview.open_verified` read.
  It supports the single-currency synthetic scenario with Bank, Accounts
  Receivable, Accounts Payable, Equity, Income and Expense accounts.
  Accepted transactions are general journals, invoices, bills, customer
  payments and bill checks. Missing or additional register rows, partial
  pages, unrecognized accounts and ambiguous control postings stop staging.
- The adapter compares every account's register against stored balances and
  the counted multiset of Arrow postings, including transaction, line, account
  and exact signed cents. It checks detail and header membership separately.
  It attaches each payment to the unique control line on both sides.
  The [raw catalog walk](SA17_CATALOG.md) checks the same input digest and
  reconciles tables, columns, counts, header dates, parties, payment states
  and signed posting values before staging. It keeps both reciprocal link
  records in `source_edges` separately from normalized control endpoints.
  For example, the synthetic invoice's detail target 402 is distinct from
  its receivables control target 401. Both are preserved. Missing, asymmetric
  or ambiguous same-amount pairs stop staging. The observed link types 4
  and 6 belong to this synthetic profile. The private document review below checks a narrow
  service-item and account-line profile.
- Both profiles check account hierarchy, distinct source identities, posting
  sides, exact cents, ending balances and application endpoints.
  A duplicate candidate has the same date, kind, reference and multiset of
  account/debit/credit triples. The count measures occurrences after the first.
  All are retained. A match does not establish identity. The unmapped count
  covers records in the projection only, including applications requiring
  business-service mapping. It does not measure full source-file coverage.
- For an authorized disposable destination the optional in-process call
  `migration_stage.review_destination(path, db, kind_names)` rechecks the
  active stage and calls [the read-only destination service](../../docs/qbw-preview.md).
  Supply a clean company-scoped read transaction and an explicit mapping to
  report type labels. Roll back the database session after review. No user,
  company or posting permissions are established by the flag or stage.

## SA17 documents and subledgers

New SA17 stages also contain private records of kinds `party`, `item` and
`document`. The summary's `subledgers` object counts records and checks
without exposing party names, IDs or amounts. Older stages without these
fields still support review and discard. Regenerate them from the source to
run the new checks.

- Preserve customer and vendor IDs, names, parent references, list IDs,
  activity state, stored balances and aging buckets. Keep service item IDs,
  names, income account and list references. No destination identities are
  assigned. Contact details, payroll, inventory, tax detail, bank
  reconciliation and class or job mapping are outside the profile.
  `unsupported_scope` describes exclusions regardless of whether such records
  exist. It does not count omitted source rows.
- Keep bill, invoice, customer payment and bill-check metadata including
  number, party, dates, due date, terms, memo, total, open amount, paid state
  and supporting line details. Compare posted account, target and exact
  cents against the journal. A positive service line must have an exact
  quantity times unit rate with no rounding. Stock items, nonzero taxes,
  ambiguous line types and foreign currency stop this projection.
- Recompute settlements on both ends of each positive application. Require
  matching document and payment kinds, party identity and both control
  postings in the same control account. Reconcile open documents separately
  to each receivables and payables account across all journals. A general
  journal adjustment that leaves a balance outside the document projection
  stops staging. Unapplied payments or contradictory paid flags fail. An open
  invoice or bill needs a due date. Compute current, 1–30, 31–60, 61–90 and
  over-90-day buckets as of the last posting date. Compare the result by
  party with the reader's due-date aging report and signed stored balances.
  Vendors use credit balances in the original debit-positive convention.
- For the pinned public SA17 example both remaining amounts fall in the
  1–30-day bucket. The report contains one open invoice, one open bill,
  two overdue documents, two payments, four detail lines and two aging
  rows. No amounts or names are printed. Active-stage review repeats the
  subledger comparisons from the persisted private rows after checking
  the digest. This does not authenticate a modified database.

The stage preserves these details to facilitate review. It cannot post
documents, apply payments or create inventory movements. Discard removes
the private subledger rows in the same transaction as the journals.

## File lifecycle

Each operation emits an aggregate JSON result on success. Keep the private
SQLite `.stage` file protected like the original. It contains identifiers,
amounts, application links and source metadata. It is unencrypted. Never
accept files or serialized plans from a browser or another untrusted source.

Creation uses one SQLite transaction, reopens the private file, checks its
contents against a digest of the input projection and publishes by exclusive
hard link on the same filesystem. Choose a fresh destination. A local digest
detects accidental changes but cannot authenticate a stage. Review opens the
file read-only. Rollback deletes the private staging records under an immediate
transaction and retains the stage digest, original aggregate counts and two
timestamped audit events. It refuses repeat rollback. Deletion cannot guarantee
physical erasure on storage media. No company entries are created, posted or
reversed. Keep the original snapshot for any later reconciliation.
