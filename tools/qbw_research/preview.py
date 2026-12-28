"""Synthetic QBW staging adapter; no SlowBooks ledger writes."""
from pathlib import Path
import tempfile
from qbw_research import snapshot
from qbsynth.qbw import export_sqlite, read_qbw
from qbsynth.validate import validate

def preview(source):
    with tempfile.TemporaryDirectory(prefix="qbw-preview-") as tmp:
        q, db = Path(tmp)/"source.qbw", Path(tmp)/"stage.sqlite"
        digest, size = snapshot(source, q)
        counts = export_sqlite(str(q), str(db))
        result = validate(str(db))
        return {"format": "synthetic-qbw", "sha256": digest, "bytes": size,
                "counts": counts, "valid": result.ok, "issues": result.issues,
                "native_compatibility_verified": False}
