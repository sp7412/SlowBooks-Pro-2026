"""Compare closed, disposable SA17 QBW files or supported QBB company streams."""

import argparse
from contextlib import closing
import json
import os
from pathlib import Path
import sqlite3
import struct
import tempfile

import migration_stage as stage
from qbw_research import LIMIT, snapshot
from quickbooks_validation import _digest, require
from sa17_catalog import physical

KINDS = ("account", "journal", "application", "party", "item", "document")


def _value(value):
    # Preserve exact API representations, including numeric strings, embedded
    # NULs and IEEE signed zero. Never fall back to a lossy display string.
    if value is None:
        return b"n"
    if type(value) is bool:
        return b"t" if value else b"f"
    if type(value) is int:
        return b"i" + str(value).encode("ascii")
    if type(value) is float:
        return b"d" + struct.pack(">d", value)
    if type(value) is bytes:
        return b"b" + value
    require(type(value) is str, "unsupported cell type")
    return b"s" + value.encode("utf8")


def _pack(values):
    return b"".join(len(v).to_bytes(8, "big") + v for v in map(_value, values))


def _rows(table):
    names = [c.name for c in table.columns]
    require(len(set(names)) == len(names), "ambiguous column names")
    count = 0
    for raw in table.rows():
        row = raw.to_dict()
        require(len(row) == len(names), "incomplete row")
        yield _pack(row[name] for name in names)
        count += 1
    require(count == table.row_count, "incomplete cursor")


def _add(db, kind, ident, values, sign):
    db.executemany(
        """INSERT INTO counts VALUES(?,?,?,?)
           ON CONFLICT(kind,ident,payload) DO UPDATE SET delta=delta+excluded.delta""",
        ((kind, ident, data, sign) for data in values),
    )


def _load(db, source, root, sign):
    with stage._candidate(source) as (image, backup):
        copy = root / "company.qbw"
        digest, _ = snapshot(image, copy)
        private = root / "ledger.stage"
        summary = stage.from_sa17(copy, private)
        import sa17

        with sa17.Database.open(str(copy)) as reader:
            catalog = physical(reader)
            cells = 0
            seen = set()
            for t in reader.tables():
                require(t.id not in seen and t.id in catalog, "ambiguous table")
                seen.add(t.id)
                schema = [t.name, [c.model_dump(mode="json") for c in t.columns]]
                _add(db, "schema", t.id, [stage._json(schema)], sign)
                _add(db, "row", t.id, _rows(t), sign)
                cells += len(t.columns) * t.row_count
            require(seen == catalog.keys(), "missing tables")
        with closing(
            sqlite3.connect(private.as_uri() + "?mode=ro", uri=True)
        ) as ledger:
            for kind, data in ledger.execute("SELECT kind,data FROM records"):
                if kind == "source":
                    require(json.loads(data)["sha256"] == digest, "stage mismatch")
                    continue
                require(kind in KINDS, "unsupported stage record")
                _add(db, kind, 0, [data], sign)
        require(_digest(copy) == digest, "changed snapshot")
        return dict(
            tables=len(catalog),
            rows=sum(v[2] for v in catalog.values()),
            cells=cells,
            posting_lines=summary["posting_lines"],
            auxiliary_streams_excluded=(
                backup["auxiliary_streams_omitted"] if backup else 0
            ),
        )


def _differences(db):
    result = {}
    for kind in ("schema", "row", *KINDS):
        missing, additional, groups = db.execute(
            """SELECT coalesce(sum(max(delta,0)),0),coalesce(sum(max(-delta,0)),0),
                      count(DISTINCT ident) FROM counts WHERE kind=? AND delta<>0""",
            (kind,),
        ).fetchone()
        result[kind] = dict(missing=missing, additional=additional)
        if kind in ("schema", "row"):
            result[kind]["affected_tables"] = groups
    return result


def compare(reference, candidate):
    stage._enabled()
    paths = [Path(reference), Path(candidate)]
    require(
        all(
            p.is_file() and not p.is_symlink() and p.suffix.lower() in (".qbw", ".qbb")
            for p in paths
        )
        and not paths[0].samefile(paths[1]),
        "expected two distinct regular inputs",
    )
    stats = [p.stat() for p in paths]
    require(all(0 < info.st_size <= LIMIT for info in stats), "invalid file size")
    digests = [_digest(p) for p in paths]
    with tempfile.TemporaryDirectory(prefix="desktop-readback-") as directory:
        root = Path(directory).resolve()
        with closing(sqlite3.connect(root / "diff.sqlite")) as db, db:
            db.execute("PRAGMA temp_store=MEMORY")
            db.execute(
                """CREATE TABLE counts(kind TEXT,ident INTEGER,payload BLOB,delta INTEGER,
                        PRIMARY KEY(kind,ident,payload)) WITHOUT ROWID"""
            )
            inputs = []
            for path, sign in zip(paths, (1, -1)):
                with tempfile.TemporaryDirectory(dir=root) as work:
                    inputs.append(_load(db, path, Path(work), sign))
            differences = _differences(db)
    for path, stat, digest in zip(paths, stats, digests):
        require(
            not path.is_symlink()
            and os.path.samestat(stat, path.stat())
            and _digest(path) == digest,
            "source changed",
        )
    return dict(
        format="sa17-closed-readback-v1",
        reference=inputs[0],
        candidate=inputs[1],
        differences=differences,
        matching=not any(d["missing"] or d["additional"] for d in differences.values()),
        identical_input_bytes=digests[0] == digests[1],
        postable=False,
        engine_verified=False,
        desktop_verified=False,
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("reference")
    parser.add_argument("candidate")
    args = parser.parse_args()
    try:
        report = compare(args.reference, args.candidate)
    except Exception:
        parser.exit(1, "Closed file comparison incomplete. No approval issued.\n")
    print(json.dumps(report, sort_keys=True))
    return 0 if report["matching"] else 2


if __name__ == "__main__":
    raise SystemExit(main())
