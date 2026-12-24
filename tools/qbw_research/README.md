# Experimental QBW compatibility research

Tracks upstream #1778 (closed not planned). This isolated CLI is not a SlowBooks ledger importer or a genuine QuickBooks writer. No uploaded code or company data is included. Run `python tools/qbw_research/qbw_research.py INPUT.qbw` for a bounded snapshot, SHA-256 and conservative header classification. A SQL Anywhere fingerprint is not proof of native compatibility.

Optional synthetic round-trip requires a separately obtained, trusted qbsynth installation: `python tools/qbw_research/qbw_research.py INPUT.qbw --synthetic-roundtrip NEW.qbw`. It validates staged accounting data and compares decoded tables before atomically publishing a new file. Existing outputs are refused. Run only on trusted synthetic fixtures in an isolated process; this is not a hardened hostile-file parser. No native QuickBooks support is claimed.

Tests: `cd tools/qbw_research && python -m unittest discover`. Future gates: license clearance, independently generated genuine files, QuickBooks Verify Data, exact financial reconciliation, mapping, transactional posting, security review. Do not merge or ship as a production feature until those gates pass.
