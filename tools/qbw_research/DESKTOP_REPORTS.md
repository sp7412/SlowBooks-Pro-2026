# Compare an SA17 projection with Desktop reports

The experimental reader and QuickBooks can interpret the same postings differently. This lab compares named rows in memory and prints only counts. It cannot authorize posting, establish binary compatibility, or replace [the full Desktop acceptance procedure](QUICKBOOKS_VALIDATION.md).

## Offline checks

Follow [SA17 setup](SA17.md) to create the public synthetic example and set `R`, `py` and `lab`. Run from the repository root.

```sh
(cd "$R" && "$py" -m unittest -v test_desktop_reports)
"$py" "$R/test_desktop_reports.py" "$lab/fixtures/one_currency.qbw"
```

The second command runs the verified reader against the generated file. Its comparison target is a hand-authored **simulated** SDK response for that example. The expected 22 rows comprise seven trial balance rows, eight balance sheet rows, three profit and loss rows, two customer balances including the total and two vendor balances including the total. Neither command opens Desktop. No Windows run has established that Desktop accepts this synthetic file or returns the assumed report layouts.

## Licensed Windows lab

Use only an authorized, trusted synthetic test company on a private fixed drive, with a local private temporary directory. Close the source first. Install the pinned [SA17 reader](SA17.md), pywin32, the registered Intuit Request Processor and licensed US Desktop with qbXML 7.0 support. If the reader is unavailable for that Windows environment, the live comparison cannot run there. Never use production books or accept a repair or upgrade.

```powershell
python tools/qbw_research/desktop_reports.py C:\PrivateLab\Synthetic.qbw --parties
```

1. The verified projection must pass before a Desktop session is requested. Open only the temporary file shown by the command, in single-user mode.
2. Run Verify Data. Enter `CLEAN` only after a clean result. The shared SDK session identifies itself as the SlowBooks disposable journal lab. This command sends only host and summary queries. It checks the active file identity before and after the calls.
3. At the prompt close the disposable company before pressing Enter. The command checks exclusive access to the copy and the original digest. Keep the interactive terminal private. No XML, account names, values or company hashes appear in the JSON.

Exit 0 indicates a match within the selected reports. Exit 1 indicates different, missing or extra rows. Exit 2 indicates refusal or an unavailable comparison. Omit `--parties` for only the three financial statements. Inventory, independent transaction edits, reopening and full catalog equivalence are outside this comparison.

## Evidence and limits

The [Intuit SDK Programmer's Guide](https://static.developer.intuit.com/resources/QBSDK_ProGuide.pdf), chapter 9, describes report descriptors and sparse cells. Pages 109–110 illustrate a qualified account identity with a shorter display label. This parser uses the qualified identity and accepts the exact final component as the display label. Monetary values use integer cents without rounding. Debit and credit follow column roles regardless of order. A missing opposite side contributes zero. The trial must balance and both totals must agree with its detail rows.

The following layout assumptions remain provisional until checked on licensed Desktop. Use one home currency and a single fiscal year. The accrual window runs from fiscal year start through the last transaction. Customer and vendor summary queries omit the basis and compare outstanding amounts grouped by party. The implementation expects English labels, exact names, flat account sections, one Label column and either Debit and Credit or one Amount column. It requires statement detail and final totals, and compares recognized intermediate subtotals when present. It refuses ambiguous identities, duplicate labels, blank data lines and unsupported columns. Unknown monetary rows count as extra. Account numbering, nested statements, localization, additional zero balances and alternate labels may prevent a match. Treat discrepancies as investigation items.
