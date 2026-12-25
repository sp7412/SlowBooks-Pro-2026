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


def check_native_report(db, names, *, exact=False):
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
        elif exact or count != 0:
            raise VerificationError("native decoder reports missing table")
    if not names.keys() <= seen:
        raise VerificationError("native decoder report does not cover all tables")
    return unknown_catalog_counts


# Only publish documented numeric counters, never source-supplied labels.
ALLOCATION_KEYS = frozenset("""
verified_layout free_pages discovered_catalog_owners typed_catalog_counts
complete_catalog_map_pairs category_checks layout_candidates map_stride
map_offset map_base_delta map_lsb_first synthetic_fixture native_candidate
provenance_unknown compatibility_verified
""".split())


def fixture_metrics(db):
    report = metrics(db, "_allocation_report")
    if report.keys() - ALLOCATION_KEYS or report.get("compatibility_verified", 0):
        raise VerificationError("unexpected allocation evidence")
    if any(
        report.get(k, 0) not in (0, 1)
        for k in (
            "native_candidate",
            "synthetic_fixture",
            "provenance_unknown",
            "map_lsb_first",
        )
    ):
        raise VerificationError("invalid allocation flags")
    if report.get("native_candidate") and report.get("synthetic_fixture"):
        raise VerificationError("contradictory source classifications")
    return report


class RecordDifference(VerificationError):
    def __init__(self, missing, additional, affected):
        super().__init__("decoded record multiset mismatch")
        self.summary = dict(
            record_multiset_match=False,
            native_compatible=False,
            missing_records=missing,
            additional_records=additional,
            differing_tables=affected,
        )


def compare_multisets(source, decoded, names, normalize):
    """Count substitutions as one removal and one addition without guessing identities."""
    from collections import Counter

    missing = additional = affected = total = cells = 0
    for name, fields in names.items():
        convert = normalize(fields)
        query = f"SELECT * FROM {quote(name)}"
        delta = Counter(map(convert, source.execute(query)))
        count = delta.total()
        total += count
        cells += count * len(fields)
        delta.subtract(map(convert, decoded.execute(query)))
        lost = sum(n for n in delta.values() if n > 0)
        added = -sum(n for n in delta.values() if n < 0)
        missing += lost
        additional += added
        affected += int(bool(lost or added))
        del delta
    if affected:
        raise RecordDifference(missing, additional, affected)
    return dict(
        records=total,
        cells=cells,
        record_multiset_match=True,
        missing_records=0,
        additional_records=0,
        differing_tables=0,
    )
