# Native QBW writer research milestones and SlowBooks integration gates

This branch is a fork-only research draft. It does not enable native QBW reads or writes in SlowBooks, modify an existing QBW, circumvent passwords, or post to the company ledger. A successful reconstruction of a decoded projection is not proof of native completeness.

## Revision 0.5 catalog and accounting checks

[SA17 catalog verification](SA17_CATALOG.md) matched the public generator manifest. OpenQBW still misses 22 empty and eight populated tables on the test input. Stage creation now checks raw postings and reciprocal links before publication. [QBB](QBB_IMPORT.md) supports bounded streaming and private auxiliary retention. [SDK tests](SDK_EXPORT.md) cover batches of 1 to 25 eligible manual journals using simulated responses. No native engine acceptance was established.

The public subset passed 155 tests plus the 20,000-transaction stress run. Bare discovery returned 215 passes, 16 missing-module errors and 12 skips out of 243. Targeted application regressions returned 28 passes and one warning across SQLite, PostgreSQL and Chromium. No production application endpoints changed.

## Revision 0.4 public synthetic lab

The [SA17 fixture](SA17.md) matched all expected amounts and links under the 2xf reader. It was generated with the same project's separate Rust writer. OpenQBW saw the same page count but omitted 30 table names, including invoice tables. No full cross-reader agreement or native compatibility is claimed. [Two synthetic QBB variants](QBB_IMPORT.md) passed exact extraction, stage and discard. The disputed, damaged and non-company cases were refused. The original SA11 writer has not acquired native engine initialization through these changes.

Local public subset results were 137 passing tests and a successful 20,000-transaction logical run. Bare-checkout discovery ran 225 cases with 197 passes, 16 errors and 12 skips due to absent external modules. The targeted SlowBooks suite passed 24 tests across SQLite, PostgreSQL and Chromium. SDK tests simulated the Request Processor. This round changed offline tools, tests, CI and documentation only.

## Current logical verification record (format revision 0.3)

The branch advanced beyond the eight-catalog writer at `a9f33393`. The nine-catalog writer at `2bb1df1f` adds ISYSFKEY, file-only tree verification and a fresh rebuild. Historical figures for those generations below describe earlier environments. Neither physical benchmark, its SHA-256, nor the earlier 551-test result was reproduced here. The two expected large digests are separate checks in [research_lab.py](research_lab.py).

Python 3.12.14 on Linux, synthetic data only, with other tests running. These runs include creation of an in-memory SQLite source, logical planning, the independent logical checks and a second walk of the data rows by the [public reader](NATIVE_COMPANY_WRITER.md#public-logical-tests). The second walk uses supplied schema and page sets. Neither physical encoding, file discovery, standalone SQLite export, SQL Anywhere nor Desktop was exercised here. There is no output file size or physical discovery time to report.

| Measurement | Services | Retail | Services |
| --- | ---: | ---: | ---: |
| Transactions | 1,000 | 200,000 | 1,000,000 |
| Accounts and customers, each | 100 | 3,000 | 5,000 |
| Data records | 3,200 | 606,000 | 3,010,000 |
| Data cells | 14,400 | 2,812,000 | 14,020,000 |
| Logical pages including header | 147 | 9,354 | 45,868 |
| Regional maps | 1 | 3 | 12 |
| Long values / pages | 2 / 48 | 69 / 345 | 343 / 1,029 |
| Index pages / maximum depth | 48 / 2 | 4,788 / 3 | 23,337 / 3 |
| Index entries | 13,529 | 2,606,329 | 13,010,329 |
| Non-null foreign values checked | 5,750 | 1,150,000 | 5,750,000 |
| Catalog passes | 2 | 2 | 2 |
| Index construction, seconds | 0.83 | 127.62 | 556.25 |
| Logical verification, seconds | 0.51 | 168.43 | 1,375.05 |
| Public row walk, seconds | 0.13 | 27.95 | 115.89 |
| Total including generation, seconds | 1.78 | 371.92 | 2,252.91 |
| Peak resident memory, KiB | 19,512 | 536,280 | 2,504,040 |
| Pages/s during planning and checks | 83.57 | 25.73 | 20.77 |
| Data records/s during planning and checks | 1,819.21 | 1,666.72 | 1,363.18 |

All three used 21 trees, four foreign keys, nine system catalogs and one mixed-direction index. The profile has five user tables, including an empty table. It cannot exercise the full 30-table accounting checks. Reproduce from this directory with the public scripts on PYTHONPATH.

```sh
python stress_company.py --public-reader --profile services --transactions 1000 --seed 77
python stress_company.py --public-reader --transactions 200000 --parties 3000 --seed 7412 --free-pages 37 --chunk-size 2100
python stress_company.py --public-reader --transactions 1000000 --parties 5000 --profile services --start 2001-12-21 --seed 129 --free-pages 128 --chunk-size 4000
```

The public CI subset passed 100 tests locally. Full research discovery on the bare checkout ran 188 cases, with 160 passing, 16 errors and 12 skips. Import errors named dbspace11, page11, qbsynth, rowpage11 and schema11. The original generator, decoder and bridge packages were unavailable. [SlowBooks integration](../../docs/qbw-preview.md) is restricted to administrator preview and disposable offline comparisons. All SDK and SQL Anywhere test responses were simulated.

## Earlier implementation notes

### Reproducible implementation (synthetic sources only)

- `index_research.py`: explicit-entry index construction from scratch using the observed SA11-like 4,096-byte logical index page (entry area +48..4079; 3-byte flag/prefix/suffix header plus optional four-byte LE child pointer). It generates strict sorted leaf keys with row references, canonical common-prefix compression and separate internal upper-bound nodes. It independently parses and checks all reachable pages, no cycles/shared children or missing pages, owner/index identity, strict leaf ordering, exactly one key per referenced row, separator bounds, leaf depth and exact key coverage. Conservative signed/unsigned/date/timestamp key encoding; reject unknown numeric, floating-point, text/collation and binary key formats. The 4-byte domain 19 index component, internal sentinel, page kinds and flags are experimental interpretations. This is not a native allocator or catalog-root implementation. The original research's fences, compressed runs, duplicate flags, stale bytes, sibling links and separator rule exceptions remain unresolved.
- `verify_index_fixture.py`: reads real **synthetic** row slots and catalogs, builds four independent indexes, compares decoded row values to the qbsynth reader, physically encodes/decodes the new index pages with synthetic parameters, verifies every page and samples lookups. It never appends them to or modifies a company file. 5,052 keys/20 index pages and 138,589 keys/389 pages on the small and large generated fixtures, respectively. Multi-level routing, malformed entries, cycles, duplicate row refs, missing keys and overflows are regression-tested.
- `decoded_archive.py`: when a native decoded SQLite snapshot contains columns or storage types not covered by qbsynth's native-like row codec, a **separate, clearly labeled envelope** can preserve the snapshot. It encodes schema names/column order and per-cell SQLite storage types (integer, float bits, text, binary, NULL), preserves duplicate records, splits base64 chunks into representable synthetic rows, uses the actual qbsynth v1 writer and reader, restores a private temporary SQLite projection and checks every record before exclusive publication. It includes the original decoder completeness report, if present. It does not preserve native schema metadata, allocation, engine structures or source bytes, and v1 readers see archive chunks, not the original accounting tables unless the envelope reader is used. It explicitly reports native_complete=false and native_compatible=false. This is separate from the existing direct `verified_export.py`, which refuses unsupported native-derived values. Do not label it a QuickBooks-interoperable file.
- `ledger_stage.py`: read-only prototype of the accounting migration contract for a **known validated synthetic layout**. It takes a private SQLite backup snapshot, checks completeness reports and synthetic validator, maps account types to the actual SlowBooks base/detail enum values, converts negative source debits to positive debit strings and positive source credits to credit strings, checks exact cent balance per journal and per source account, preserves source transaction/line/party/item IDs without treating them as destination IDs. Returns an explicit non-postable plan and reports unmapped tables/application links. CLI prints aggregate counts only. It refuses incomplete genuine decodes. No native posting, account creation, or slowbooks export is implemented here.
- 18 new research tests passed (index 10, archive 4, staging 4). Large known synthetic stage: 62,268 balanced journals / 177,940 posting lines; payment links need separate mapping. The optional qbsynth-dependent tests skip when package is not installed.

Commands from this directory with the patched qbsynth on PYTHONPATH:

    python -m unittest discover -v
    python verify_index_fixture.py KNOWN_SYNTHETIC.qbw
    python decoded_archive.py DECODED.sqlite NEW_RESEARCH_ENVELOPE.qbw
    python ledger_stage.py VERIFIED_SYNTHETIC.sqlite

Use a private temporary directory for any genuine decoded snapshot and generated envelope; no genuine books, derived data, checksums of them, financial values, or private calibration vectors belong in git. No company file should be written back in place.

## External readers and corroborating sources

| Project | License / scope | Use and limits |
|---|---|---|
| [SmithJesko/qbw2012-re](https://github.com/SmithJesko/qbw2012-re) | Apache-2.0 | SA11 Python decoder and reconciliation reports; published calibration [data/c7_sa11.json](https://github.com/SmithJesko/qbw2012-re/blob/main/data/c7_sa11.json) (verified Git blob `2b0d312d489c05b3cece3c86a9c33a73bc9829e5`, 79 exact + 49 voted rotation entries). Closely related algorithms, not independent evidence of a native writer. |
| [OpenQBW](https://github.com/Sigilweaver/OpenQBW) and [OpenSQLAnywhere](https://github.com/Sigilweaver/OpenSQLAnywhere) | Apache-2.0 | Primarily SA17 research readers, not native writers. See [observed format spec](https://github.com/Sigilweaver/OpenQBW/blob/main/SPECIFICATION.md) for QBB compression and page evidence. QBB observations include a CFB container with a ZLIB company stream; only some variants are covered, and backup metadata/auxiliary streams are not solved. |
| [2xf-org/qbw](https://github.com/2xf-org/qbw) | MIT | Rust/Python SA17 reader and [separate synthetic fixture generator](https://github.com/2xf-org/qbw/blob/main/rust/qbw-synthetic/src/lib.rs). Independent design reference for newer formats, not evidence of SA11 or QuickBooks-native writing. |
| [qbw-to-sqlite](https://pypi.org/project/minchin.scripts.qbw-to-sqlite/) | MIT | SQL Anywhere 17 engine-oriented extraction; not verified for SA11 and not a standalone writer. |
| [Intuit Desktop SDK](https://developer.intuit.com/app/developer/qbdesktop/docs/get-started/) | Vendor SDK | Engine-mediated integration where a licensed matching Desktop application and authorization are available; does not independently create native bytes. |

The user-supplied decoder archive was missing the public bundled C7 table. The published candidate was obtained separately, checked for numeric key range and 496 values in 0..16 per row, and passed to the existing decoder by setting its bundled path. The existing precedence retains file-specific exact calibration (overrides the candidate), uses the public table in preference to incomplete local vote results, and does not invent unknown vectors. This materially improved private test recovery, but some decoding/report discrepancies remain. Independently learned exact vectors across the two private tests were not fully identical; automatic cross-file merging was refused. Never overwrite a learned exact vector blindly or infer native completeness merely from a passing ledger check. Do not copy the public calibration into the repository without ensuring applicable LICENSE/NOTICE and provenance obligations are retained. The public resource is linked, not bundled in this branch.

## SlowBooks accounting interface: proposed implementation boundaries

Current branch code reviewed: `app/routes/iif.py` (Interoperability import/validate/export); `app/static/js/iif.js` (existing interface); `app/routes/migration.py` (source registry, dry-run and apply); `app/services/qb_ledger_import.py` (read-only plan and safe ledger migration); `app/schemas/journal.py` (exact-cent debit and credit); `app/models/accounts.py` (base/detail mapping and AR/AP control account rules); `app/services/upload_limits.py` (bounded upload); `app/main.py` (auth, RBAC and router registration). Existing source does not offer QBW support. Maintainer's upstream issue #1778 is closed not planned, so this research should stay isolated until explicit upstream approval.

1. Add an opt-in versioned file-format migration source only after robust format/version detection, decoder coverage, bounded worker execution (file/page/row/size/time/memory limits), explicit report completeness and genuine file validation. Never send company bytes outside the trusted host. Distinguish QBW from QBB; QBB extraction needs format verification, bounded decompression and no unsafe archive/path traversal.
2. Add a preview in existing Interoperability UI, equivalent to migration dry-run; show counts, mapping, unsupported records, exact balance differences, file fingerprint and source version, no sensitive data in logs. Reject unknown/failed rows and unresolved long values; show catalog discrepancy separately. Check company and actor scope on every call; no native posting from browser uploads or API token scope assumed. Reuse current role, authorization and audit patterns. Use a content/actor/company-bound dry-run token and revalidate before apply.
3. Map the full accounting domains: chart hierarchy/deactivated accounts, customers/jobs, vendors, employees/payroll restrictions, inventory, items, tax and liability accounts, source IDs and dates, transactions and positive debits/credits, document types, payment applications and AR/AP aging. Mapping must preserve full source references (never conflate imported IDs with target PKs). Respect control accounts, cash/accrual basis, closed periods, reconciliations and duplicate posting rules using existing services, not raw table inserts. Block rather than implicitly flatten an invoice to a journal while leaving subledger obligations behind. Use a transaction and audit record; roll back on any error and prove idempotence.
4. Export from a company-scoped, consistent SlowBooks ledger snapshot. Reconcile mapped accounts/journals and documents against SlowBooks reports; preserve supported IDs/references and exact Decimal values. Unsupported fields require a preview/refusal, not a dropped record. No new native file extension or marketing claim until the native writer has proven all required structures, root metadata, index keys/collations, page allocation/free lists, unknown flags, headers and format version. Clearly distinguish synthetic research output from native QBW. An authorized SDK-mediated export is a separate optional route, not an offline native writer.
5. Acceptance: independently open a newly created file in the matching QuickBooks Desktop release, run [Verify Data](https://quickbooks.intuit.com/learn-support/en-us/help-article/damaged-data/verify-rebuild-data-quickbooks-desktop/L30pINADU_US_en_US), compare accounting reports and records to source (trial balance, ledger, income, balance sheet, AR/AP, inventory, tax, payroll as in scope), re-save/re-import and prove equality. A reader round trip, a successful index codec or a vendor Verify Data pass alone is insufficient. Exercise SQLite and PostgreSQL, auth/role, upload abuse, browser workflow, regression, and transactional rollback in the full application. No merge.

## Current status

Synthetic structural and archival tests and staging passed. Private genuine read tests were possible but remained incomplete even with improved calibration. Exact archival equality is evidence of faithful preservation of the decoded snapshot only; it does not recreate missing rows or establish native QuickBooks interoperability. Production integration and native export remain blocked on those independent acceptance gates.


## Follow-up: integrity, native catalog evidence and fresh allocation

In one authorized private genuine-file trial, the named/schema-supported export increased from 125,817 to 125,825 rows, rejected typed rows fell from eight to zero, and catalog discrepancies fell from six to four (102/105 positive-count catalogs match; one zero-count catalog also differs). SQLite integrity and accounting checks passed. The original incomplete compressed single chunk was recovered by exact checksum and length; stricter verification exposed a different damaged multi-chunk stream that the old decoder treated as complete. It remains explicitly incomplete. The lossless decoded-snapshot envelope was regenerated; the qbsynth reader matched all 126,227 records (125,825 extracted records plus 402 report rows) across 107 tables, including the report, not missing native data. Six new decoder integrity tests plus ten prior performance tests passed, including clean patch application.

This export is not exhaustive: the coverage probe found 24 additional owners across 236 row pages with missing names or schemas (18,293 trusted slots, not necessarily live data records). The two catalog owners separately supply metadata. The four residual count differences were not concealed by deduplication. The direct native completeness gate stays closed.

The read-only native_catalog_probe independently correlated owner-4 candidate fields with type-1 physical index-page headers. It confirmed 1,089 distinct table/physical-index pairs and referenced pages, with no conflicting confirmed pairs. Unmatched/short slots remain unclassified. This corroborates a native physical-index-root field, not the full catalog or bitmap interpretation. SQL Anywhere 11 documents a physical root field and internal allocation/long-value bitmaps. Their on-disk codec and superblock links remain unknown.

The new native_layout prototype builds a fresh logical manifest, two catalogs, row pages and selected explicit numeric/date index trees from the qbsynth model. Its independent validator checks every table/schema/row (including empty tables), all root references, ordered routing and row references, ownership and exact allocated-page reachability. A 30-table, 44,829-row known synthetic fixture rebuilt with 594 pages, four catalog pages and four indexes (19,704 keys across 61 pages); every generated page round-tripped through the synthetic physical codec. Ten layout tests and five catalog probe tests passed. This manifest is not native page-0 or a discovered allocation bitmap and does not create a QuickBooks-openable file.

Next gate: decode remaining system catalogs and chunk variants, parse the native physical-index metadata and allocation/long-value bitmaps, validate parent/child reachability, map free/reserved pages and superblock links, then generate a fresh genuine file and independently test in a matching licensed QuickBooks Desktop. Production import/export and posting remain blocked. No private data, original file or derived archive is retained in the repository.


## Native system catalog and bitmap implementation follow-up

Implemented the read-only native_system_catalog audit, bounded native_bitmap sparse-run codec with a research encoder, and two incremental decoder patches. The final genuine trial identified schema hypotheses for all 24 previously omitted system owners; 15,827 system records passed strict typed walks, kept distinct from the normal export. Five SYSUSER slots and 35 owner-1 slots remain unclassified. No credentials, actual company indexes, names, locations or row values are committed.

Verified 1,122 native physical root headers and all 2,244 index bitmaps; 2,916 physical index-page references exactly matched independently decoded headers, with zero unmatched or missing pages. All 1,468 index-column links and 528 foreign-key pairs corroborated against logical index identities; all 6,264 previously recovered column object IDs are present in SYSOBJECT. There were 1,143 logical-index-to-physical-catalog matches; other links are not asserted complete. All 350 table allocation/long-value bitmap streams decoded, with 170 of 175 complete table map pairs matching header ownership exactly. Remaining combined-map differences: 2 unmatched map-page references and 38 unmapped header-page references across 5 pairs. The dbspace-wide free map is not yet decoded.

The exact checksum-confirmed 16-byte compressed header variant fixed the last incomplete long value. Normal export now excludes dedicated long-value pages from ordinary row interpretation while retaining chunk access. It contains 125,623 rows (202 fewer apparent typed rows, corroborated by the dedicated long-page structure), zero rejected typed rows, zero incomplete long values, and 3 catalog count discrepancies: -137, -4, +1. Positive-count catalogs match 103/105, with one zero-count difference. The two negative differences were previously masked by accidental typed long chunks; do not restore false records to make counts match. SQLite integrity and accounting reconciliation pass: 933/933 accounts, 48/48 customers/open AR, 779/779 vendors. Completeness remains false.

81 research/decoder regression tests pass (47 catalog/bitmap/writer/archive/staging, 19 standalone decoder, 13 verified-export, two CLI). The incremental patches applied cleanly after prior patches and standalone decoder tests passed. Private source and derivatives removed from the working directory after testing; no file data committed. Native global free-space map, five credential-catalog slots, uncategorized owner-1 entries, five table-map discrepancies, three count differences, actual compatible page-0/catalog/bitmap construction, and independent QuickBooks Desktop Verify Data are still open. No production native file, no application posting/import/export integration, no merge.

## 2026-12-24 — corrected native allocation, exact accounting and verified source-layout replay

This supersedes the preceding incomplete-count trial. The genuine source validation recovered all 457 named schemas and all 6,340 column object IDs; 26,505 records across 67 system catalogs passed typed structural decoding, with no unclassified slots reported in that audited set. All 178 forwarding pointers resolved. Native table-map/header coverage is 237/237 complete pairs (two auxiliary metadata pages independently identified by marker and catalog claim), physical index maps 1,122/1,122 pairs, free-page conflicts zero. The four regional maps mark 108 pages free and explain 48 stale row headers; all 11,585 live row headers match the nested free-space categories. Every physical page has an identified structural classification (14,625/14,625). Remaining unknowns include payload semantics of some engine metadata, index-category details, plane 5/6/7 general semantics, and independent construction of all catalogs, index pages and engine metadata.

Verified export: **105 populated tables; 125,763 records; 0 rejected typed rows; 0 incomplete long values; 0 catalog count discrepancies; SQLite integrity OK.** The native source-layout replay encoded 18,564,261 row bytes from the SQL values and 19,305,786 uncompressed long payload bytes from 4,932 long values, verified 90 compressed long values against their original representation, re-encoded 10,989 row/chunk pages, then reapplied physical fill to produce a **byte-identical** native-format research file. Independent native read-back matched 6,337,830 cells across all 105 populated tables; accounts 933/933, customers 48/48, vendors 779/779, open AR 48/48, transaction balance check exit 0. Read-only native accounting preflight validated 54,290 posting entries without posting any ledger changes, and no sub-cent rounding.

The separate qbsynth envelope round trip (not a native company format) restored exactly 108 tables and 126,171 rows including the three diagnostic tables; 36,956 synthetic pages. This proves the generator/reader can preserve the complete decoded SQLite snapshot, not that QuickBooks can open the synthetic envelope.

The source-layout replay is now functional for unchanged snapshots, **not** a standalone QBW export from SlowBooks: original source layout, physical index/catalog/unknown regions and compressed representations remain required; any changed SQL value or mismatched byte causes refusal rather than invalidating the source's indexes. No company file, credential or private calibration is committed. The native preview is an application-facing read-only contract; wiring into the SlowBooks web migration UI and producing a new independent QuickBooks-compatible company remain open. A matching QuickBooks Desktop engine is unavailable here, so opening and Verify Data have not been performed. This fork PR remains draft and must not be merged.

Final verification: all 444 local tests pass (343 generator/legacy integration, 58 research/writer/preflight, 28 decoder, 13 verified-export and 2 CLI). The final decoder patch applied cleanly and all 28 decoder tests reran. The separately invoked native_replay.py CLI, starting from the original private QBW and matching calibration rather than cached logical pages, also produced an exact byte-identical source-layout reconstruction. All temporary genuine input, calibration, native/synthetic output, SQLite derivatives and private logs were removed from the validation directory after comparison; its empty mode-700 state was verified. Only code, synthetic tests and aggregate results were persisted in GitHub. No production posting, independent native generation, QuickBooks Desktop Verify Data, or merge was performed.


## 2026-12-24 — discovery reader and source-free marker-free research writer

Supersedes earlier reliance on single-file layout constants. Three independent subagents implemented reader discovery, the generator, and replay/system catalog/writer integration. Two incremental reviewable source patches apply after the previous decoder and generator patch chains. The fresh writer does **not** need an original QBW to construct row/catalog/long-value/map pages from a new supported SQLite snapshot. It creates ordinary native-shaped header bytes without synthetic marker or seed; external manifest records the actual research provenance and verifies the SHA-256. Header appearance is not genuine QuickBooks compatibility. The older generator's tagged v1 remains supported.

- The marker-free 3-profile synthetic matrix verified 800 physical pages, 248 intentionally stale/free row pages excluded, 90 table instances, **33,735 records and 364,608 normalized cell comparisons**, with zero mismatches, failed typed rows or incomplete long values, exact typed catalog counts, accounting checks and SQLite integrity passing. The independent reader discovered all three map offsets/strides/base/bit orders, both parity phases, cutoffs 25/61/86 and file-specific fill parameters. Local known synthetic C7 supplied, no generator seed or layout supplied. At least two separately generated genuine QuickBooks fixtures have not yet been validated with these new discovery changes.
- Independent second matrix used three new profiles, all 512/512 physical pages classified; 479 stale/free headers excluded; 9/9 table map pairs exact; 153/153 user records recovered, zero failed or incomplete. Unchanged-source replay reconstructed all three files byte-identically, including 9,000 bytes of long payload. These were newly generated research fixtures, not genuine QBW engine files.
- The previous 149-page tagged fixture retained all 11,245 records/121,536 cells; 148 corroborated anchors found the same key. Legacy qbsynth behavior remains unchanged.
- Clean incremental patch application and **484 local regression tests passed**: 351 generator tests including 8 new, 40 decoder tests including 12 new, 72 writer/system-catalog/preflight tests, 13 verified-export tests, 2 CLI tests and 6 independent verification-harness tests. One dependency deprecation warning in pytest. No private source restored; no company bytes or calibration committed.

The independent `native_row_writer.py` primitives generate fresh typed rows, long-value chunks and regional map pages, but the format's complete engine bootstrap, physical index collation/ordering, native root catalog creation and remaining unknown metadata are not independently proven. The marker-free file is a **structural SA11 research candidate**; explicitly unknown provenance and unverified compatibility are reported, and the accounting preview is read-only/non-postable. The original authorized genuine-file replay result is retained as prior evidence; it was not rerun with the new code. Native engine Open/Verify Data/save/reopen, independent QuickBooks report reconciliation, independent fresh genuine QBW generation, and production SlowBooks ledger import/export remain open. QBB not implemented. Keep fork PR draft; no merge.

## Fresh company writer and physical index validation

The implementation in `1802eb14cf807eb6715b3b7bbb6100da614e1019` adds a source-free SA11 research writer. See [NATIVE_COMPANY_WRITER.md](NATIVE_COMPANY_WRITER.md) for the input contract, supported layouts, external dependencies and exact reproduction commands. This section supersedes the earlier status of the research index and catalog builders.

| Synthetic snapshot | Data tables | Records | Cells | Pages | Indexes | Index pages | Regions |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Small | 30 | 11,245 | 121,536 | 249 | 37 | 72 | 1 |
| Large | 30 | 298,190 | 3,253,212 | 4,283 | 37 | 854 | 2 |

Both snapshots used 8 self-describing system catalogs and 29 opt-in data indexes plus 8 catalog indexes. The writer verified logical bytes, all 38 table map pairs, all 37 trees and the reopened row multisets. The standalone reader discovered five exact sector-seven rows per file without a supplied calibration file. Both snapshots had zero failed rows, incomplete long values or count discrepancies. Input hashes were unchanged. The large run matched 30 account, 312 customer and 122 vendor balances, plus the paid status of 19,933 invoices and 6,972 bills. The three earlier discovery profiles passed again as a separate check.

**551 local tests passed** with the patched packages available. This includes 351 generator tests, 40 decoder tests, 158 combined research tests and 2 external bridge tests. The research tests include simulated Desktop SDK responses. A separate run without the external source packages produced missing-module errors. The repository contains patches for those packages. There is no claim of a self-contained checkout, full SlowBooks regression or live Desktop verification.

**Open compatibility work** includes engine root linkage, checkpoint and log state, page integrity fields, additional catalogs and privileges, collation, remaining index flags and native interpretation of marker 21. Live engine checks, QuickBooks Desktop open, Verify Data, controlled edit, save, reopen and independent report reconciliation remain outstanding. See [QUICKBOOKS_VALIDATION.md](QUICKBOOKS_VALIDATION.md). The genuine company was not restored or used for these tests. Production ledger posting, UI export and QBB remain outside this research implementation. Keep the fork PR in draft.

## Independent image rebuilds and relational indexes

The new writer builds nine system catalogs, including ISYSFKEY. It discovers SQLite primary and unique constraints, compatible foreign keys and mixed ASC/DESC indexes. The file-only verifier walks the physical trees and checks non-null foreign references against parent key values. The rebuild command recovers the logical schema from a supported generated image, creates a fresh layout and independently checks the reopened data before publication. It also accepted an earlier eight-catalog synthetic example.

| Synthetic company | Data tables | Rows matched | Cells matched | Pages | Physical trees | Index pages |
|---|---:|---:|---:|---:|---:|---:|
| Small | 30 | 11,245 | 121,536 | 250 | 38 | 73 |
| Large | 30 | 298,190 | 3,253,212 | 4,284 | 38 | 855 |

The two original snapshots were unchanged. Fresh exports used seed 1 and the rebuilds used seed 173 and a different creation time. The standalone reader recovered both generations without a supplied calibration file. File hashes changed. All rows, including multiplicities, matched the source SQLite snapshots and accounting checks passed. The large file contained 299,035 index entries across two regional maps. Both runs accounted for all 39 table map pairs. The synthetic benchmarks use 29 derived data indexes. They have no source-declared foreign keys.

The separate invoice and bill benchmark projected IDs and dates from four tables into a temporary source with two declared relationships and two mixed-direction keys. It verified 108,440 records, all 81,535 non-null child references and 17 trees on 683 index pages after deleting the projection. Tests include a deliberately orphaned relationship with otherwise coherent index pages.

**593 local tests passed with zero skips** across the generator (351), decoder (40), combined research tools (200) and external bridge (2). The new runner requires the separately patched source packages. It refuses missing prerequisites, skipped tests, test failures and empty suites. No full SlowBooks application regression was run.

**Engine status remains open.** A disposable local test returned `windows_odbc_required` on Linux. SQL Anywhere ODBC and QuickBooks SDK unit tests simulate vendor responses. Native recovery and log state, page integrity fields, bootstrap linkage, complete system catalogs, native collation, descending-key encoding and other undocumented fields remain unresolved. There is no verified QuickBooks Desktop Open, Verify Data, edit, save or reopen result. No genuine company file was accessed. Production posting and UI export remain disabled. Keep the fork PR in draft.

### Local measurements

One instrumented large write took 103.65 seconds including internal readback and comparison, with 218,084 KiB peak process RSS on this Linux host. The plan took 16.67 seconds including 4.85 seconds constructing indexes. Physical encoding took 8.34 seconds, discovery and decoding 19.98 seconds, the allocation and tree audit 15.32 seconds and the separate SQLite export and comparison 41.79 seconds. The standalone CLI separately reported 40 seconds through export. These are observations under concurrent load. The synthetic four-table link benchmark separately reported 56.55 seconds for the writer and 10.23 seconds for file-only verification.

The large synthetic image digest was `ab941bd9c44959753f64f9b59feecab59d14f15ea2016706b216e1f25d111996` before reconstruction and `0633db17a90a1542c9552241c402d04509444eb20e349df555d1ff278f712111` after. Equivalence is measured by typed values, index metadata and referential checks. A digest alone provides no evidence of engine acceptance.
