# QuickBooks Desktop report comparison

Use this local tool to collect independent evidence in a licensed Windows lab when a candidate is ready for engine testing. The current automated suite uses simulated COM responses. No live QuickBooks run is asserted.

## Basic Desktop lab setup

Use a disposable Windows environment with a compatible QuickBooks Desktop edition and release, the registered Intuit Desktop SDK request processor, Python 3.10+ and pywin32 matching the COM installation. Use a known, non-sensitive test company and a newly written candidate that should represent the same books. Keep both source snapshots closed. Keep source files, temporary copies, QuickBooks logs and JSON evidence private. Never work against a production company. QuickBooks may update the test copy or create sidecar files even when the SDK issues only queries.

Run from the directory containing `quickbooks_validation.py`. Choose dates covering the intended fiscal period and the same basis on both sides. Example commands for an accrual test follow.

```powershell
python quickbooks_validation.py capture reference known.qbw known.json --start 2011-01-01 --end 2011-12-31 --basis Accrual
python quickbooks_validation.py capture candidate generated.qbw generated.json --start 2011-01-01 --end 2011-12-31 --basis Accrual
python quickbooks_validation.py compare known.qbw generated.qbw known.json generated.json
```

Each capture creates a private temporary copy and prints its path. Open only that copy in QuickBooks. Run **File → Utilities → Verify Data**. Enter `CLEAN` only after QuickBooks reports no problems. Stop on an upgrade or repair request, errors, or a failure to open. If asked to authorize access, review the application name and use an interactive session. Never authorize unattended access for this check. After the first capture, close and reopen the same test copy, run Verify Data again and confirm the result. Close the test copy before entering `CLOSED`. On an interrupted run close QuickBooks and check for a leftover temporary directory before disposing of the lab.

The tool attaches to an existing interactive session, checks the active file against the staged file before and after the request, then ends the session and closes its connection. The request contains a Host query and three General Summary report queries using qbXML 6.0. The tool has no arbitrary qbXML input, repair operation or transaction mutation. SDK warnings, unsupported response layouts and reports without monetary cells stop the comparison. An empty company may therefore require a better test fixture.

## What a basic comparison covers

The capture checks the original file digest before and after testing. Its JSON contains that digest, Desktop product/version/country, the requested dates and basis, counts and a SHA-256 of each complete canonical report. It omits raw XML, account names, amounts and SDK session tickets. The comparison checks distinct input bytes, the evidence role and associated file digest, matched host and dates, two clean operator observations and exact report agreement. It compares the trial balance, balance sheet and profit and loss reports, including their labels, account hierarchy, values and totals. Even a harmless change in headings or ordering can cause a difference requiring review. The test supplies the same period in both requests. Localized report subtitles are retained in the digest, without attempting to infer dates from prose.

Verify Data and reopening are operator attestations. The tool queries the two sessions and checks report agreement across them. Unsigned JSON cannot establish the identity of its creator. Preserve the lab record and review evidence with an independent operator. The result gives no permission to post data. It leaves separate tests for editing a transaction, saving and reopening, detailed subledgers and linked-document reconciliation, and testing additional editions and genuine fixtures. Repeat with the Cash basis as applicable.

## Intuit references

- [QuickBooks Desktop SDK Programmer's Guide](https://static.developer.intuit.com/resources/QBSDK_ProGuide.pdf), chapter 9, HostQuery and appendix D. These describe report types and basis, report row/column descriptors, the current-file session and the request processor.
- [Connections, sessions and authorizations](https://static.developer.intuit.com/output_html/qbdesktop/docs/develop/connections-sessions-and-authorizations.html)
- [Verify and rebuild data in QuickBooks Desktop](https://quickbooks.intuit.com/learn-support/en-us/help-article/damaged-data/verify-rebuild-data-quickbooks-desktop/L30pINADU_US_en_US). This validation stops on a Verify Data failure. Rebuilding a file would change the experiment.

## SQL Anywhere 11 lab control and candidate validation

Run this **before** the Desktop procedure, in a separate isolated, offline, licensed SQL Anywhere 11.0.1 lab with Python 3.11+, the personal server `dbeng11`, utilities `dbinit` and `dbvalid`, and UCA support. Use matching binaries from a trusted absolute installation directory on local storage. Confirm their exact release and license independently. Set up the vendor runtime environment first. Use a private local temporary directory, a single-user lab account and no running servers or other databases. Never supply production credentials, production files, third-party company data or a database requiring recovery.

```powershell
$bin = 'C:\Program Files\SQL Anywhere 11\Bin64'
python sqlanywhere_lab.py --bin-dir $bin
# Only for a fresh disposable candidate provisioned with authorized lab access
python sqlanywhere_lab.py --bin-dir $bin --candidate generated.qbw
```

The first command runs `dbinit` to create a temporary **empty SQL Anywhere control**. It requests 4096-byte pages, page checksums, an explicit transaction log, 1252LATIN1 and UCA collations and a new owner with an ephemeral password. The control and log are removed after the test. This initializes a generic database through the supported engine. It creates no QuickBooks schema and supplies no template bytes to the binary writer.

The second command copies an independently generated, single-file candidate. The current research writer has no provisioned database login. **Stop here if a legitimate authorized account with VALIDATE or DBA authority is unavailable.** The adapter accepts only simple ASCII lab credentials made of letters, digits, dots, underscores and hyphens. It passes options using the vendor's `@environment-variable` facility. Process environments can be visible to other programs under the same account. The adapter accepts no raw connection string, never guesses credentials and has no recovery or upgrade mode.

Both commands compare the file's 4 KiB geometry and selected header fields against research observations. A mismatch is evidence to investigate, never a reason to rewrite a header. Each runs these checks against the temporary file with fresh server and database names, a local read-only personal server and a ten-minute timeout per utility.

1. Default `dbvalid` checks tables, materialized views, keys and indexes, including row lookups.
2. A separate `dbvalid -d` checks page ownership and checksums. This option alone omits data and index validation.
3. Compare the temporary file digest after each call and the candidate source digest before and after the trial.

JSON contains aggregate comparisons and successful exit statuses or a failure stage. The adapter suppresses utility output to avoid leaking private diagnostics. Exit status zero cannot rule out warnings. Independently review vendor diagnostics on disposable copies in the private lab and stop on warnings. Check for residual server processes and temporary files after interruption. Retain the tested build, candidate digest, command results and warning review privately. No utility was available during development. The automated adapter tests simulate subprocesses.

For a separate catalog and row-count check, follow [the read-only Windows ODBC procedure](SA11_VALIDATION.md) on a newly staged copy. It needs a manually started isolated server. End the utility trials before starting this server.

### What the engine must supply

| Area | Evidence and boundary |
| --- | --- |
| Page geometry and bootstrap | The observed SA11 offsets, generated special maps and sparse allocation codec are detailed in [QBW_FORMAT.md](QBW_FORMAT.md). The control independently checks selected offsets. Root linkage, marker 21, ancillary planes and remaining metadata payloads are unknown. |
| Checksums | [SQL Anywhere 11.0.1 dbinit](https://infocenter.sybase.com/help/topic/com.sybase.help.sqlanywhere.11.0.1/dbadmin_en11/dbinit.html) documents that critical pages always have checksums, even without `-s`. Their on-disk locations and calculation remain unverified. |
| Recovery | [Backup and data recovery](https://infocenter.sybase.com/help/topic/com.sybase.help.sqlanywhere.11.0.1/dbadmin_en11/da-new-backup.html) documents the clean-shutdown check and automatic recovery. dbinit normally creates a log. Without a log, each commit causes a checkpoint. Keep checkpoint records, transaction state, database identity, log association and shutdown state engine-managed. |
| Catalogs and authorization | dbinit creates an owner via `-dba` and initializes database objects. Use supported DDL and privilege management with explicit authorization. The nine generated catalogs describe research objects only. The full required catalog set, native allocation and dbspace linkage, login state and QuickBooks application objects remain unverified. |
| Sort order | dbinit documents initialization choices for case, accents, blank padding, character set and collation. A label or a supplied weight table cannot establish the engine's ordering. Compare ordered test queries and unique constraints on a separately initialized database. |
| Independent validation | [dbvalid](https://infocenter.sybase.com/help/topic/com.sybase.help.sqlanywhere.11.0.1/dbadmin_en11/dbvalid.html) documents authority, read-only autostart, checks and exit codes. [DBF](https://infocenter.sybase.com/help/topic/com.sybase.help.sqlanywhere.11.0.1/dbadmin_en11/databasefileparameter.html) and [START](https://infocenter.sybase.com/help/topic/com.sybase.help.sqlanywhere.11.0.1/dbadmin_en11/startlineparameter.html) explain why the adapter also selects a fresh server name. No engine behavior has been verified here. |

## Controlled Desktop edit and reconciliation

After a clean engine trial, use `--acceptance` on **both** captures above with new JSON paths. Use the same `compare` command with those paths. Choose two disposable synthetic companies with populated customer, vendor and inventory subledgers. Predefine a single authorized in-period transaction with an expected change to trial balance amounts, exact posting lines, links and expected effects on every relevant report. Apply the same plan separately to each temporary copy. The SDK sends queries only.

1. After the first clean Verify Data, the tool captures six reports. The three additional reports are Customer Balance Summary, Vendor Balance Summary and Inventory Valuation Summary. Per Intuit's guide, table 9-18, omit ReportBasis on these and require the response basis None. Inventory must include quantity and monetary cells.
2. Enter the transaction manually on the displayed disposable copy, save and verify the details. A second query checks for a changed sequence of trial balance monetary cells. A changed heading alone fails.
3. Close and reopen the same temporary file, run Verify Data again and compare the persisted transaction and its applications against the test plan. A third query must match all six post-edit reports exactly.
4. Close the copy. At the final prompt, use the separate patched native reader on the closed temporary path before it is removed. Compare the result to an independent expected post-edit snapshot using [the writer verification workflow](NATIVE_COMPANY_WRITER.md). Review all changes, paid states, application links, AR/AP aging, inventory and any unsupported records. If any data is missing, uncertain or inconsistent, stop. The tool checks for changed file bytes during this read.
5. Compare the two captures. Both pre-edit and post-edit report sets must match across companies. Retain the private transaction plan and external reconciliation output for review.

The operator attests to Verify Data, the edit, persistence and native reconciliation. JSON cannot prove those actions. The SDK evidence covers report equality, without proving individual document identities, aging or transaction links. Mixed basic and controlled-edit evidence is rejected. A successful comparison leaves production compatibility and posting disabled.

## Closed SA17 readback

For **authorized synthetic inputs only**, install the pinned [SA17 dependencies](SA17.md) on Python 3.12 and enable the experimental preview. The pinned sa17 and qbw releases list Windows x64 ABI3 wheels. Installation, COM registration and actual file acceptance must still be checked on the licensed computer. Keep the lab directory and temporary storage private.

For a read-only trial, add `--native-reopen` to both capture commands. Supply absolute local fixed-drive QBW paths. After the second Verify Data and final close, the tool requires exclusive read access and compares the original to the disposable copy before cleanup. A mismatch stops capture. This option is mutually exclusive with `--acceptance`, which deliberately changes the books. The comparison command requires the same mode on both sides. Each readback checks persistence within its own file. Cross-company equivalence still requires separate tests.

For an operator-restored QBB, compare the original backup company stream with the closed QBW saved by Desktop. Run the restore separately in an isolated authorized lab. The comparator never invokes a restore, opens the live company or writes either input.

```powershell
$env:SLOWBOOKS_QBW_PREVIEW = "1"
python desktop_readback.py C:\PrivateLab\Example.qbb C:\PrivateLab\Restored.qbw
python quickbooks_validation.py capture candidate C:\PrivateLab\Restored.qbw candidate.json --start 2024-01-01 --end 2024-12-31 --basis Accrual --native-reopen
```

Either comparator input can be a QBW or a [supported QBB](QBB_IMPORT.md). The same 64 MiB input bound and single-currency [migration profile](MIGRATION_STAGE.md) apply. Exit 0 indicates equality of the compared data, 1 an incomplete comparison and 2 decoded differences. The aggregate JSON identifies identical input bytes, excluded auxiliary stream counts, mismatched table counts and missing or additional records. A changed row counts once in each direction. There is no guessed row identity. Source file paths, names, amounts and identifiers stay out of the JSON.

Each private snapshot must pass the structural catalog walk and accounting checks. The comparator uses table IDs, names, ordered column descriptors and all fields exposed by the pinned sa17 row API. Length-prefixed type tags distinguish NULL, booleans, integers, floating-point bit patterns, bytes and exact strings including numeric and temporal strings. SQLite counts repetitions of each encoded row. Scan order may change. The comparison also covers the staged accounts and ending balances, journals including their ordered splits, parties, items, documents and application edges. No record is excluded because it looks like volatile metadata. Legitimate updates to audit rows, IDs or catalog counters can therefore block equality and require investigation.

The two reads share a decoder. Equality cannot detect a systematic omission by that decoder, prove physical index correctness, validate auxiliary streams, or establish Desktop acceptance. Use [independent financial reports](DESKTOP_REPORTS.md) and [SDK journal readback](SDK_EXPORT.md) separately. Keep all evidence private.
