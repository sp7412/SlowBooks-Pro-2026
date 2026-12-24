# Experimental QBW compatibility research

Tracks upstream #1778 (closed not planned). This isolated CLI is not a SlowBooks ledger importer or a genuine QuickBooks writer. No company data or full decoder/generator source archive is included; the generator and native-decoder patches below are reviewable separately. Run `python tools/qbw_research/qbw_research.py INPUT.qbw` for a bounded snapshot, SHA-256 and conservative header classification. A SQL Anywhere fingerprint is not proof of native compatibility.

Optional synthetic round-trip requires a separately obtained, trusted qbsynth installation: `python tools/qbw_research/qbw_research.py INPUT.qbw --synthetic-roundtrip NEW.qbw`. It validates staged accounting data and compares decoded tables before atomically publishing a new file. Existing outputs are refused. Run only on trusted synthetic fixtures in an isolated process; this is not a hardened hostile-file parser. No native QuickBooks support is claimed.

## Generator reliability patch

`patches/qbsynth-1.1.0.patch` applies to the separately supplied original `qbw_synth` source. From its root, run `git apply --check /path/to/qbsynth-1.1.0.patch` and then `git apply /path/to/qbsynth-1.1.0.patch`. Run `python -m pytest -q` (set `QBW_DECODER_DIR` for the optional legacy checks). The patch separates company creation, books start, transaction cutoff and file creation, adds optional v1 body SHA-256, streams encoded pages, preserves employee termination dates, and fixes output safety and large-list name collisions. Existing checksum-free v1 containers remain readable. This is deliberately not native QBW support.

## Native decoder performance patch

`patches/qbw-native-decoder-performance.patch` applies from the separately supplied original `qbw_tools` root. Use `git apply --check /path/to/qbw-native-decoder-performance.patch` then `git apply /path/to/qbw-native-decoder-performance.patch`. See the added `PERFORMANCE.md` for tests, reproducible synthetic benchmarks and calibration limitations. The patch preserves all 128 candidate multipliers and score/hint rules, learns correction rows via exact byte lookup, reuses decoded pages and streams SQLite rows while preserving external chunk handling and export reporting. No third-party runtime dependencies or genuine company bytes are added. Missing calibration is a clear refusal, not a guessed correction.

Verified locally on synthetic inputs: 343 generator tests with legacy checks and 10 new native decoder tests passed. A 3,400-page, 298,190-row (13.9 MB) fixture decoded in 68.757 s vs 312.545 s before with identical SQLite dump hashes and passing accounting checks. Wall times vary by CPU load. The benchmark supplies the synthetic fixture's C7 table; a separate generated calibration benchmark compared learned rows and hints exactly. Genuine-file validation remains outstanding.

Tests: `cd tools/qbw_research && python -m unittest discover`. Future gates: license clearance, independently generated genuine files, QuickBooks Verify Data, exact financial reconciliation, mapping, transactional posting, security review. Do not merge or ship as a production feature until those gates pass.
