"""Check a freshly generated synthetic discovery fixture against its SQLite source.

This checks tables, columns, complete record multisets (including duplicates),
native-reader diagnostics and accounting checks independently of the fixture
writer. It does not prove native QuickBooks interoperability. Only use it on
known synthetic research fixtures. No source rows or calibration are printed.
"""
import argparse
from contextlib import closing
import hashlib
import json
from pathlib import Path
import sqlite3

from qbsynth.fileio import open_sqlite_readonly
from qbsynth.qbw.schema import classify
from verified_export import canonical, tables
from snapshot_checks import forwarding, fixture_metrics, compare_multisets, RecordDifference, check_native_report, VerificationError


def digest(path):
    h=hashlib.sha256()
    with open(path,"rb") as f:
        for b in iter(lambda:f.read(1024*1024),b""):
            h.update(b)
    return h.hexdigest()


def verify(source, decoded, *, fixture_path=None, manifest=None):
    """Compare full record multisets without relying on physical row order."""
    if Path(source).samefile(decoded):
        raise VerificationError("source and decoded files must be distinct")
    provenance=False
    if manifest is not None:
        if (fixture_path is None or not isinstance(manifest,dict) or
                manifest.get("format")!="qbsynth-discovery" or
                manifest.get("sha256")!=digest(fixture_path) or
                Path(fixture_path).stat().st_size != manifest.get("pages", 0)*4096 or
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
        metrics=fixture_metrics(b)
        if not provenance and metrics.get("synthetic_fixture")!=1:
            raise VerificationError("unlabeled fixtures require their external provenance")
        if provenance and metrics.get("native_candidate")!=1 and metrics.get("synthetic_fixture")!=1:
            raise VerificationError("reader did not recognize native-style layout")
        if metrics.get("verified_layout")!=1:
            raise VerificationError("no validated allocation layout")
        if check_native_report(b,names,exact=True):
            raise VerificationError("missing catalog counts")
        forwarding(b)
        def normalize(fields):
            cols=[classify(field) for field in fields]
            return lambda row: tuple(canonical(c,v) for c,v in zip(cols,row,strict=True))
        counts=compare_multisets(a,b,names,normalize)
        return {"format":"research fixture (external provenance)" if provenance else "declared research fixture",
                "native_compatible":False,"tables":len(names),**counts,"allocation_report":metrics}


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
    except RecordDifference as exc:
        print(json.dumps(exc.summary,sort_keys=True))
        parser.exit(1)
    except (OSError,sqlite3.Error,ValueError,TypeError,OverflowError) as exc:
        print(json.dumps({"verification_failed":True,"native_compatible":False}))
        parser.exit(1,f"Verification refused ({type(exc).__name__}): structural or value mismatch.\n")
    print(json.dumps(result,sort_keys=True))


if __name__=="__main__":
    main()
