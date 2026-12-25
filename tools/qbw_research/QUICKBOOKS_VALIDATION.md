# QuickBooks Desktop report comparison

Use this local tool to collect independent evidence in a licensed Windows lab when a candidate is ready for engine testing. The current automated suite uses simulated COM responses. No live QuickBooks run is asserted.

## Lab setup

Use a disposable Windows environment with a compatible QuickBooks Desktop edition and release, the registered Intuit Desktop SDK request processor, Python 3.10+ and pywin32 matching the COM installation. Use a known, non-sensitive test company and a newly written candidate that should represent the same books. Keep both source snapshots closed. Keep source files, temporary copies, QuickBooks logs and JSON evidence private. Never work against a production company. QuickBooks may update the test copy or create sidecar files even when the SDK issues only queries.

Run from the directory containing `quickbooks_validation.py`. Choose dates covering the intended fiscal period and the same basis on both sides. Example commands for an accrual test follow.

```powershell
python quickbooks_validation.py capture reference known.qbw known.json --start 2011-01-01 --end 2011-12-31 --basis Accrual
python quickbooks_validation.py capture candidate generated.qbw generated.json --start 2011-01-01 --end 2011-12-31 --basis Accrual
python quickbooks_validation.py compare known.qbw generated.qbw known.json generated.json
```

Each capture creates a private temporary copy and prints its path. Open only that copy in QuickBooks. Run **File → Utilities → Verify Data**. Enter `CLEAN` only after QuickBooks reports no problems. Stop on an upgrade or repair request, errors, or a failure to open. If asked to authorize access, review the application name and use an interactive session. Never authorize unattended access for this check. After the first capture, close and reopen the same test copy, run Verify Data again and confirm the result. Close the test copy before entering `CLOSED`. On an interrupted run close QuickBooks and check for a leftover temporary directory before disposing of the lab.

The tool attaches to an existing interactive session, checks the active file against the staged file before and after the request, then ends the session and closes its connection. The request contains a Host query and three General Summary report queries using qbXML 6.0. The tool has no arbitrary qbXML input, repair operation or transaction mutation. SDK warnings, unsupported response layouts and reports without monetary cells stop the comparison. An empty company may therefore require a better test fixture.

## What a passing result covers

The capture checks the original file digest before and after testing. Its JSON contains that digest, Desktop product/version/country, the requested dates and basis, counts and a SHA-256 of each complete canonical report. It omits raw XML, account names, amounts and SDK session tickets. The comparison checks distinct input bytes, the evidence role and associated file digest, matched host and dates, two clean operator observations and exact report agreement. It compares the trial balance, balance sheet and profit and loss reports, including their labels, account hierarchy, values and totals. Even a harmless change in headings or ordering can cause a difference requiring review. The test supplies the same period in both requests. Localized report subtitles are retained in the digest, without attempting to infer dates from prose.

Verify Data and reopening are operator attestations. The tool queries the two sessions and checks report agreement across them. Unsigned JSON cannot establish the identity of its creator. Preserve the lab record and review evidence with an independent operator. The result gives no permission to post data. It leaves separate tests for editing a transaction, saving and reopening, detailed subledgers and linked-document reconciliation, and testing additional editions and genuine fixtures. Repeat with the Cash basis as applicable.

## Intuit references

- [QuickBooks Desktop SDK Programmer's Guide](https://static.developer.intuit.com/resources/QBSDK_ProGuide.pdf), chapter 9, HostQuery and appendix D. These describe report types and basis, report row/column descriptors, the current-file session and the request processor.
- [Connections, sessions and authorizations](https://static.developer.intuit.com/output_html/qbdesktop/docs/develop/connections-sessions-and-authorizations.html)
- [Verify and rebuild data in QuickBooks Desktop](https://quickbooks.intuit.com/learn-support/en-us/help-article/damaged-data/verify-rebuild-data-quickbooks-desktop/L30pINADU_US_en_US). This validation stops on a Verify Data failure. Rebuilding a file would change the experiment.
