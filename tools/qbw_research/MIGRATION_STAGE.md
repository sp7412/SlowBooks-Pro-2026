# Disposable QBW accounting staging

Use only local, trusted synthetic fixtures and a private lab outside Git.
This experiment follows the separation between import review and company
changes described in [Tillhouse's migration guide](https://github.com/turbogizzmo/LocalBooks/blob/main/docs/guide/desktop-migration.md).
Its checks use the [public qbw API](https://github.com/2xf-org/qbw/tree/main/docs/python)
and the existing SlowBooks research contracts. No vendor engine has validated these fixtures.

## Run

Set up the [SA17 reader and synthetic fixtures](SA17.md) first. From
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

The sample stages seven accounts, five journals, ten lines and two payment
applications. A supported synthetic `.qbb` can replace the `.qbw`. Only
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
  The line association is inferred from those unique postings. The reader
  supplies the document relationship. Multiple matching applications retain
  their multiplicity. Other fields, including document items, payroll,
  inventory, taxes and auxiliary records, are outside this projection.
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
