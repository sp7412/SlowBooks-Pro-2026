# Experimental QBW compatibility research

Tracks upstream #1778 (closed not planned). This isolated CLI is not a SlowBooks ledger importer or a genuine QuickBooks writer. No company data or full decoder/generator source archive is included; the generator reliability patch below is reviewable separately. Run `python tools/qbw_research/qbw_research.py INPUT.qbw` for a bounded snapshot, SHA-256 and conservative header classification. A SQL Anywhere fingerprint is not proof of native compatibility.

Optional synthetic round-trip requires a separately obtained, trusted qbsynth installation: `python tools/qbw_research/qbw_research.py INPUT.qbw --synthetic-roundtrip NEW.qbw`. It validates staged accounting data and compares decoded tables before atomically publishing a new file. Existing outputs are refused. Run only on trusted synthetic fixtures in an isolated process; this is not a hardened hostile-file parser. No native QuickBooks support is claimed.

## Generator reliability patch

`patches/qbsynth-1.1.0.patch` applies to the separately supplied original `qbw_synth` source. From its root, run `git apply --check /path/to/qbsynth-1.1.0.patch` and then `git apply /path/to/qbsynth-1.1.0.patch`. Run `python -m pytest -q` (set `QBW_DECODER_DIR` for the optional legacy checks). The patch separates company creation, books start, transaction cutoff and file creation, adds optional v1 body SHA-256, streams encoded pages, preserves employee termination dates, and fixes output safety and large-list name collisions. Existing checksum-free v1 containers remain readable. This is deliberately not native QBW support.

Tests: `cd tools/qbw_research && python -m unittest discover`. Future gates: license clearance, independently generated genuine files, QuickBooks Verify Data, exact financial reconciliation, mapping, transactional posting, security review. Do not merge or ship as a production feature until those gates pass.
