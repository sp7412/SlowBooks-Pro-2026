"""Rebuild a generated research QBW using just its validated catalog and records.

All original page addresses, tree nodes and physical parameters are discarded.
Only an explicit character-weight map may be needed for custom text indexes.
This is not a general repair utility. Never point it at live company books.
"""
from __future__ import annotations

import argparse
from collections import Counter
from contextlib import closing, redirect_stdout
from datetime import datetime
import hashlib
import io
import json
import os
from pathlib import Path
import tempfile

import native_company_catalog as catalog
import native_company_writer as writer
from native_company_writer import IndexSpec, Reference, require
from qbsynth.fileio import check_qbw_path, open_sqlite_readonly
from verified_export import tables, check_native_report
from verify_company_indexes import validated_image, _unique_object

COLUMN_FIELDS = ("name", "domain", "width", "scale", "nullable")


def _user_schema(image):
    """Translate verified catalog references to table/field names and local index IDs."""
    names = image.ds.names
    user = sorted(tid for tid, name in names.items() if name not in image.systems)
    schemas = {names[tid]: [{k: c[k] for k in COLUMN_FIELDS} for c in image.ds.schemas[tid]]
               for tid in user}
    require(schemas, "no company tables")
    indexes = []
    links = image.tables.get("ISYSFKEY", {})
    for key in sorted(image.definitions):
        tid, number = key
        if tid not in user:
            continue
        fields, parts, mapping = image.definitions[key]
        item = image.tables["ISYSIDX"][key]
        foreign = None
        if key in links:
            target = links[key]["primary_table_id"], links[key]["primary_index_id"]
            require(target[0] in user, "foreign link into a system catalog")
            parent = tuple(c["name"] for c in image.definitions[target][0])
            foreign = Reference(names[target[0]], target[1], parent)
        indexes.append(IndexSpec(names[tid], tuple(c["name"] for c in fields),
                                 item["index_name"], number, item["index_category"] == 1,
                                 item["unique"] != 4, mapping,
                                 tuple(p["order"] == "D" for p in parts), foreign))
    return schemas, indexes


def _match_records(db, image, schemas):
    """Compare the ordinary reader's export with a separate typed catalog walk."""
    expected = {name:[c["name"] for c in fields] for name,fields in schemas.items()}
    require(tables(db) == expected and not check_native_report(db,expected,exact=True),
            "reader reported missing data or incorrect schema")
    for tid, name in image.ds.names.items():
        if name in image.systems:
            continue
        rows = Counter(tuple(record[n] for n in expected[name])
                       for _,_,record in image.records[tid])
        require(rows == Counter(writer._rows(db,name,schemas[name])),
                "reader and typed catalog walk disagree")


def rebuild_company(source, destination, *, seed=1, created_at=None, collations=None):
    """Publish a fresh image only after both full-file walks and all comparisons pass."""
    import export11

    src, dest = Path(source), Path(destination)
    check_qbw_path(str(dest), False, inputs=(str(src),))
    created_at = created_at or datetime.now().replace(second=0,microsecond=0)
    with tempfile.TemporaryDirectory(dir=dest.parent, prefix=".rebuild-") as directory:
        snapshot = Path(directory)/"input.sqlite"
        raw = src.read_bytes()
        digest = hashlib.sha256(raw).hexdigest()
        before = validated_image(raw, collations=collations)
        del raw
        schemas, indexes = _user_schema(before)
        with redirect_stdout(io.StringIO()):
            export11.export(before.data, before.c7, str(snapshot), fixture=True)
        with closing(open_sqlite_readonly(snapshot)) as db:
            db.execute("BEGIN")
            require(db.execute("PRAGMA integrity_check").fetchone() == ("ok",),
                    "reader output failed SQLite integrity check")
            _match_records(db,before,schemas)
            del before
            specs = [IndexSpec(name, columns, "PK_"+name, 1, True, True)
                     for name,columns in catalog.PRIMARY.items()]
            staged, result = writer.stage_company(db, directory, {**catalog.SYSTEM, **schemas},
                                                   specs + indexes, seed, created_at)
            after = validated_image(staged.read_bytes(), collations=collations)
            require(_user_schema(after) == (schemas,indexes),
                    "rebuilt logical schema, indexes or foreign links differ")
            _match_records(db,after,schemas)
            require(hashlib.sha256(src.read_bytes()).hexdigest() == digest,
                    "input changed during rebuild")
            result.update(source_sha256=digest, physical_bytes_changed=digest != result["sha256"],
                          logical_schema_match=True, indexes_verified=True,
                          foreign_values_checked=after.report["foreign_values_checked"])
            os.link(staged,dest)
            return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source",type=Path)
    parser.add_argument("destination",type=Path)
    parser.add_argument("--seed",type=int,default=1)
    parser.add_argument("--created-at",type=datetime.fromisoformat)
    parser.add_argument("--collations",type=Path)
    args = parser.parse_args()
    weights = (json.loads(args.collations.read_text(encoding="utf-8"),
                          object_pairs_hook=_unique_object) if args.collations else None)
    print(json.dumps(rebuild_company(args.source,args.destination,seed=args.seed,
                                     created_at=args.created_at,collations=weights),sort_keys=True))


if __name__ == "__main__":
    main()
