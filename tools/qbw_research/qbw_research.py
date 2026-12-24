"""Experimental QBW inspection and synthetic round-trip; no ledger writes."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import stat
import tempfile

PAGE = 4096
LIMIT = 64 * 1024 * 1024
MARK = b"Sybase Inc., Copyright (c)20"

def snapshot(source, target):
    # Reject special files and symlinks; bound input even if it grows.
    fd = os.open(source, os.O_RDONLY | os.O_NONBLOCK | getattr(os, "O_NOFOLLOW", 0))
    with os.fdopen(fd, "rb") as src, open(target, "xb") as dst:
        before = os.fstat(src.fileno())
        if not stat.S_ISREG(before.st_mode) or before.st_size > LIMIT:
            raise ValueError("expected regular file of at most 64 MiB")
        digest = hashlib.sha256()
        size = 0
        while chunk := src.read(65536):
            size += len(chunk)
            if size > LIMIT:
                raise ValueError("input exceeds limit")
            digest.update(chunk)
            dst.write(chunk)
        after = os.fstat(src.fileno())
        if size != before.st_size or (before.st_size, before.st_mtime_ns, before.st_ctime_ns) != (after.st_size, after.st_mtime_ns, after.st_ctime_ns):
            raise ValueError("source changed during snapshot")
    return digest.hexdigest(), size

def classify(head, size):
    if size < PAGE or size % PAGE:
        return "invalid-size"
    if head[0x2c4:0x2c4 + len(MARK)] != MARK:
        return "unknown"
    try:
        meta = json.loads(head[0x400:0x800].split(b"\0", 1)[0])
    except (ValueError, UnicodeError):
        return "unverified-sql-anywhere-fingerprint"
    if not isinstance(meta, dict) or meta.get("format") != "qbsynth-qbw":
        return "unverified-sql-anywhere-fingerprint"
    if type(meta.get("version")) is not int or meta["version"] != 1:
        return "unsupported-synthetic-version"
    if type(meta.get("pages")) is not int or meta["pages"] != size // PAGE or type(meta.get("key_seed")) is not int:
        return "invalid-synthetic-header"
    return "synthetic-v1"

def inspect(source, output=None):
    with tempfile.TemporaryDirectory(prefix="qbw-research-") as tmp:
        root = Path(tmp)
        copy = root / "source.qbw"
        digest, size = snapshot(source, copy)
        with copy.open("rb") as f:
            kind = classify(f.read(PAGE), size)
        report = {"format": kind, "sha256": digest, "bytes": size, "native_compatibility_verified": False}
        if output is None:
            return report
        if kind != "synthetic-v1":
            raise ValueError("round-trip only supports explicitly synthetic v1 input")
        if Path(output).suffix.lower() != ".qbw":
            raise ValueError("output must end in .qbw")
        # Optional separately obtained engine; no third-party source bundled.
        from qbsynth.qbw.reader import read_qbw, export_sqlite
        from qbsynth.qbw.writer import write_qbw
        from qbsynth.validate import validate
        db = root / "staging.sqlite"
        result = root / "result.qbw"
        original = read_qbw(str(copy))
        counts = export_sqlite(str(copy), str(db))
        validation = validate(str(db))
        if not validation.ok:
            raise ValueError("accounting validation failed; no output published")
        write_qbw(str(db), str(result), key_seed=original.key_seed)
        if result.stat().st_size > LIMIT:
            raise ValueError("output exceeds limit")
        reread = read_qbw(str(result))
        if original.tables != reread.tables:
            raise ValueError("decoded tables differ; no output published")
        # Stage in destination directory and atomically link without replacement.
        dest = Path(output)
        with tempfile.NamedTemporaryFile(dir=dest.parent, prefix=".qbw-", delete=False) as stage:
            staged = Path(stage.name)
            try:
                with result.open("rb") as src:
                    shutil.copyfileobj(src, stage)
                stage.flush()
                os.fsync(stage.fileno())
                os.link(staged, dest)
            finally:
                staged.unlink(missing_ok=True)
        report.update({"tables": len(counts), "rows": sum(counts.values()), "round_trip": "synthetic-only"})
        return report

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source")
    parser.add_argument("--synthetic-roundtrip", metavar="NEW_QBW")
    args = parser.parse_args()
    try:
        print(json.dumps(inspect(args.source, args.synthetic_roundtrip), sort_keys=True))
    except (OSError, ValueError, ImportError) as exc:
        parser.exit(1, f"QBW research operation refused: {type(exc).__name__}\n")

if __name__ == "__main__":
    main()
