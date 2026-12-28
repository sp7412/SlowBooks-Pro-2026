# Experimental QBW compatibility research

Tracks upstream #1778 (closed not planned). This isolated CLI is not a SlowBooks ledger importer or a genuine QuickBooks writer. No company data or full decoder/generator source archive is included; the generator and native-decoder patches below are reviewable separately. Run `python tools/qbw_research/qbw_research.py INPUT.qbw` for a bounded snapshot, SHA-256 and conservative header classification. A SQL Anywhere fingerprint is not proof of native compatibility.

## Public fixture workflow

Start with [SA17.md](SA17.md) for an independently generated synthetic company. No private SA11 packages are required for this path. The public generator and primary reader come from the same project. See [the reconciliation of 30 omitted tables](SA17_CATALOG.md). A separate OpenQBW comparison disagreed on the catalog. A successful projection covers only the tested accounting subset.

1. [Read the synthetic SA17 file](SA17.md) and check account balances, postings and payment links. Refuse partial or disputed inputs.
2. [Inspect or extract the QBB company stream](QBB_IMPORT.md) for the observed zlib profile. The offline lab compares compound streams with a second library.
3. [Stage and review](MIGRATION_STAGE.md) a local projection, compare it against a disposable SlowBooks session and discard staged records. There is no apply operation.
4. Separately, [test a batch of 1 to 25 manual journals through the SDK](SDK_EXPORT.md) on a licensed Windows machine. QuickBooks writes a disposable copy of an existing company. The stage cannot be supplied as journal input.

The browser preview remains limited to its existing SA11 checks. Use the CLI for the new SA17 and QBB paths. The existing SA11 physical benchmarks still require the original packages.

## Current entry points

- For this checkout alone run `python tools/qbw_research/stress_company.py --transactions 20000 --parties 2000`. This builds and checks a logical page plan in memory. The [public CI job](../../.github/workflows/qbw-research.yml) lists its explicit test subset. A passing job says nothing about missing private suites.
- For physical images follow [the nine-catalog writer instructions](NATIVE_COMPANY_WRITER.md). The current [format evidence](QBW_FORMAT.md) and [validation record](NATIVE_WRITER_STATUS.md) distinguish source replay, tagged synthetic envelopes, fresh images, logical checks and engine trials. The newest specifications take precedence over the historical notes below.
- For the optional administrator panel see [SlowBooks preview](../../docs/qbw-preview.md). Use [SQL Anywhere and Desktop acceptance](QUICKBOOKS_VALIDATION.md) for authorized, disposable lab trials only. No edition has passed.

Optional synthetic round-trip requires a separately obtained, trusted qbsynth installation: `python tools/qbw_research/qbw_research.py INPUT.qbw --synthetic-roundtrip NEW.qbw`. It validates staged accounting data and compares decoded tables before atomically publishing a new file. Existing outputs are refused. Run only on trusted synthetic fixtures in an isolated process; this is not a hardened hostile-file parser. No native QuickBooks support is claimed.

## Fresh company writer

Use `native_company_writer.py` to build, `verify_company_indexes.py` to audit an existing generated file and `rebuild_company.py` to reconstruct a new one from its logical contents. `run_qbw_tests.py` runs the four local test suites. See [SA11_VALIDATION.md](SA11_VALIDATION.md) for the separate SQL Anywhere 11 lab check. No vendor engine acceptance has been demonstrated.

Start with [NATIVE_COMPANY_WRITER.md](NATIVE_COMPANY_WRITER.md) for the current indexed research image builder, both dependency patch sequences, tests and limitations. See [NATIVE_WRITER_STATUS.md](NATIVE_WRITER_STATUS.md) for the latest results and [QUICKBOOKS_VALIDATION.md](QUICKBOOKS_VALIDATION.md) for the independent Windows lab procedure. Older progress notes below describe earlier revisions.

## Generator reliability patch

`patches/qbsynth-1.1.0.patch` applies to the separately supplied original `qbw_synth` source. From its root, run `git apply --check /path/to/qbsynth-1.1.0.patch` and then `git apply /path/to/qbsynth-1.1.0.patch`. Run `python -m pytest -q` (set `QBW_DECODER_DIR` for the optional legacy checks). The patch separates company creation, books start, transaction cutoff and file creation, adds optional v1 body SHA-256, streams encoded pages, preserves employee termination dates, and fixes output safety and large-list name collisions. Existing checksum-free v1 containers remain readable. This is deliberately not native QBW support.

## Native decoder performance patch

`patches/qbw-native-decoder-performance.patch` applies from the separately supplied original `qbw_tools` root. Use `git apply --check /path/to/qbw-native-decoder-performance.patch` then `git apply /path/to/qbw-native-decoder-performance.patch`. See the added `PERFORMANCE.md` for tests, reproducible synthetic benchmarks and calibration limitations. The patch preserves all 128 candidate multipliers and score/hint rules, learns correction rows via exact byte lookup, reuses decoded pages and streams SQLite rows while preserving external chunk handling and export reporting. No third-party runtime dependencies or genuine company bytes are added. Missing calibration is a clear refusal, not a guessed correction.

Verified locally on synthetic inputs: 343 generator tests with legacy checks and 10 new native decoder tests passed. A 3,400-page, 298,190-row (13.9 MB) fixture decoded in 68.757 s vs 312.545 s before with identical SQLite dump hashes and passing accounting checks. Wall times vary by CPU load. The benchmark supplies the synthetic fixture's C7 table; a separate generated calibration benchmark compared learned rows and hints exactly. Genuine-file read trials have now been performed; remaining native decode errors and catalog checks preclude complete import. See the writer status follow-up.

## Format specification and verified synthetic export

See [QBW_FORMAT.md](QBW_FORMAT.md) for observed page, sector, row, catalog, long-value, index and encoding structures, evidence levels and native export gates. With the patched qbsynth package on `PYTHONPATH`, run:

```sh
python tools/qbw_research/verified_export.py decoded.sqlite rebuilt.qbw
```

The decoded-native SQLite input must carry the native decoder `_export_report`. The helper refuses failed/incomplete rows, catalog discrepancies, unknown columns, unsupported values and existing destinations. It preserves a read-only snapshot, writes a private temporary synthetic container, reads every supported record back and publishes only on full equality. Null, duplicate and exact decimal values are preserved; midnight DATE display and decimal formatting are normalized. It explicitly reports missing catalog counts. This is a **synthetic** output, not native QuickBooks compatibility. A source profile is not enough to reproduce real transactions exactly.

Verified on 149 pages / 11,245 rows and 3,400 pages / 298,190 rows, each with 30 tables: every supported row and column matched on qbsynth readback; all 13 new export tests passed. Both fixtures had zero failed/incomplete rows and 30 unknown catalog row counts. The reconstructed smaller file was also decoded through the optimized research native decoder with the known synthetic calibration: identical normalized values, identical SQLite dump SHA-256 and passing accounting checks. The subsequent authorized genuine-file trials did not meet native completeness; native writing still requires independent QuickBooks Desktop Verify Data and reconciliation. See the follow-up below.

Tests: `cd tools/qbw_research && python -m unittest discover` (export tests skip if the optional research package is absent). Future gates: license clearance, independently generated genuine files, QuickBooks Verify Data, exact financial reconciliation, mapping, transactional posting, security review. Do not merge or ship as a production feature until those gates pass.


## Native writer and accounting staging follow-up

See [NATIVE_WRITER_STATUS.md](NATIVE_WRITER_STATUS.md) for public reader research, the native writer evidence and gaps, and the guarded SlowBooks migration plan. Added independent index construction and physical synthetic page round-trip, exact decoded-snapshot envelope export (distinct from direct verified export), and non-postable accounting staging for verified known-layout data. 18 added research tests passed. Large synthetic index trial: four indexes, 138,589 keys, 389 pages recovered exactly. The staged large ledger contained 62,268 balanced journals and 177,940 posting lines, with subledger mapping not implemented. Genuine source decode trials benefited from a public calibration candidate but remain incomplete; the direct native import/export gate remains CLOSED. No private data is retained in the repository.


## Decoder integrity and native catalog/allocation follow-up

Apply `patches/qbw-native-decoder-integrity.patch` after the performance patch, from the original qbw_tools root:

```sh
git apply --check /path/to/qbw-native-decoder-integrity.patch
git apply /path/to/qbw-native-decoder-integrity.patch
python -m unittest discover -s tests -v
```

The decoder records failed compressed streams as incomplete and attempts only checksum-confirmed single-chunk recovery. The new read-only `native_catalog_probe.py` reports unnamed/schema-missing page owners and confirms candidate native index-root relationships against physical headers; run with the patched decoder on PYTHONPATH, a fill-decoded file and legitimate calibration JSON. No private data is bundled.

`native_layout.py` verifies fresh synthetic allocation and catalog/index coverage. With patched qbsynth on PYTHONPATH, run:

```sh
python tools/qbw_research/native_layout.py /path/to/synthetic.qbw
```

The result is an aggregate verification report, not a native QBW file. Native bitmap encoding, full root metadata, catalog coverage and QuickBooks Desktop open/Verify Data remain required. See [QBW_FORMAT.md](QBW_FORMAT.md) and [NATIVE_WRITER_STATUS.md](NATIVE_WRITER_STATUS.md).


## Native bootstrap catalogs and bitmap codec

After applying the earlier performance and integrity patches, apply these incremental patches from the qbw_tools root in order:

```sh
git apply --check /path/to/qbw-native-decoder-compressed-header.patch
git apply /path/to/qbw-native-decoder-compressed-header.patch
git apply --check /path/to/qbw-native-decoder-system-rows.patch
git apply /path/to/qbw-native-decoder-system-rows.patch
python -m unittest discover -s tests -v
```

`native_bitmap.py` decodes bounded little-endian sparse zero/all-ones runs and literal masks, and encodes equivalent research bitmaps. `native_system_catalog.py` audits SYS* bootstrap hypotheses, physical index-root links, index-column/foreign-key/object links, and table/index bitmap membership. With the patched decoder on PYTHONPATH, run it against a private fill-decoded file and legitimate calibration JSON:

```sh
python tools/qbw_research/native_system_catalog.py FILL_DECODED_FILE C7_JSON
```

Only aggregate structural results are returned; security catalog data is not exported. The genuine trial confirmed all 1,122 physical index roots and exact index map coverage, and decoded 175 table-map pairs with 170 exact header matches. The later patch below resolves the observed dbspace free map; independent page-0/catalog construction remains unimplemented. See [QBW_FORMAT.md](QBW_FORMAT.md) and [NATIVE_WRITER_STATUS.md](NATIVE_WRITER_STATUS.md) for the evidence, limits and validation gates.

## Current native SA11 research workflow (supersedes earlier incomplete-map status)

After the four earlier native decoder patches, apply:
```sh
git apply --check /path/to/qbw-native-decoder-bootstrap-allocation.patch
git apply /path/to/qbw-native-decoder-bootstrap-allocation.patch
python -m unittest discover -s tests -v
```

The patch includes type-1 bootstrap row recognition, domain-31 bitmap fields, validated forwarding, short binary long descriptors and strict regional free-page map decoding. Use the supplied decoder on a **legitimate private copy**, with matching local sector-seven calibration. `native_system_catalog.py` now reports exact table/index ownership and all regional map plane memberships, with the eighth-plane result explicitly heuristic.

For a fully reconciled local native decoder SQLite snapshot, run the read-only accounting preflight:
```sh
PYTHONPATH=/path/to/patched/qbw_tools/decoder python tools/qbw_research/native_import_preview.py PRIVATE_DECODED.sqlite
```

It performs integrity, row-count, allocation, forwarding and accounting balance checks, and returns only aggregate counts. It does not import or post into SlowBooks. Do not call this local research tool directly on arbitrary uploaded SQLite files.

For a **new local research copy only**, reconstruct the unchanged genuine source layout:
```sh
PYTHONPATH=/path/to/patched/qbw_tools/decoder python tools/qbw_research/native_replay.py PRIVATE_ORIGINAL.qbw PRIVATE_DECODED.sqlite PRIVATE_MATCHING_C7.json NEW_RESEARCH_COPY.qbw --ack-source-template
```

The source and destination must be separate; the destination must not exist. The writer checks all supported SQL values and long payloads and publishes only a byte-identical reconstruction, using the original native layout, catalogs, index bytes, unknown metadata and compressed representations. It will not generate a standalone new QBW or attempt changed record/index updates. Use the separately labeled `decoded_archive.py` for lossless qbsynth synthetic-envelope round trips. Neither is a verified QuickBooks Desktop export.

See [QBW_FORMAT.md](QBW_FORMAT.md) for detailed binary format and [NATIVE_WRITER_STATUS.md](NATIVE_WRITER_STATUS.md) for verified aggregate results and remaining interoperability/UI gates.


## Discovery-first reader and source-free writer follow-up

After the previous five decoder patches apply `patches/qbw-native-decoder-discovery.patch`; after the original `qbsynth-1.1.0.patch` apply `patches/qbsynth-native-discovery-writer.patch`. From the respective source roots use `git apply --check` before `git apply`. The previous generator profile and v1 reader are unchanged.

The new **research-only** source-free writer generates new page layouts from supported SQLite rows, not an original native template. The file's binary header contains a native-shaped superblock and ordinary SA11 fingerprint, **no synthetic marker, seed, generator JSON, or generator checksum**; provenance and the reference hash are recorded externally. It is still not a verified QuickBooks Desktop file. A raw reader cannot authenticate the producing application from a header, and the new decoder classifies a structurally plausible input only as an SA11 candidate. `--research-fixture` records out-of-band provenance without changing discovery.

Example (known synthetic SQLite source only, paths to separately patched packages):

```sh
PYTHONPATH=/path/to/qbw_synth python -m qbsynth.qbw.discovery_writer input.sqlite research.qbw --seed 123 --metadata research.json --calibration research.c7.json
python /path/to/qbw_tools/decoder/qbw2012.py research.qbw decoded.sqlite --c7 research.c7.json
PYTHONPATH=/path/to/qbw_synth python tools/qbw_research/verify_discovery.py input.sqlite decoded.sqlite --fixture research.qbw --manifest research.json
PYTHONPATH=/path/to/qbw_synth:/path/to/qbw_tools/decoder python tools/qbw_research/verify_discovery_matrix.py input.sqlite
```

The C7 file is a known synthetic correction oracle (not the seed or page-layout parameters). The calibration-free native reader still learns correction rows when adequate evidence exists and refuses unresolved calibration. The verification harness checks external provenance, complete normalized record multisets (including duplicates), column inventory, report coverage, source protection and accounting diagnostics. Unknown engine provenance is not a production import authorization.

The new `native_row_writer.py` adds independent native-style typed row, long-value chain and regional allocation/row-page construction primitives; `native_dataset.py` resolves catalog owners and allocation geometry, used by the audit, preflight and unchanged-source replay. See the format/status docs for the verification matrix. Do not feed research-generated files into real books; native engine metadata, independently generated complete physical indexes, QuickBooks Open/Verify Data and actual SlowBooks posting/export integration remain outstanding. No merge.

### Desktop interoperability lab

- [Compare closed QBW and QBB company records after a restore or reopen](QUICKBOOKS_VALIDATION.md#closed-sa17-readback)
- [Compare the native projection against five Desktop reports](DESKTOP_REPORTS.md)
- [Check journal effects and optionally re-read a closed SDK export](SDK_EXPORT.md#optional-native-verification-before-publication)
- [Validate a disposable SA11 candidate through licensed tools](SA11_VALIDATION.md)

Public CI uses synthetic files and simulated SDK responses. These checks confer no QuickBooks compatibility or posting authorization.
