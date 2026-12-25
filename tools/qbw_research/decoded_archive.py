"""Lossless *decoded SQLite* snapshot envelope using qbsynth v1.

This is not a native QBW layout or a proof of native decoder completeness.
It uses qbsynth's actual writer/reader but preserves arbitrary already-decoded
SQL values in a separately labeled archive table, not native accounting rows.
"""
from __future__ import annotations
import argparse
import base64
from contextlib import closing
import itertools
import json
import os
from pathlib import Path
import sqlite3
import struct
import tempfile



VERSION = "decoded-sqlite-envelope-v1"


class ArchiveError(ValueError):
    pass


def quote(name):
    return '"' + name.replace('"', '""') + '"'


def value(v):
    if v is None:
        return ["n"]
    if type(v) is int:
        return ["i", str(v)]
    if type(v) is float:
        return ["f", struct.pack(">d", v).hex()]
    if type(v) is str:
        return ["s", v]
    if type(v) is bytes:
        return ["b", base64.b64encode(v).decode("ascii")]
    raise ArchiveError("unsupported SQLite storage class")


def unpack(v):
    if not isinstance(v, list):
        raise ArchiveError("invalid encoded cell")
    try:
        result = _decode_cell(v)
        if value(result) != v or (type(result) is float and result != result):
            raise ArchiveError("lossy or noncanonical cell")
        return result
    except (TypeError, ValueError, struct.error):
        raise ArchiveError("invalid encoded cell") from None


def _decode_cell(v):
    if v == ["n"]: return None
    if len(v) != 2: raise ArchiveError("invalid cell")
    k, data = v
    if k == "i": return int(data)
    if k == "f": return struct.unpack(">d", bytes.fromhex(data))[0]
    if k == "s" and isinstance(data,str): return data
    if k == "b": return base64.b64decode(data,validate=True)
    raise ArchiveError("invalid encoded cell")


def blob(record):
    return json.dumps(record, ensure_ascii=True, separators=(",", ":"), allow_nan=False).encode("ascii")


def records(db):
    yield ["format", VERSION]
    for (name,) in db.execute("SELECT name FROM sqlite_master WHERE type='table' ORDER BY rowid"):
        cols = [r[1] for r in db.execute(f"PRAGMA table_info({quote(name)})")]
        if not cols:
            raise ArchiveError("empty table schema")
        yield ["table", name, cols]
        for row in db.execute(f"SELECT * FROM {quote(name)} ORDER BY rowid"):
            if len(row) != len(cols): raise ArchiveError("unsupported source table shape")
            yield ["row", [value(v) for v in row]]
        yield ["end"]


def read_records(db):
    expected = 0
    for rid, group in itertools.groupby(
        db.execute("SELECT record_id,chunk_id,value FROM archive_chunks ORDER BY record_id,chunk_id"),
        key=lambda row:row[0],
    ):
        if type(rid) is not int or rid != expected: raise ArchiveError("record gap")
        expected += 1
        parts = []
        for expected_chunk, (_,cid,text) in enumerate(group):
            if type(cid) is not int or cid != expected_chunk or not isinstance(text,str) or not text:
                raise ArchiveError("chunk gap")
            parts.append(text)
        raw = base64.b64decode("".join(parts),validate=True)
        yield json.loads(raw)


def restore(db, dest):
    """Restore atomically without committing the caller's unrelated writes."""
    dest.execute("SAVEPOINT decoded_restore")
    try:
        _restore_records(db, dest)
    except BaseException:
        dest.execute("ROLLBACK TO decoded_restore")
        dest.execute("RELEASE decoded_restore")
        raise
    dest.execute("RELEASE decoded_restore")


def _restore_records(db, dest):
    current = None
    columns = None
    saw_header = False
    for rec in read_records(db):
        if not isinstance(rec, list) or not rec:
            raise ArchiveError("invalid record")
        if not saw_header:
            if rec != ["format", VERSION]: raise ArchiveError("invalid envelope")
            saw_header = True
        elif rec[0] == "table" and len(rec) == 3 and current is None:
            _,current,columns = rec
            if (not isinstance(current, str) or not isinstance(columns, list)
                    or not columns or not all(isinstance(c, str) for c in columns)):
                raise ArchiveError("invalid schema")
            dest.execute(f"CREATE TABLE {quote(current)} ({', '.join(map(quote,columns))})")
        elif rec[0] == "row" and len(rec) == 2 and current is not None:
            if not isinstance(rec[1], list):
                raise ArchiveError("invalid row")
            values = [unpack(v) for v in rec[1]]
            if len(values) != len(columns): raise ArchiveError("column count mismatch")
            dest.execute(f"INSERT INTO {quote(current)} VALUES ({','.join('?' for _ in columns)})", values)
        elif rec == ["end"] and current is not None:
            current = None
        else: raise ArchiveError("invalid record order")
    if not saw_header or current is not None: raise ArchiveError("incomplete envelope")


def archive(source, target):
    from qbsynth.fileio import check_qbw_path, open_sqlite_readonly
    from qbsynth.qbw.writer import write_qbw
    from qbsynth.qbw.reader import export_sqlite

    source, target = os.fspath(source), os.fspath(target)
    check_qbw_path(target,False,inputs=[source])
    with tempfile.TemporaryDirectory(prefix=".decoded-archive-",dir=Path(target).absolute().parent) as temp:
        dbpath, qbw, replay, restored = (os.path.join(temp,p) for p in ("envelope.sqlite","archive.qbw","replay.sqlite","restored.sqlite"))
        with closing(open_sqlite_readonly(source)) as src, closing(sqlite3.connect(dbpath)) as enc:
            src.execute("BEGIN")  # single immutable source snapshot
            enc.execute("CREATE TABLE archive_chunks(record_id,chunk_id,value)")
            counts = {"tables":0, "rows":0}
            for rid, rec in enumerate(records(src)):
                if rec[0] == "table": counts["tables"] += 1
                if rec[0] == "row": counts["rows"] += 1
                payload = base64.b64encode(blob(rec)).decode("ascii")
                enc.executemany("INSERT INTO archive_chunks VALUES(?,?,?)",
                                ((rid,i//2000,payload[i:i+2000]) for i in range(0,len(payload),2000)))
            enc.commit()
            written = write_qbw(dbpath,qbw,key_seed=1)
            export_sqlite(qbw,replay)
            with closing(open_sqlite_readonly(replay)) as rb, closing(sqlite3.connect(restored)) as result:
                restore(rb,result)
                missing = object()
                for a,b in itertools.zip_longest(records(src),records(result),fillvalue=missing):
                    if a != b: raise ArchiveError("lossless value or schema comparison failed")
            os.chmod(qbw,0o600)
            os.link(qbw,target)
        return {**counts,"format":VERSION,"qbw_pages":written["pages"],"exact_decoded_values":True,
                "native_compatible":False,"native_complete":False}


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("decoded_sqlite")
    p.add_argument("synthetic_qbw")
    a=p.parse_args()
    try: print(json.dumps(archive(a.decoded_sqlite,a.synthetic_qbw),sort_keys=True))
    except (ValueError,OSError,sqlite3.Error):
        p.exit(1,"Decoded archive refused; no output published.\n")


if __name__ == "__main__":
    main()
