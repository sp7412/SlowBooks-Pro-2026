"""Check a freshly generated synthetic discovery fixture against its SQLite source.

This checks tables, columns, complete record multisets (including duplicates),
native-reader diagnostics and accounting checks independently of the fixture
writer. It does not prove native QuickBooks interoperability. Only use it on
known synthetic research fixtures. No source rows or calibration are printed.
"""
import argparse
from collections import Counter
from contextlib import closing
import hashlib
import json
from pathlib import Path
import sqlite3

from qbsynth.fileio import open_sqlite_readonly
from qbsynth.qbw.schema import classify
from verified_export import canonical, quote, tables


class VerificationError(ValueError):
    pass


def digest(path):
    h=hashlib.sha256()
    with open(path,"rb") as f:
        for b in iter(lambda:f.read(1024*1024),b""):
            h.update(b)
    return h.hexdigest()


def verify(source, decoded, *, fixture_path=None, manifest=None):
    """Compare full record multisets without relying on physical row order."""
    provenance=False
    if manifest is not None:
        if (fixture_path is None or not isinstance(manifest,dict) or
                manifest.get("format")!="qbsynth-discovery" or
                manifest.get("sha256")!=digest(fixture_path) or
                manifest.get("pages")!=Path(fixture_path).stat().st_size//4096 or
                manifest.get("reference_verified") is not True):
            raise VerificationError("external fixture provenance mismatch")
        provenance=True
    with closing(open_sqlite_readonly(source)) as a, closing(open_sqlite_readonly(decoded)) as b:
        a.execute("BEGIN"); b.execute("BEGIN")
        if a.execute("PRAGMA integrity_check").fetchone()!=("ok",):
            raise VerificationError("source SQLite integrity failed")
        if b.execute("PRAGMA integrity_check").fetchone()!=("ok",):
            raise VerificationError("decoded SQLite integrity failed")
        names=tables(a)
        if not names or tables(b)!=names:
            raise VerificationError("table or column mismatch")
        metrics=dict(b.execute("SELECT metric,count FROM _allocation_report"))
        if not provenance and metrics.get("synthetic_fixture")!=1:
            raise VerificationError("unlabeled fixtures require their external provenance")
        if provenance and metrics.get("native_candidate")!=1 and metrics.get("synthetic_fixture")!=1:
            raise VerificationError("reader did not recognize native-style layout")
        if metrics.get("verified_layout")!=1:
            raise VerificationError("no validated allocation layout")
        observed={}
        for name,exported,failed,catalog,incomplete in b.execute(
                "SELECT table_name,exported,failed,catalog_rows,long_incomplete FROM _export_report"):
            if name in observed:
                raise VerificationError("duplicate report owner")
            if failed or incomplete or catalog!=exported or name not in names:
                raise VerificationError("unreconciled report or unknown accounting table")
            observed[name]=exported
        if set(observed)!=set(names):
            raise VerificationError("report does not cover every source table")
        forward=dict(b.execute("SELECT metric,count FROM _forwarding_report"))
        if any(forward.get(key,0) for key in ("unresolved","cycles","duplicate_roots","chunk_target_conflicts")):
            raise VerificationError("unresolved references")
        total=0;cells=0
        for name,fields in names.items():
            cols=[classify(field) for field in fields]
            def values(db):
                return Counter(tuple(canonical(c,v) for c,v in zip(cols,row,strict=True))
                               for row in db.execute(f'SELECT * FROM {quote(name)}'))
            x,y=values(a),values(b)
            if x!=y or sum(y.values())!=observed[name]:
                # Do not print actual source records on mismatch.
                raise VerificationError("decoded record multiset mismatch")
            n=sum(x.values()); total+=n; cells+=n*len(cols)
        return {"format":"research fixture (external provenance)" if provenance else "declared research fixture",
                "native_compatible":False,"tables":len(names),"records":total,"cells":cells,
                "record_multiset_match":True,"allocation_report":metrics}


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source_sqlite")
    parser.add_argument("decoded_sqlite")
    parser.add_argument("--fixture",help="unlabeled generated QBW")
    parser.add_argument("--manifest",help="external generator JSON; binds the fixture hash")
    args=parser.parse_args()
    try:
        if Path(args.source_sqlite).resolve()==Path(args.decoded_sqlite).resolve():
            raise VerificationError("source and decoded files must be distinct")
        source_hash=digest(args.source_sqlite)
        manifest=None
        if args.manifest:
            with open(args.manifest,encoding="utf-8") as f:
                manifest=json.load(f)
        result=verify(args.source_sqlite,args.decoded_sqlite,fixture_path=args.fixture,manifest=manifest)
        if source_hash!=digest(args.source_sqlite):
            raise VerificationError("source SQLite changed during verification")
    except (OSError,sqlite3.Error,ValueError,TypeError) as exc:
        parser.exit(1,f"Verification refused ({type(exc).__name__}): structural or value mismatch.\n")
    print(json.dumps(result,sort_keys=True))


if __name__=="__main__":
    main()
