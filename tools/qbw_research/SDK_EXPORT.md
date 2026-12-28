# SDK journal export to an authorized test copy

This is a narrow **Windows lab experiment**. QuickBooks Desktop writes a reviewed batch of 1 to 25 general journals into a copy of an existing disposable company. It does not exercise the independent QBW writer. All automated tests use simulated SDK responses. No live success, standalone QBW creation, full company export or production support is claimed.

## Prepare the experiment

1. Use a private Windows account and a local fixed disk with a private directory that supports hard links. Use licensed US Desktop with qbXML 7.0 and 6.0 support, the Intuit Request Processor registered, Python 3.12 and matching pywin32. Keep all sources, working files, crosswalks, output and diagnostics private. Stop any background synchronizers and unrelated Desktop sessions.
2. Use two **synthetic** companies only. The authorized Desktop base must be a closed, disposable, single-file QBW with no recovery, upgrade, synchronization or attachment dependencies. Use single currency, ordinary active accounts, an open posting period and populated trial balance, profit and loss and balance sheet reports over the test period. Keep the original closed. Plan the expected effects of each journal and the batch independently, including account balances, debits, credits and profit. A fixture with no monetary report cells will fail.
3. In an isolated SlowBooks test company, use the normal authorized journal workflow to create **1 to 25** manual journals in the chosen period. Every transaction in that company must qualify. A date outside the inclusive period stops the whole run. For each journal use a unique reference starting with SB followed by 1 to 9 uppercase ASCII letters or digits. Require 2 to 50 nonzero, balanced exact-cent lines posted on both accounting bases, with at least two mapped accounts per journal. The batch must have a nonzero net change on at least one account. This is an experiment limit so the report check can observe a change. Each line must be below one billion currency units. Allow only ordinary bank, income, expense, other income and other expense accounts. Jobs, classes, adjustments, controls, party and document links, reconciliation, specialized line dimensions and imported journals are excluded. Descriptions, memos, audit metadata and user identities are omitted.
4. Review a one-to-one map from each participating SlowBooks integer account ID to the intended existing Desktop Account ListID. Verify the full name, purpose, type and currency on both sides with an independent operator. Type checks cannot determine whether a valid ID points to the intended account. Record the transaction, expected changes, authorized operator and procedure privately. The tool has no access to the user's migration permissions. The caller is responsible for company selection, administrator authorization and the consistent read transaction. There is no web entry point.

## Run in the trusted lab

Put the checkout root and `tools/qbw_research` on PYTHONPATH and set both `SLOWBOOKS_QBW_PREVIEW=1` and `SLOWBOOKS_QBW_SDK_LAB=1` only for the lab process. Use a fresh, clean, authorized session with the SlowBooks test company quiescent and a consistent read snapshot. Use repeatable read on PostgreSQL. The following call requires your own reviewed identifiers and file paths. Never construct the crosswalk or pass a database session from a browser request.

```python
import sdk_export

try:
    # Private preflight, including trial balance, net income and balance-sheet checks.
    plan = sdk_export.prepare_batch(db, start_date, end_date, reviewed_account_map)
    # Review privately before proceeding. Never print or log the plan.
    evidence = sdk_export.export_batch_lab(
        db, start_date, end_date, reviewed_account_map, closed_lab_base,
        new_output_path, reviewed=plan,
    )
finally:
    db.rollback()
```

The returned tuple is ordered by journal date and source transaction ID. Review all projected dates, references, target ListIDs, amounts and directions privately before invoking export. The adapter reprojects the source in the caller's consistent read session and requires the exact reviewed tuple. Keep that snapshot alive throughout. It cannot detect a later change outside the snapshot or certify that the operator reviewed the intended company. The single-journal functions `prepare(db, day, accounts)` and `export_lab(db, day, accounts, source, destination)` continue to require exactly one eligible journal on that date.

The two path arguments must be absolute local QBW paths. Choose a new output path. The caller's rollback ends the read transaction in SlowBooks. It cannot reverse an SDK write.

- Enter `LAB` only for this authorized trial. Open **only** the displayed temporary copy in single-user mode. Authorize interactive access only. Stop for any upgrade, repair, corruption, authorization or recovery concern. Run **Verify Data** manually before entering `CLEAN`.
- The adapter checks active file identity around requests, interactive US host evidence, three baseline accrual reports and the target account list. All references must be absent before any write. Enter `POST` for a single entry, or `POST N` with the exact count for a batch (for example, `POST 2`), only after independently verifying every journal, the map and authorization. After approval, the adapter rechecks every mapped account before the first write. The reference query runs again before each add. This check can detect an existing reference, but cannot enforce uniqueness across other writers. Keep this trial exclusive.
- Each journal is sent once with a separate JournalEntryAdd request using the reviewed ListIDs. Desktop must return distinct transaction IDs. The adapter compares the returned transaction and a separate TxnID query to the exact date, reference and multiset of debit and credit lines, including repeated lines. Report scope spans the first through last journal dates. The adapter requires exact trial balance movements for every account and exact changes in Net Income on both statements. See the report requirements below. Save, close and reopen the same copy, then repeat **Verify Data** and enter `CLEAN` only if clean. The adapter repeats every transaction query and compares the three complete canonical reports to their post-edit values.
- Independently check the exact expected report effects and journal details. Close the copy before entering `CLOSED`. File closure is tested with an exclusive read. The adapter checks the base digest and publishes only the changed single QBW via an exclusive hard link. No sidecars are exported. Keep evidence private. Reopen the published output separately, repeat Verify Data and reconcile it with an independent native read before drawing any compatibility conclusion. See [Desktop validation](QUICKBOOKS_VALIDATION.md).
- **On failure, stop.** SDK calls are sequential. A later conflict or rejection can leave earlier journals in the working copy. The adapter abandons the entire trial before publishing and never sends compensating entries. An interrupted, rejected or ambiguous response after dispatch may still indicate that the edit took effect. Do not retry that copy. Close Desktop, inspect temporary directories and discard the trial and sidecars privately. A cleanup failure can occur even after publication, so also check the destination. Start a new authorized trial only from a verified clean base. Never replace an existing company.

## Report requirements

Use one open fiscal year, standard English US layouts, and a base with **every mapped account already visible** on the accrual trial balance for the test period. The adapter reads each target’s AccountRet FullName by ListID, checks that the names are distinct and present in the baseline report, and repeats the lookup after confirmation. Renames, missing targets and ambiguous names block the first edit.

The shared [Desktop report parser](desktop_reports.py) uses typed Debit and Credit columns and the account RowData full name. The trial balance must have a balanced TOTAL row and exactly one row per reported account. The adapter adds every reviewed debit and subtracts every reviewed credit in integer cents from that account’s opening report value. It requires the exact resulting account set and balances, including unchanged accounts. The balance sheet and profit and loss statement must each contain an unambiguous Net Income amount. Its expected change is the sum of non-bank credits less non-bank debits for this restricted account profile. Only the change is compared because the two statements can have different opening periods.

A layout the parser cannot establish, an omitted zero-balance row, a fiscal closing adjustment, or a one-cent mismatch can stop publication. These are conservative lab assumptions, pending verification on licensed Desktop. The evidence flags `trial_balance_deltas_verified` and `net_income_deltas_verified` describe the checked changes only. Other statement line movements, completeness of the base company and business meaning of the account map still require independent review. No private account names, balances or report XML are returned.

## Evidence and reproduction

From `tools/qbw_research` run `python -m unittest -v test_sdk_export` for simulated SDK tests. From the checkout root with SlowBooks test dependencies run `python -m pytest -q tests/test_qbw_sdk_export.py` for projection checks using the real journal posting service. Set the suite's disposable SLOWBOOKS_TEST_POSTGRES_URL to include PostgreSQL alongside SQLite. The simulated tests cover full batch preflight, declined or mismatched confirmation, late reference conflicts, reused IDs, inactive or renamed targets after approval, balanced but incorrect trial balances, independent statement discrepancies, one-cent differences under reduced decimal precision, altered splits after reopen and publication races. SQLite and PostgreSQL tests exercise source selection through real posting services, without dispatch. Verify Data, licensing, correct account mapping, the operator's report reconciliation and human authorization remain external obligations.

- [Intuit JournalEntryAdd sample](https://github.com/IntuitDeveloper/QBXML_SDK_Samples/blob/86c1f9b9b8af90664ee7a8dc80ef6a83a0c0ed67/xmlfiles/legacy/JournalEntryAddRq.xml) for the request structure.
- [Intuit SDK Programmer's Guide](https://static.developer.intuit.com/resources/QBSDK_ProGuide.pdf) for single-user sessions, interactive HostQuery, request IDs, ListID references, report queries (chapter 9, pages 109–110 and table 9-19), and status code 1 for no match.
- [Published JournalEntryQuery schema](https://github.com/consolibyte/quickbooks-php/blob/cb366d880f6b86bc8ae39fadb7ea0e30d47bbd2c/data/schema/JournalEntryQuery.xml) and [AccountQuery schema](https://github.com/consolibyte/quickbooks-php/blob/cb366d880f6b86bc8ae39fadb7ea0e30d47bbd2c/data/schema/AccountQuery.xml) cross-checked for field order and response shape. No vendor samples or third-party schema files are bundled.

## Optional native verification before publication

For an eligible [single-currency SA17 lab company](SA17.md), pass `native_readback=True` to `export_batch_lab` alongside the reviewed tuple. Install the pinned qbw and sa17 wheels in the Windows environment first. This adds a strict check to the SDK procedure and requires flat, uniquely named accounts. It defaults off because other Desktop versions and unsupported companies may be unreadable by this profile.

Before the first write, the adapter stages the closed trial privately, binds each SDK ListID to the exact active account name and type, rejects existing references and computes the expected ending balances. After the SDK queries, save, reopen, second Verify Data and close, it stages the saved copy anew. It requires unchanged prior journals, account metadata, parties, items, documents and application links. New general journals must match every reviewed date, reference and signed split including repeated splits. Additional party or memo information on a new split fails the check. The file digest is checked again before publication. Failure after a write requires discarding the disposable trial. The result flag `native_projection_checked` covers only this projection. SDK IDs and native IDs are separate namespaces. Unmapped fields and tables are outside this check.

### Offline regression

After the generator build in [SA17.md](SA17.md), run the following with the same Rust toolchain and dependency cache.

```sh
export SLOWBOOKS_QBW_PREVIEW=1
"$py" "$R/sdk_readback_lab.py" "$lab/qbw" "$lab/fixtures"
(cd "$R" && "$py" -m unittest -v test_sdk_export test_sdk_readback test_desktop_readback)
```

The lab copies the pinned public Rust source into a temporary directory. It generates a one-customer rename with identical balances and a separate company with one extra journal and updated balances. The first must disagree in exactly one raw row and one projected party. The second must agree with the independently specified two-line batch. The original checkout and company are unchanged. This tests the reader and comparison logic without COM or Desktop.
