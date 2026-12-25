# QBW research preview in SlowBooks

This fork-only feature is off by default. Use a disposable test company and known synthetic files. No QuickBooks Desktop edition has been verified. No part of this workflow authorizes posting or generates an export from SlowBooks.

## Inspect a test file

1. Set `SLOWBOOKS_QBW_PREVIEW=1` in the test server environment, restart, and sign in as an administrator. Open **Interoperability → QBW research preview**. The panel is unavailable in an accountant's copy. Remove the setting and restart to turn it off.
2. Choose a synthetic `.qbw` of up to 64 MiB. The browser reads the first 4 KiB locally and checks file alignment, fingerprint, format, magic, version evidence and declared page count. A matching header cannot establish the producing application or the health of the database. The two version words are displayed as observed. Files with an unknown engine version, contradictory signatures or a tagged synthetic header cannot take an offline report.
3. Optionally select the private JSON produced below. Over HTTPS or localhost the browser reads the company file locally to compare its SHA-256 with the report. A matching digest identifies the selected bytes. Anyone could fabricate the report, so every count remains an unverified claim. Changing the file clears the staging results.
4. To assess the **open SlowBooks company** separately, run **Books Check**. Its existing accrual report compares the ledger with subledgers and checks journals. Inventory uses current quantities and costs. Review differences and unchecked rows under **Reports → Books Check**. This action never compares the open company with the QBW.
5. **Download preview report** saves aggregate results and disabled capabilities. A null section means no usable result was available. No file names, hashes, names, record IDs, values or raw errors are included. Keep the reports private. Navigate away to discard the page's working state.

Neither selected file goes to the server. No decoder runs in the web process. No new file upload, privileged API, migration source, posting method, audit entry or company table is added. The existing user and company session controls access to Books Check. The preview offers no apply operation to confirm or roll back.

## Optional offline staging

Use the [private lab setup](../tools/qbw_research/NATIVE_COMPANY_WRITER.md) to patch both external packages, set the environment and create the small source and fresh image. Run this separate process in the lab with a **trusted generator snapshot** and its corresponding new file. Never use a browser-supplied SQLite database, genuine books, or production data.

```sh
python "$R/slowbooks_preview.py" "$lab/small.sqlite" "$lab/small-fresh.qbw" "$lab/small-preview.json"
```

The tool snapshots both inputs privately, runs the standalone reader in fixture mode, requires its accounting checks and compares the complete normalized multiset with the reference using `verify_discovery`. It stages that same reference via `ledger_stage` to preserve generator date representations. The latter checks source identities, account mappings, exact cents, balances and duplicate transaction and posting-line IDs. The summary requires each staged account's two source rows, journal headers, posting lines and remaining records to add up to the comparison total. Link rows remain unmapped. Failure produces no usable report. Publication uses an exclusive hard link, so the filesystem must support hard links. Keep the JSON private because it contains a digest of the test input. Dependencies are external and the browser cannot check their installation.

### Destination review in a disposable lab

For an already authorized, company-scoped test session, `slowbooks_destination.compare_destination(db, plan, kind_names)` accepts an in-memory `ledger_stage.stage` result and a reviewed mapping of source kinds to QuickBooks report labels. It requires the preview flag. The caller must hold a consistent read snapshot and roll it back after comparison. Never deserialize a plan from the browser. The browser summary explicitly leaves this check out.

The review accepts a chart match only for an active account with a unique matching number, name, account and detail types, and matching parent chain. It reuses the account model's detail rules and the journal schema's cent validation. It counts journals in closed periods, and checks eligible lines against standing whole entries from the existing Transaction Detail by Account importer. Type, reference, date and the entire multiset of account and signed amount pairs must match. One destination entry can explain at most one candidate. The comparison counts possible overlaps for review. It cannot prove identity, resolve partials, infer missing source kinds or find every transaction imported through other routes. It never opens a company, changes a ledger or commits.

Run `python -m pytest -q tests/test_qbw_preview.py tests/test_qbw_browser.py tests/test_qbw_destination.py`. Install Playwright Chromium for the browser case and use the suite's disposable `SLOWBOOKS_TEST_POSTGRES_URL` for PostgreSQL. The browser test uses a minimal synthetic header and constructed report with the actual signed-in app. These tests do not exercise the separately supplied decoder or generator.

## Integration boundaries

| Area | Existing application path and remaining work |
| --- | --- |
| Setup and access | Company selection, roles and password state come from `app/routes/auth.py`. The migration routes and role checks in `app/main.py` must still protect any future application step. |
| Imports and exports | Keep `app/routes/iif.py`, QuickBooks report CSV and the source registry in `app/routes/migration.py` separate. No native output profile has passed engine and Desktop verification. |
| Chart and journal | `app/models/accounts.py`, `account_tree`, `qb_ledger_import`, `closing_date` and `accounting.create_journal_entry` cover type rules, duplicates, closed periods and balanced postings. The preview invokes no posting path. |
| Customers, vendors and open items | Customer and vendor routes, invoice `post_invoice`, bills, payments, credit memos and vendor credits own their document and application logic. The synthetic stage cannot replace those relationships with journals. |
| Payroll, inventory, banks | Payroll needs separate permission and employee handling. Reconcile inventory through `inventory_service`, bank entries through `bank_posting` and `bank_matching`, and statement state through `reconciliation`. These records have no native mapping here. |
| Accounting and audit | `books_check` supplies the independent current-company diagnostic. A future apply step needs an explicit administrator confirmation tied to a revalidated company, source and actor, a single application transaction, duplicate protection and the existing audit hooks. |

Compared with base `7fb04f8`, upstream `release-candidate` at `e6eba271` includes inactive stock in inventory valuation and changes banking, reports and payroll. Recheck valuation against the exact target revision. This preview reads the installed Books Check results and leaves those services unchanged.

## Offline export check for a disposable test company

With the preview flag set, an authorized in-process lab caller can run
`slowbooks_source.review_source(db, end)` with the research directory on
PYTHONPATH. Supply a clean, company-scoped SQLAlchemy session in a consistent
read transaction (repeatable read on PostgreSQL) and an explicit Python date.
Roll back the caller's transaction after the test. Keep the company quiescent.

This check projects chart IDs and categories, journal IDs and dates, and
accrual posting IDs, references, debits and credits through the end date.
It checks balanced entries and compares the original decimal lines against
the existing trial balance by account, profit and loss net income, and the
three balance-sheet totals. The period starts at the earliest included entry.
Report numbers are only comparison inputs, with a conservative cent and range
check. The writer receives exact source amounts. An empty projection, missing
reference or disagreement stops the check. An in-memory SQLite projection
goes through logical construction and readback. The function returns aggregate
JSON-compatible evidence and a list of omissions. It produces no file.

This limited profile omits names, descriptions, document details, applications,
cash-basis books, subledgers and other company state. It cannot recreate a
company or authorize a migration. The tests use the existing journal service
to set up isolated examples. There is no new web route or transaction writer.

## Other offline lab workflows

The [SA17 fixture lab](../tools/qbw_research/SA17.md) and [QBB extractor](../tools/qbw_research/QBB_IMPORT.md) run separately from the browser. The [private staging adapter](../tools/qbw_research/MIGRATION_STAGE.md) records audit events, permits read-only destination comparison and can discard its own records. A [separate SDK experiment](../tools/qbw_research/SDK_EXPORT.md) transfers a reviewed batch of 1 to 25 synthetic manual journals from a disposable SlowBooks company to a copy of an existing Desktop company. It has no HTTP route. Do not pass stage data or browser input to the SDK.
