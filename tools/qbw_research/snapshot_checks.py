"""Shared SQLite snapshot and completeness checks, independent of the codecs."""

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
            "SELECT name FROM sqlite_master WHERE type='table' AND name NOT IN (?,?,?) ORDER BY rowid",
            DIAGNOSTIC_TABLES,
        )
    }


def metrics(db, table):
    if table not in DIAGNOSTIC_TABLES[1:]:
        raise VerificationError("unknown diagnostics")
    values = {}
    for key, value in db.execute(f"SELECT metric,count FROM {quote(table)}"):
        if (
            not isinstance(key, str)
            or not key
            or key in values
            or type(value) is not int
            or value
            < (-1 if key == "map_base_delta" and table == "_allocation_report" else 0)
        ):
            raise VerificationError("duplicate or invalid diagnostic metric")
        values[key] = value
    return values


def forwarding(db):
    report = metrics(db, "_forwarding_report")
    required = {
        "stubs",
        "resolved",
        "unresolved",
        "duplicate_roots",
        "chunk_target_conflicts",
    }
    # Ordinary intermediate stubs can share a chain with its first stub.
    if (
        not required <= report.keys()
        or report["resolved"] > report["stubs"]
        or bool(report["stubs"]) != bool(report["resolved"])
        or any(v for k, v in report.items() if k not in ("stubs", "resolved"))
    ):
        raise VerificationError("incomplete or contradictory forwarding evidence")
    return report


def check_native_report(db, names):
    fields = {r[1] for r in db.execute(f"PRAGMA table_info({quote(REPORT)})")}
    required = {"table_name", "exported", "failed", "catalog_rows", "long_incomplete"}
    if not required <= fields:
        raise VerificationError(
            "native decoder completeness report missing or unsupported"
        )
    if db.execute(
        "SELECT 1 FROM sqlite_master WHERE name='_forwarding_report' AND type='table'"
    ).fetchone():
        forwarding(db)
    if "table_id" in fields:
        ids = set()
        for (tid,) in db.execute("SELECT table_id FROM _export_report"):
            if type(tid) is not int or tid < 0 or tid in ids:
                raise VerificationError("ambiguous table identity")
            ids.add(tid)
    seen = set()
    unknown_catalog_counts = 0
    for name, count, failed, catalog, partial in db.execute(
        f"SELECT table_name,exported,failed,catalog_rows,long_incomplete FROM {quote(REPORT)}"
    ):
        if (
            not isinstance(name, str)
            or not name
            or name in seen
            or any(type(v) is not int or v < 0 for v in (count, failed, partial))
            or failed
            or partial
            or (catalog is not None and type(catalog) is not int)
        ):
            raise VerificationError(
                "native decoder reports failed or ambiguous records"
            )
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
