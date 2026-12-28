"""Local, opt-in SQL Anywhere 11 checks for a disposable generated image.

Requires an already configured Windows ODBC DSN. See SA11_VALIDATION.md.
No database creation, update, recovery, or arbitrary SQL interface.
"""
import argparse
from contextlib import closing, contextmanager
import ctypes as ct
import hashlib
import json
import os
from pathlib import Path
import re
import sqlite3
import sys


class ValidationError(ValueError):
    """Static failure category. Driver diagnostics can contain sensitive data."""


def _require(ok, category):
    if not ok:
        raise ValidationError(category)


# Use the Windows ODBC 3 ABI directly. A wrapper which silently accepts
# SQL_SUCCESS_WITH_INFO would lose evidence of truncation and other warnings.
_SUCCESS, _NO_DATA, _NULL, _NTS = 0, 100, -1, -3
_ENV, _DBC, _STMT = 1, 2, 3
_ODBC_VERSION, _ODBC3, _C_WCHAR = 200, 3, -8


def _driver():
    _require(sys.platform == "win32", "windows_odbc_required")
    api = ct.WinDLL("odbc32.dll", winmode=0x800)  # LOAD_LIBRARY_SEARCH_SYSTEM32
    h, s, i, w = ct.c_void_p, ct.c_short, ct.c_int, ct.c_wchar_p
    signatures = {
        "SQLAllocHandle": (s, h, ct.POINTER(h)), "SQLFreeHandle": (s, h),
        "SQLSetEnvAttr": (h, i, h, i), "SQLConnectW": (h, w, s, w, s, w, s),
        "SQLDisconnect": (h,), "SQLExecDirectW": (h, w, i),
        "SQLNumResultCols": (h, ct.POINTER(s)), "SQLFetch": (h,),
        "SQLGetData": (h, ct.c_ushort, s, h, ct.c_ssize_t, ct.POINTER(ct.c_ssize_t)),
        "SQLMoreResults": (h,),
    }
    for name, signature in signatures.items():
        function = getattr(api, name)
        function.argtypes, function.restype = signature, s
    return api


def _success(rc):
    _require(rc == _SUCCESS, "odbc_error_or_warning")


@contextmanager
def _handle(api, kind, parent=None):
    handle = ct.c_void_p()
    rc = api.SQLAllocHandle(kind, parent, ct.byref(handle))
    try:
        _success(rc)
        _require(handle.value, "missing_odbc_handle")
        yield handle
    finally:
        if handle.value and rc in (0, 1):
            _success(api.SQLFreeHandle(kind, handle))


@contextmanager
def _connect(dsn):
    api = _driver()
    with _handle(api, _ENV) as env:
        _success(api.SQLSetEnvAttr(env, _ODBC_VERSION, _ODBC3, 0))
        with _handle(api, _DBC, env) as db:
            rc = api.SQLConnectW(db, dsn, _NTS, None, 0, None, 0)
            try:
                _success(rc)
                yield _Session(api, db)
            finally:
                if rc in (0, 1):
                    _success(api.SQLDisconnect(db))


class _Session:
    def __init__(self, api, db):
        self.api, self.db = api, db

    def _cell(self, stmt, index):
        buffer = ct.create_string_buffer(8192)
        n = ct.c_ssize_t()
        _success(self.api.SQLGetData(stmt, index, _C_WCHAR, buffer, len(buffer), ct.byref(n)))
        if n.value == _NULL:
            return None
        _require(0 <= n.value <= len(buffer)-2 and not n.value % 2, "invalid_odbc_length")
        value = buffer.raw[:n.value].decode("utf-16-le")
        _require("\0" not in value, "invalid_odbc_value")
        return value

    def run(self, sql, width=0, count=0):
        """Require one complete result of exactly the requested shape."""
        with _handle(self.api, _STMT, self.db) as stmt:
            _success(self.api.SQLExecDirectW(stmt, sql, _NTS))
            size = ct.c_short()
            _success(self.api.SQLNumResultCols(stmt, ct.byref(size)))
            _require(size.value == width, "unexpected_result_columns")
            rows = []
            if width:
                for _ in range(count):
                    _success(self.api.SQLFetch(stmt))
                    rows.append(tuple(self._cell(stmt, i+1) for i in range(width)))
                _require(self.api.SQLFetch(stmt) == _NO_DATA, "extra_or_incomplete_rows")
            _require(self.api.SQLMoreResults(stmt) == _NO_DATA, "extra_or_incomplete_results")
            return rows


_IDENTITY = """SELECT PROPERTY('ProductName'), PROPERTY('ProductVersion'),
    DB_PROPERTY('File'), DB_PROPERTY('ReadOnly'), DB_PROPERTY('ConnCount'),
    CONNECTION_PROPERTY('CommNetworkLink'), DB_PROPERTY('DriveType'),
    DB_PROPERTY('PageSize'), DB_PROPERTY('FileSize'), DB_PROPERTY('FreePages'),
    DB_PROPERTY('Checksum'), DB_PROPERTY('EncryptionScope'), DB_PROPERTY('Collation'),
    DB_PROPERTY('NcharCollation')"""

_BASE = """SELECT table_id, table_name, USER_NAME(creator)
    FROM SYS.SYSTAB WHERE table_type = 1"""

# Never select business values or authentication catalogs. Use the public
# system views to corroborate IDs, types, key order, roots and relationships.
_FIELDS = {
    "ISYSTABCOL": "table_id column_id column_name domain_id width scale nulls",
    "ISYSIDX": "table_id index_id index_name phys_index_id index_category unique",
    "ISYSIDXCOL": "table_id index_id sequence column_id order primary_column_id",
    "ISYSPHYSIDX": "table_id phys_index_id root depth leaf_page_count key_value_count",
    "ISYSFKEY": "foreign_table_id foreign_index_id primary_table_id primary_index_id match_type check_on_commit nulls",
}


def _identity(db, path, stats):
    row, = db.run(_IDENTITY, 14, 1)
    (product, version, filename, mode, connections, link, drive, size, total,
     free, checksum, scope, collation, nchar) = row
    _require(product == "SQL Anywhere" and re.fullmatch(r"11\.0\.\d+\.\d+", version or ""),
             "wrong_engine")
    _require(mode == "On" and connections == "1" and link == "SharedMemory"
             and drive in ("FIXED", "RAMDISK"), "unverified_local_read_only_session")
    _require(filename and Path(filename).is_absolute() and Path(filename) == path
             and os.path.samefile(path, filename), "wrong_database_file")
    _require(size == "4096" and total == str(stats["pages"]), "wrong_database_size")
    _require(free == str(stats["free_pages"]), "free_page_mismatch")
    _require(scope == "NONE", "unsupported_encryption_scope")
    _require(checksum in ("On", "Off") and collation and nchar, "missing_engine_properties")
    # Compare collation names locally. Never return driver-supplied names.
    return version, checksum, collation, nchar


def _identifier(name):
    # Reject unusual names even if valid in SQL. Only these delimited
    # identifiers can be inserted into a statement.
    _require(isinstance(name, str) and re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]{0,127}", name),
             "unsupported_identifier")
    return '"' + name + '"'


def _inventory(db, image):
    names = image.ds.names
    qualified = {}
    for tid, table, owner in db.run(_BASE, 3, len(names)):
        _require(tid and tid.isascii() and tid.isdecimal() and int(tid) not in qualified
                 and table and names.get(int(tid)) == table, "base_table_mismatch")
        qualified[int(tid)] = _identifier(owner) + "." + _identifier(table)
    _require(qualified.keys() == names.keys(), "incomplete_table_inventory")
    for name, fields in _FIELDS.items():
        cols = fields.split()
        projection = ", ".join("s." + _identifier(c) for c in cols)
        sql = (f"SELECT {projection} FROM SYS.{name[1:]} AS s "
               f"JOIN SYS.SYSTAB AS t ON t.table_id=s.{cols[0]} WHERE t.table_type = 1")
        expected = {tuple(None if r[c] is None else str(r[c]) for c in cols)
                    for r in image.tables.get(name, {}).values()}
        actual = db.run(sql, len(cols), len(expected))
        _require(len(actual) == len(expected) and set(actual) == expected, "catalog_mismatch")
    return qualified


def _column_counts(image, tid):
    # Bounded batches avoid exceeding the projection limits of either engine.
    fields = image.ds.schemas[tid]
    for start in range(0, len(fields), 64):
        names = [c["name"] for c in fields[start:start + 64]]
        projection = ", ".join(f"COUNT({_identifier(name)})" for name in names)
        counts = [0] * len(names)
        for _, _, row in image.records[tid]:
            for i, name in enumerate(names):
                counts[i] += row[name] is not None
        yield projection, tuple(counts)


def _source_stamp(path):
    _require(not any(Path(str(path) + suffix).exists()
                     for suffix in ("-wal", "-shm", "-journal")), "source_not_standalone")
    ident = _file_id(path)
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return ident, digest.hexdigest()


def _check_source(source, image):
    from snapshot_checks import REPORT, check_native_report, tables

    path = Path(source)
    _require(not path.is_symlink() and not str(path).startswith(("//", "\\\\")),
             "invalid_source_path")
    path = path.resolve(strict=True)
    _require(not str(path).startswith(("//", "\\\\")), "invalid_source_path")
    stamp = _source_stamp(path)
    user = {tid: name for tid, name in image.ds.names.items() if name not in image.systems}
    expected = {name: [c["name"] for c in image.ds.schemas[tid]] for tid, name in user.items()}
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro&immutable=1", uri=True)) as db:
        db.execute("PRAGMA trusted_schema=OFF")
        db.execute("PRAGMA query_only=ON")
        _require(db.execute("PRAGMA integrity_check").fetchall() == [("ok",)],
                 "source_integrity_failed")
        _require(tables(db) == expected, "source_schema_mismatch")
        if db.execute("SELECT 1 FROM sqlite_master WHERE name=?", (REPORT,)).fetchone():
            _require(not check_native_report(db, expected, exact=True), "source_incomplete")
        for tid, name in user.items():
            table = _identifier(name)
            for projection, counts in _column_counts(image, tid):
                sql = f"SELECT COUNT(*), {projection} FROM {table}"
                _require(db.execute(sql).fetchall() == [(len(image.records[tid]), *counts)],
                         "source_count_mismatch")
    _require(_source_stamp(path) == stamp, "source_changed")
    return path, stamp


def _validate(db, path, image):
    stats = image.report
    identity = _identity(db, path, stats)
    tables = _inventory(db, image)
    db.run("VALIDATE DATABASE")
    checked, counted, columns = 0, 0, 0
    for tid, table in tables.items():
        # Plain VALIDATE TABLE is the full SQL Anywhere 11 form.
        db.run(f"VALIDATE TABLE {table}")
        if image.ds.names[tid] not in image.systems:
            count = len(image.records[tid])
            _require(db.run(f"SELECT COUNT(*) FROM {table}", 1, 1) == [(str(count),)],
                     "row_count_mismatch")
            for projection, counts in _column_counts(image, tid):
                sql = f"SELECT {projection} FROM {table}"
                _require(db.run(sql, len(counts), 1) == [tuple(map(str, counts))],
                         "column_count_mismatch")
                columns += len(counts)
            checked += 1
            counted += count
    indexes = 0
    for (tid, _), item in image.tables["ISYSIDX"].items():
        category = item["index_category"]
        _require(category in (1, 2, 3), "unsupported_index")
        if category == 1:
            target = "PRIMARY KEY"
        else:
            target = ("FOREIGN KEY " if category == 2 else "INDEX ") + _identifier(item["index_name"])
        db.run(f"VALIDATE {target} ON {tables[tid]}")
        indexes += 1
    _require((checked, counted, indexes) == (stats["tables"], stats["rows"], stats["indexes"]),
             "incomplete_coverage")
    _require(_identity(db, path, stats) == identity, "engine_changed")
    return {"engine_version": identity[0], "page_checksums_enabled": identity[1] == "On",
            "free_pages": stats["free_pages"], "column_counts_checked": columns,
            "tables_validated": len(tables), "data_tables": checked,
            "rows_counted": counted, "indexes_validated": indexes}


def _inspect(raw, weights):
    from verify_company_indexes import validated_image, _unique_object
    collations = None
    if weights is not None:
        collations = json.loads(Path(weights).read_text("utf-8"), object_pairs_hook=_unique_object)
        _require(isinstance(collations, dict), "invalid_collations")
    return validated_image(raw, collations=collations)


def _file_id(path):
    st = path.stat()
    _require(path.is_file() and not path.is_symlink() and st.st_nlink == 1,
             "expected_single_regular_file")
    return st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns


def validate(candidate, dsn, sha256, *, collations=None, source=None):
    """Only the digest and aggregate evidence leave the local comparison."""
    stage = "invalid_input"
    try:
        _require(isinstance(dsn, str) and re.fullmatch(r"[a-zA-Z0-9_][a-zA-Z0-9_.-]{0,31}", dsn),
                 "invalid_dsn_alias")
        _require(isinstance(sha256, str) and re.fullmatch(r"[0-9a-f]{64}", sha256),
                 "invalid_candidate_digest")
        path = Path(candidate)
        _require(path.suffix.lower() == ".qbw" and not str(path).startswith(("//", "\\\\"))
                 and not path.is_symlink(), "invalid_candidate_path")
        path = path.resolve(strict=True)
        _require(not str(path).startswith(("//", "\\\\")), "remote_path")
        ident = _file_id(path)
        raw = path.read_bytes()
        _require(hashlib.sha256(raw).hexdigest() == sha256, "candidate_digest_mismatch")
        stage = "independent_verification_failed"
        image = _inspect(raw, collations)
        r = image.report
        _require(r["indexes_verified"] is True and r["tables"] > 0 and r["data_indexes"] > 0
                 and r["pages"] * 4096 == len(raw) and r["columns"] >= len(image.ds.names)
                 and r["index_columns"] >= r["indexes"] >= r["data_indexes"]
                 and r["tables"] + r["system_tables"] == len(image.ds.names)
                 and r["columns"] == len(image.tables["ISYSTABCOL"])
                 and r["index_columns"] == len(image.tables["ISYSIDXCOL"])
                 and r["foreign_keys"] == len(image.tables.get("ISYSFKEY", {}))
                 and r["indexes"] == len(image.tables["ISYSIDX"])
                 and image.tables["ISYSIDX"].keys() == image.tables["ISYSPHYSIDX"].keys(),
                 "insufficient_inventory")
        if source is not None:
            stage = "source_verification_failed"
            source_path, stamp = _check_source(source, image)
        stage = "engine_check_failed"
        with _connect(dsn) as db:
            summary = _validate(db, path, image)
        stage = "candidate_changed"
        _require(_file_id(path) == ident and hashlib.sha256(path.read_bytes()).hexdigest() == sha256,
                 stage)
        if source is not None:
            stage = "source_changed"
            _require(_source_stamp(source_path) == stamp, stage)
        return dict(summary, sha256=sha256, sa11_validation_passed=True, quickbooks_verified=False,
                    source_schema_counts_checked=source is not None, source_values_verified=False)
    except ValidationError:
        raise
    except Exception:
        raise ValidationError(stage) from None


def main(argv=None):
    class Parser(argparse.ArgumentParser):
        def error(self, message):
            raise ValidationError("invalid_arguments")

    parser = Parser(description=__doc__, allow_abbrev=False)
    parser.add_argument("candidate", type=Path)
    parser.add_argument("--dsn", required=True)
    parser.add_argument("--sha256", required=True)
    parser.add_argument("--collations", type=Path)
    parser.add_argument("--source", type=Path, help="closed synthetic SQLite source snapshot")
    try:
        args = parser.parse_args(argv)
        result = validate(args.candidate, args.dsn, args.sha256, collations=args.collations,
                          source=args.source)
    except ValidationError as exc:
        print(json.dumps(dict(sa11_validation_passed=False, quickbooks_verified=False,
                              error=str(exc))), file=sys.stderr)
        return 1
    print(json.dumps(result, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
