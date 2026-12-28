"""Reconcile supported public SA17 catalog APIs on the pinned synthetic scenario.

The fixture fingerprint checks names and counts, never controls decoding.
No output contains source labels, identifiers or amounts. See SA17_CATALOG.md.
"""

import argparse
from collections import Counter
from hashlib import sha256
from importlib.metadata import version
import json
from pathlib import Path
import tempfile
import warnings

from qbw_research import snapshot
from sa17_preview import PreviewError, require

# SHA-256 of the sorted public generator manifest, before writing ISYSTAB.
# The lab procedure in SA17_CATALOG.md regenerates it without a QBW reader.
EXPECTED = "f8fb48ca7d5065c9ff9b825554d5af6ac010d54c5168039394fc6ec552af4c0f"


def manifest(rows):
    result = {}
    names = set()
    for ident, name, columns, count in rows:
        require(
            type(ident) is int
            and ident > 0
            and ident not in result
            and isinstance(name, str)
            and name
            and not any(c.isspace() for c in name)
            and name.casefold() not in names
            and type(columns) is int
            and columns > 0
            and type(count) is int
            and count >= 0,
            "invalid_manifest",
        )
        names.add(name.casefold())
        result[ident] = (name, columns, count)
    require(result, "empty_manifest")
    return result


def fingerprint(tables):
    content = "".join(
        f"{key} {name} {columns} {count}\n"
        for key, (name, columns, count) in sorted(tables.items())
    )
    return sha256(content.encode("utf-8")).hexdigest()


def physical(db):
    checked = db.verify()
    require(
        checked.is_sound
        and not checked.problems
        and not checked.catalog_problems
        and not checked.unreadable_rows
        and not checked.unreadable_pages
        and not checked.differing_tables
        and not checked.damaged_pages,
        "incomplete_read",
    )
    declared = {}
    for row in db.table("ISYSTAB").rows():
        item = row.to_dict()
        key = item["table_id"]
        require(key not in declared, "duplicate_table")
        declared[key] = (item["table_name"], item["count"])
    descriptors = {}
    for row in db.table("ISYSTABCOL").rows():
        item = row.to_dict()
        key = item["table_id"], item["column_id"]
        require(key not in descriptors and key[0] in declared, "invalid_column")
        descriptors[key] = (
            item["column_name"],
            item["domain_id"],
            item["width"],
            item["scale"],
            item["nulls"],
        )
    counts = []
    for table in db.tables():
        require(
            declared.pop(table.id, None) == (table.name, table.row_count),
            "table_disagreement",
        )
        fields = table.columns
        for col in fields:
            expected = (
                col.name,
                col.domain,
                col.width,
                col.scale,
                "Y" if col.nullable else "N",
            )
            require(
                descriptors.pop((table.id, col.id), None) == expected,
                "column_disagreement",
            )
        count = 0
        for row in table.rows():
            require(row.column_count() == len(fields), "field_count")
            count += 1
        require(count == table.row_count, "row_count")
        counts.append((table.id, table.name, len(fields), count))
    require(
        not descriptors
        and not declared
        and len(counts) == checked.tables
        and sum(row[3] for row in counts) == checked.rows,
        "catalog_coverage",
    )
    return manifest(counts)


def compare(tables, primary, secondary):
    """Produce a discrepancy inventory. Never merge ambiguous secondary claims."""
    names = {v[0] for v in tables.values()}
    require(
        len(primary) == len(names) and set(primary) == names, "primary_disagreement"
    )
    missing = tables.copy()
    conflicts = 0
    for key, name, width in secondary:
        require(key in missing and missing[key][0] == name, "secondary_identity")
        _, columns, _ = missing.pop(key)
        conflicts += int(columns != width)
    omitted = Counter("populated" if n else "empty" for _, _, n in missing.values())
    return dict(
        tables=len(tables),
        columns=sum(v[1] for v in tables.values()),
        rows=sum(v[2] for v in tables.values()),
        shared_names_and_ids=len(tables) - len(missing),
        secondary_column_count_disagreements=conflicts,
        omitted_empty=omitted["empty"],
        omitted_populated=omitted["populated"],
        rows_in_omitted_tables=sum(v[2] for v in missing.values()),
        complete_agreement_proven=False,
        engine_verified=False,
    )


def run(source):
    require(
        version("sa17") == version("qbw") == "202611.24.0"
        and version("openqbw") == "0.2.0",
        "reader_version",
    )
    import sa17
    import qbw
    import openqbw

    with tempfile.TemporaryDirectory(prefix="catalog-check-") as tmp:
        path = Path(tmp, "fixture.qbw")
        digest, _ = snapshot(source, path)
        with sa17.Database.open(str(path)) as db:
            tables = physical(db)
        require(fingerprint(tables) == EXPECTED, "unexpected_generator_manifest")
        with qbw.Company.open(str(path)) as company:
            primary = company.table_names()
        with warnings.catch_warnings(record=True) as alerts:
            warnings.simplefilter("always")
            other = openqbw.open(str(path))
            secondary = [(t.table_id, t.name, t.col_count) for t in other.tables()]
        result = compare(tables, primary, secondary)
        require(sha256(path.read_bytes()).hexdigest() == digest, "changed_fixture")
        return dict(
            result, generator_manifest_match=True, secondary_warnings=len(alerts)
        )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("one_currency_qbw", type=Path)
    args = parser.parse_args()
    try:
        result = run(args.one_currency_qbw)
    except PreviewError as error:
        parser.exit(1, f"Catalog check refused ({error}).\n")
    except Exception:
        parser.exit(1, "Catalog check failed. See SA17_CATALOG.md for prerequisites.\n")
    print(json.dumps(result, sort_keys=True))
