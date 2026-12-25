"""Verified qbsynth v1 export of a decoded SQLite snapshot, not a native QBW writer."""
from __future__ import annotations

import argparse
from contextlib import closing
import itertools
import json
import os
from pathlib import Path
import sqlite3
import tempfile

from qbsynth.fileio import check_qbw_path, open_sqlite_readonly
from qbsynth.model import fmt_cents, parse_cents
from qbsynth.qbw import schema
from qbsynth.qbw.reader import export_sqlite
from qbsynth.qbw.rows import enc_value
from qbsynth.qbw.writer import write_qbw

REPORT = "_export_report"
DIAGNOSTIC_TABLES = (REPORT, "_forwarding_report", "_allocation_report")


class VerificationError(ValueError):
    pass


def quote(name):
    return '"' + name.replace('"', '""') + '"'


def tables(db):
    return {
        name: [row[1] for row in db.execute(f"PRAGMA table_info({quote(name)})")]
        for (name,) in db.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name NOT IN (?,?,?) ORDER BY rowid", DIAGNOSTIC_TABLES
        )
    }


def canonical(col, value):
    if value is None:
        return None
    if col.domain == schema.DOM_NUMERIC:
        if value == "" or not isinstance(value, (str, int)):
            raise VerificationError("unsupported numeric representation")
        value = fmt_cents(parse_cents(value))
    elif col.domain == schema.DOM_DATE and isinstance(value, str):
        if len(value) == 19 and value[10:] == " 00:00:00":
            value = value[:10]
    # Validate before writing. Do not silently truncate precision or coerce types.
    enc_value(col, value)
    return value


def rows(db, name, columns):
    for row in db.execute(f"SELECT * FROM {quote(name)} ORDER BY rowid"):
        try:
            yield tuple(canonical(c, v) for c, v in zip(columns, row, strict=True))
        except (ValueError, TypeError, OverflowError) as exc:
            raise VerificationError("unsupported source value, export aborted") from exc


def check_native_report(db, names):
    fields = {r[1] for r in db.execute(f"PRAGMA table_info({quote(REPORT)})")}
    required = {"table_name", "exported", "failed", "catalog_rows", "long_incomplete"}
    if not required <= fields:
        raise VerificationError("native decoder completeness report missing or unsupported")
    if db.execute("SELECT 1 FROM sqlite_master WHERE name='_forwarding_report' AND type='table'").fetchone():
        metrics = dict(db.execute("SELECT metric,count FROM _forwarding_report"))
        if metrics.get("unresolved", 0) or metrics.get("duplicate_roots", 0) or metrics.get("cycles", 0) or metrics.get("chunk_target_conflicts", 0):
            raise VerificationError("native forwarding pointers unresolved")
    seen = set()
    unknown_catalog_counts = 0
    for name, count, failed, catalog, partial in db.execute(
        f"SELECT table_name,exported,failed,catalog_rows,long_incomplete FROM {quote(REPORT)}"
    ):
        if name is None or name in seen or failed != 0 or partial != 0:
            raise VerificationError("native decoder reports failed or ambiguous records")
        seen.add(name)
        if catalog is None:
            unknown_catalog_counts += 1
        elif catalog != count:
            raise VerificationError("native decoder catalog count differs")
        if name in names:
            actual = db.execute(f"SELECT count(*) FROM {quote(name)}").fetchone()[0]
            if actual != count:
                raise VerificationError("native decoder row count differs")
        elif count != 0:
            raise VerificationError("native decoder reports missing table")
    if not names.keys() <= seen:
        raise VerificationError("native decoder report does not cover all tables")
    return unknown_catalog_counts


def verified_export(source, destination, *, key_seed=1, native_report=True):
    """Export supported decoded rows atomically, only after full read-back equality.

    Report metadata is not accounting data and is recreated by the reader. This
    does not prove native input completeness or QuickBooks interoperability.
    """
    source, destination = os.fspath(source), os.fspath(destination)
    check_qbw_path(destination, False, inputs=[source])
    with tempfile.TemporaryDirectory(prefix=".qbsynth-verify-", dir=Path(destination).absolute().parent) as tmp:
        normalized, rebuilt, replay = (os.path.join(tmp, n) for n in ("source.sqlite", "rebuilt.qbw", "replay.sqlite"))
        with closing(open_sqlite_readonly(source)) as src, closing(sqlite3.connect(normalized)) as out:
            src.execute("BEGIN")
            names = tables(src)
            if not names:
                raise VerificationError("no data tables")
            unknown_catalog = check_native_report(src, names) if native_report else None
            total = 0
            for name, fields in names.items():
                columns = [schema.classify(c) for c in fields]
                out.execute(f"CREATE TABLE {quote(name)} ({', '.join(map(quote, fields))})")
                marks = ",".join("?" for _ in fields)
                out.executemany(f"INSERT INTO {quote(name)} VALUES ({marks})", rows(src, name, columns))
                total += out.execute(f"SELECT count(*) FROM {quote(name)}").fetchone()[0]
            out.commit()
        written = write_qbw(normalized, rebuilt, key_seed=key_seed)
        exported = export_sqlite(rebuilt, replay)
        with closing(open_sqlite_readonly(normalized)) as a, closing(open_sqlite_readonly(replay)) as b:
            if tables(a) != tables(b):
                raise VerificationError("read-back table or column mismatch")
            checked = 0
            for name, fields in names.items():
                cols = [schema.classify(c) for c in fields]
                sentinel = object()
                for x, y in itertools.zip_longest(rows(a, name, cols), rows(b, name, cols), fillvalue=sentinel):
                    if x != y:
                        raise VerificationError("read-back row mismatch")
                    checked += 1
            if checked != total or written["rows"] != total or sum(exported.values()) != total:
                raise VerificationError("read-back count mismatch")
        # The temporary directory is private; use an atomic exclusive link.
        os.chmod(rebuilt, 0o600)
        os.link(rebuilt, destination)
        return {"format": "qbsynth-qbw-v1", "native_compatible": False,
                "tables": len(names), "rows": total, "pages": written["pages"],
                "unknown_catalog_counts": unknown_catalog, "semantic_match": True}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("decoded_sqlite")
    parser.add_argument("synthetic_qbw")
    parser.add_argument("--key-seed", type=int, default=1)
    parser.add_argument("--synthetic-source", action="store_true",
                        help="skip native accounting report gate for a known synthetic fixture only")
    args = parser.parse_args()
    try:
        result = verified_export(args.decoded_sqlite, args.synthetic_qbw, key_seed=args.key_seed,
                                 native_report=not args.synthetic_source)
    except (ValueError, OSError, sqlite3.Error) as exc:
        # Errors from underlying row codecs can contain private data; don't print them.
        parser.exit(1, f"Export refused ({type(exc).__name__}); no output published.\n")
    print(json.dumps(result, sort_keys=True))


if __name__ == "__main__":
    main()
