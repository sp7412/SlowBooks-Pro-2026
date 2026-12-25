"""Build and read back a fresh SA11 research candidate from a SQLite snapshot.

No source QBW, seed in the header, original page addresses, or copied catalog
images. This tool does not certify SQL Anywhere or QuickBooks acceptance.
"""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict, deque
from contextlib import closing, redirect_stdout
from dataclasses import asdict, dataclass, field
from datetime import datetime
from decimal import Decimal
import hashlib
import io
import json
import os
from pathlib import Path
import re
import sqlite3
import tempfile

from time import perf_counter
import logical_verify
import native_company_catalog as catalog
import native_company_pages as physical
import native_engine_metadata as metadata
import native_index_writer as ix
import native_row_writer as rw
from native_dataset import resolve_dataset
from native_system_catalog import run_audit
from verify_company_indexes import parse_collations, _unique_object
from snapshot_checks import tables, quote, check_native_report, REPORT

STRIDE = 4064
PAGE = 4096


class CompanyError(ValueError):
    pass


def require(condition, why):
    if not condition:
        raise CompanyError(why)


@dataclass(frozen=True)
class Reference:
    table: str
    index: int
    columns: tuple[str, ...]


@dataclass(frozen=True)
class IndexSpec:
    table: str
    columns: tuple[str, ...]
    name: str
    index: int
    primary: bool = False
    unique: bool = False
    collations: dict = field(default_factory=dict)
    descending: tuple[bool, ...] = ()
    foreign: Reference | None = None


def _definition_names(names, requested):
    # SQLite identifiers accepted by the writer are ASCII. Retain source case.
    original = {name.lower():name for name in names}
    require(all(isinstance(n,str) and n.lower() in original for n in requested),
            "unknown foreign key table or column")
    return tuple(original[n.lower()] for n in requested)


def _link_foreign_keys(db, source, schemas, parent_keys, add, names):
    """Bind only unambiguous primary or declared UNIQUE parent constraints.

    PRAGMA foreign_key_list omits deferred enforcement and reports NONE for
    explicit MATCH clauses. Refuse unsupported semantics before publication.
    """
    foreign_count = 0
    for child in source:
        groups = defaultdict(list)
        for row in db.execute(f"PRAGMA foreign_key_list({quote(child)})"):
            groups[row[0]].append(row)
        if not groups:
            continue
        ddl, = db.execute("SELECT sql FROM sqlite_master WHERE type='table' AND name=?",
                          (child,)).fetchone()
        # SQLite does not implement distinct MATCH modes. A conservative
        # refusal also covers ambiguous declarations rather than dropping one.
        require(not re.search(r"\b(?:DEFERRABLE|DEFERRED|MATCH)\b",ddl,re.IGNORECASE),
                "unsupported deferred or explicit MATCH clause")
        for group_id, rows in sorted(groups.items()):
            rows.sort(key=lambda r:r[1])
            require([r[1] for r in rows] == list(range(len(rows))) and
                    all(r[2] == rows[0][2] and r[5:] == ("NO ACTION","NO ACTION","NONE")
                        for r in rows), "unsupported foreign key action or sequence")
            parent, = _definition_names(source, [rows[0][2]])
            local = _definition_names(source[child], [r[3] for r in rows])
            targets = [r[4] for r in rows]
            if all(n is None for n in targets):
                eligible = [s for s in parent_keys[parent] if s.primary]
            else:
                columns = _definition_names(source[parent],targets)
                eligible = [s for s in parent_keys[parent] if s.columns == columns]
            require(len(eligible)==1, "missing or ambiguous referenced primary or UNIQUE constraint")
            key, = eligible
            require(not any(key.descending) and len(local)==len(key.columns),
                    "unsupported referenced key order or arity")
            child_fields = {c["name"]:c for c in schemas[child]}
            parent_fields = {c["name"]:c for c in schemas[parent]}
            for src,dst in zip(local,key.columns,strict=True):
                a,b = child_fields[src], parent_fields[dst]
                require(not b["nullable"] and
                        all(a[k] == b[k] for k in ("domain","width","scale")),
                        "foreign key needs matching domains and a non-null parent key")
            name = f"FK_{group_id+1}"
            while name.casefold() in names[child]:
                name += "_"
            add(child, local, name, collations=key.collations,
                foreign=Reference(parent,key.index,key.columns))
            foreign_count += 1
    if foreign_count:
        try:
            violation = db.execute("PRAGMA foreign_key_check").fetchone()
        except sqlite3.DatabaseError as exc:
            raise CompanyError("SQLite rejected the foreign key definitions") from exc
        require(violation is None, "source contains an orphan foreign key")


def _definitions(db, custom, indexes, id_indexes, collations=None):
    declared = parse_collations(collations)
    source = tables(db)
    require(source, "snapshot contains no tables")
    if db.execute("SELECT 1 FROM sqlite_master WHERE name=?", (REPORT,)).fetchone():
        require(not check_native_report(db, source, exact=True), "source has unverified catalog counts")
    if custom is not None:
        require(set(custom) == set(source), "explicit schemas must cover exactly the data tables")
    schemas = dict(catalog.SYSTEM)
    specs = []
    names = defaultdict(set)
    eligible = defaultdict(list)

    def add(table, columns, name, primary=False, unique=False, collations=None,
            descending=(), foreign=None):
        require(table in schemas and isinstance(columns, (tuple, list)) and columns,
                "invalid index table or key")
        require(type(primary) is bool and type(unique) is bool, "invalid index flags")
        require(isinstance(name, str) and 0 < len(rw.text_bytes(name)) <= 128
                and name.casefold() not in names[table], "duplicate or invalid index name")
        require(len(set(columns)) == len(columns) and
                set(columns) <= {c["name"] for c in schemas[table]}, "unknown or repeated index column")
        require(isinstance(descending, (tuple,list)) and len(descending) in (0,len(columns)) and
                all(type(d) is bool for d in descending), "invalid key directions")
        names[table].add(name.casefold())
        direct = (parse_collations({table:{name:collations}})[table,name]
                  if collations else {})
        weights = declared.pop((table,name), direct)
        require(not direct or weights == direct, "conflicting text weights")
        spec = IndexSpec(table, tuple(columns), name, len(names[table]),
                         primary, unique or primary, weights, tuple(descending), foreign)
        specs.append(spec)
        return spec

    for table, key in catalog.PRIMARY.items():
        add(table, key, "PK_" + table, True)
    for table, cols in source.items():
        require(re.fullmatch(r"[A-Za-z_][A-Za-z_0-9]{0,127}", table) and
                not table.upper().startswith(("ISYS", "SQLITE_")), "reserved or invalid table name")
        require(0 < len(cols) < 4096 and all(re.fullmatch(r"[A-Za-z_][A-Za-z_0-9$#@]{0,127}", c)
                                              for c in cols), "invalid column list")
        info = list(db.execute(f"PRAGMA table_xinfo({quote(table)})"))
        require(len(info) == len(cols) and not any(r[6] for r in info),
                "hidden or generated columns require an explicit materialized snapshot")
        if custom is None:
            from qbsynth.qbw import schema
            fields = [asdict(schema.classify(n)) for n in cols]
        else:
            fields = [dict(c) for c in custom[table]]
        require([c["name"] for c in fields] == cols, "schema order differs from source")
        for c, r in zip(fields, info):
            require(set(c) == {"domain","width","scale","nullable","name"} and
                    type(c["domain"]) is int and c["domain"] in
                    set(rw.FIXED) | rw.TEXT | rw.BINARY | rw.NUMERIC | {4,5,6,13,14} and
                    type(c["nullable"]) is bool and type(c["width"]) is int and
                    0 < c["width"] < 2**31 and type(c["scale"]) is int and
                    0 <= c["scale"] <= min(c["width"],32767), "invalid column descriptor")
            fixed = {**rw.FIXED,4:4,5:8,6:4,13:8,14:8}
            require(c["width"] == fixed.get(c["domain"], c["width"]) and
                    (c["domain"] in rw.NUMERIC or not c["scale"]), "invalid width or scale")
            if r[3] or r[5]:
                c["nullable"] = False
        schemas[table] = fields
        pk = tuple(r[1] for r in sorted(info, key=lambda r: r[5]) if r[5])
        pk_directions = ()
        indexes_found = []
        for _, name, unique, origin, partial in db.execute(f"PRAGMA index_list({quote(table)})"):
            keys = [r for r in db.execute(f"PRAGMA index_xinfo({quote(name)})") if r[5]]
            require(not partial and keys and
                    all(r[1] >= 0 and r[4] == "BINARY" for r in keys),
                    "unsupported partial, expression or collated SQLite index")
            key_columns = tuple(r[2] for r in keys)
            directions = tuple(bool(r[3]) for r in keys)
            if origin == "pk":
                require(key_columns == pk, "primary key metadata disagrees")
                pk_directions = directions
            else:
                indexes_found.append((name,key_columns,directions,bool(unique),origin))
        if pk:
            eligible[table].append(add(table,pk,"PK_"+table,True,descending=pk_directions))
        for name,key_columns,directions,unique,origin in indexes_found:
            spec = add(table,key_columns,name,unique=unique,descending=directions)
            if origin == "u":
                eligible[table].append(spec)
    _link_foreign_keys(db, source, schemas, eligible, add, names)
    for spec in indexes:
        require(isinstance(spec,dict) and spec.get("table") in source and
                {"name","columns"} <= spec.keys() <=
                {"name","columns","table","unique","collations","descending"},
                "extra keys must be secondary indexes on data tables")
        add(**spec)
    if id_indexes:
        for table,cols in source.items():
            if not names[table]:
                first = next((n for n in cols if n.endswith("_id")), None)
                if first:
                    add(table, [first], "IX_" + first)
    require(not declared, "unused index collation specification")
    return schemas, specs


def _normalized(value, c):
    if value is None:
        return None
    if c["domain"] in rw.BINARY and isinstance(value, str):
        # The reader maps inline binary bytes reversibly through CP1252.
        return rw.text_bytes(value)
    if c["domain"] == 24:
        require(type(value) is int and value in (0, 1), "invalid bit value")
    if c["domain"] in rw.NUMERIC:
        require(type(value) in (str, int), "exact numeric string or integer required")
        n = Decimal(value)
        require(n.is_finite(), "non-finite decimal")
        if n:
            digits = n.as_tuple().digits
            trailing = len(digits) - len(''.join(map(str, digits)).rstrip('0'))
            require(n.adjusted() < c["width"] - c["scale"] and
                    n.as_tuple().exponent + trailing >= -c["scale"], "numeric precision or scale exceeded")
        return n
    if c["domain"] in (6,13,14):
        require(isinstance(value, str) and not re.search(r"[.,]\d{7}", value),
                "expected ISO temporal value with at most six fractional digits")
        return datetime.fromisoformat(value)
    return value


def _rows(db, table, cols):
    select = ", ".join(quote(c["name"]) for c in cols)
    for row in db.execute(f"SELECT {select} FROM {quote(table)}"):
        yield tuple(_normalized(v,c) for v,c in zip(row,cols,strict=True))


class _Allocator:
    def __init__(self, start=1, *, chunk_size=380):
        self.chunk_size = chunk_size
        self.index_seconds = 0.0
        self.next = start

    def take(self, count):
        ids = []
        while len(ids) < count:
            if self.next % STRIDE != 1:
                ids.append(self.next)
            self.next += 1
        return ids


class _Long:
    def __init__(self, owner, alloc):
        self.owner, self.alloc, self.pages = owner, alloc, {}

    def descriptor(self, payload):
        # Keep opaque chunk bodies away from the sparse correction bytes.
        # The last sector then retains independent evidence even if the
        # entire value is high-bit text or binary.
        chunk = self.alloc.chunk_size
        count = (len(payload) + chunk - 1) // chunk
        require(count <= 10000, "long chain exceeds reader traversal bound")
        pool = rw.LongPagePool(self.owner, self.alloc.take(count), chunk_payload=chunk)
        result = pool.descriptor(payload)
        self.pages.update(pool.pages)
        return result

    def mark(self):
        return self.alloc.next

    def rollback(self, mark):
        self.pages = {pn: p for pn,p in self.pages.items() if pn < mark}
        self.alloc.next = mark


def _keys(fields, spec, locations):
    cols = {c["name"]: c["domain"] for c in fields}
    return ([cols[n] for n in spec.columns],
            ((pn, slot, tuple(row[n] for n in spec.columns)) for pn,slot,row in locations))


def _groups(rows):
    """Stream rows into the available logical extent, including slot overhead."""
    group = []
    available = rw.ROW_END - rw.HEAD
    for row in rows:
        needed = len(row) + 2
        require(needed <= rw.ROW_END - rw.HEAD, "row exceeds page extent")
        if needed > available:
            yield group
            group = []
            available = rw.ROW_END - rw.HEAD
        group.append(row)
        available -= needed
    if group:
        yield group


def _table(tid, fields, records, specs, alloc, pages, trees, ordinary, extension,
           *, system=False):
    pool = _Long(tid, alloc)
    positions = []
    pending = deque()
    total = 0

    def encoded():
        for record in records:
            raw = rw.encode_row(record, fields, long_pool=pool,
                                spill_threshold=3000 if system else 240)
            pending.append(record)
            yield raw

    for group in _groups(encoded()):
        pn, = alloc.take(1)
        pages[pn] = rw.encode_row_page(pn, tid, group, physical_type=1 if system else 5)
        ordinary.add(pn)
        for slot in range(len(group)):
            record = pending.popleft()
            if specs:
                positions.append((pn, slot, record))
        total += len(group)
    extension.update(pool.pages)
    pages.update(pool.pages)
    for spec in specs:
        domains, entries = _keys(fields, spec, positions)
        started = perf_counter()
        tree = ix.build_index(tid, spec.index, domains, entries, alloc.take,
                              unique=spec.unique, collations=spec.collations, descending=spec.descending)
        alloc.index_seconds += perf_counter() - started
        trees[tid,spec.index] = tree
        pages.update(tree.pages)
    return total


def _plan(db, schemas, specs, created_at, *, free_pages=12, chunk_size=380, timings=None):
    require(type(free_pages) is int and 12 <= free_pages <= 65536,
            "free page reserve outside supported observation range")
    require(type(chunk_size) is int and 1 <= chunk_size <= rw.ROW_END - rw.HEAD - 9,
            "invalid chunk capacity")
    ids = {name: i for i,name in enumerate(schemas, 1)}
    keys = defaultdict(list)
    for spec in specs:
        keys[spec.table].append(spec)
    alloc = _Allocator(chunk_size=chunk_size)
    bootstrap, reference = alloc.take(2)
    pages, trees, counts = {}, {}, {}
    ordinary, extension = {}, {}
    for name, cols in schemas.items():
        if name in catalog.SYSTEM:
            continue
        labels = [c["name"] for c in cols]
        ordinary[name], extension[name] = set(), set()
        records = (dict(zip(labels, row, strict=True)) for row in _rows(db,name,cols))
        counts[name] = _table(ids[name], cols, records, keys[name], alloc, pages,
                              trees, ordinary[name], extension[name])

    index_seconds = alloc.index_seconds
    start = alloc.next
    # The catalog describes itself, including its own trees. Rebuild just
    # this suffix until re-deriving every catalog record yields identical
    # values from the actual page sets, root addresses and counters.
    rows = catalog.records(schemas, specs, counts, ordinary, extension, trees, start, created_at)
    for iteration in range(1, 17):
        alloc = _Allocator(start, chunk_size=chunk_size)
        suffix = {}
        for name, cols in catalog.SYSTEM.items():
            ordinary[name], extension[name] = set(), set()
            _table(ids[name], cols, rows[name], keys[name], alloc, suffix, trees,
                   ordinary[name], extension[name], system=True)
        index_seconds += alloc.index_seconds
        free = set(alloc.take(free_pages))
        n = alloc.next
        fresh = catalog.records(schemas, specs, counts, ordinary, extension, trees, n, created_at)
        if rows == fresh:
            pages.update(suffix)
            break
        rows = fresh
    else:
        raise CompanyError("catalog allocation did not stabilize")

    roots = {t.root for t in trees.values()}
    maps = {bootstrap: metadata.build_bootstrap_map(bootstrap,n,ordinary["ISYSTAB"]),
            reference: metadata.build_index_reference_map(reference,n,roots)}
    header = metadata.build_header(n, created_at=created_at)
    live = {pn:p[17] for pn,p in pages.items() if p[16] == 4}
    regional = rw.regional_maps(n, free, live, stride=STRIDE)
    metadata.validate_metadata(header, maps, page_count=n, catalog_pages=ordinary["ISYSTAB"],
                               index_pages=roots, free_pages=free, reserved_pages=regional)
    pages.update(maps)
    pages.update(regional)
    for pn in free:
        pages[pn] = rw.encode_row_page(pn, ids["ISYSTAB"], [])
    claims = [*ordinary.values(), *extension.values(), *(t.pages for t in trees.values()),
              free, maps, regional]
    require(sum(map(len, claims)) == n-1 and set(pages) == set(range(1,n)),
            "overlapping or missing physical pages")
    if timings is not None:
        timings["index_seconds"] = index_seconds
    return header, pages, trees, ordinary, extension, counts, free, iteration


def _audit(data, c7, decoded, schemas, specs, trees, ordinary, extension, free,
           planned, counts, created_at):
    import schema11
    for pn, expected in planned.items():
        if expected[16] == 4:
            require(pn in decoded and decoded[pn].raw == expected, f"row page {pn} differs")
        elif expected[16] != 5:
            require(physical.read_map(data,c7,pn) == expected, f"allocation page {pn} differs")
    ds = resolve_dataset(data, decoded)
    require(ds.allocation.free_pages == free and
            ds.names == dict(enumerate(schemas,1)), "free set or catalog inventory mismatch")
    for tid,name in ds.names.items():
        fields = ds.schemas[tid]
        require(len(fields) == len(schemas[name]) and
                all(all(col[k] == v for k,v in expected.items())
                    for col,expected in zip(fields,schemas[name])), "schema mismatch")
    # The optional last-plane heuristic is unnecessary for generated pages.
    # Instead verify every map byte against the planned allocation directly.
    report = run_audit(data,decoded,None,None)
    links = report["cross_checks"]
    allocation = report["allocation"]
    special = allocation["special_bitmaps"]
    require(set(report["system_catalogs"]) == set(catalog.SYSTEM) and
            all(not r.get("unclassified") and not r.get("untrusted")
                for r in report["system_catalogs"].values()), "unresolved system catalog")
    require(links["physical_root_header_matches"] == links["logical_to_physical_catalog_matches"]
            == report["index_maps"].get("roots_in_map") == report["index_maps"].get("exact_page_sets")
            == len(trees) == len(specs) and
            links["foreign_keys_with_both_index_links"] == sum(s.foreign is not None for s in specs) and
            links["index_column_to_logical_matches"] == sum(len(s.columns) for s in specs) and
            links["column_object_ids_in_object_catalog"] == sum(map(len, schemas.values())),
            "incomplete object, key or index relationships")
    require(report["table_maps"].get("exact_page_sets") == len(schemas) and
            allocation["physically_accounted_pages"] == len(data)//PAGE and
            not allocation["unclassified_headers"] and special["bootstrap_exact"] == 1 and
            special["marker21_index_references"] == len(trees), "unresolved allocation")
    catalog_counts = report["system_catalogs"]
    system_rows = {}
    specs_by_name = defaultdict(list)
    for s in specs:
        specs_by_name[s.table].append(s)
    for tid,name in ds.names.items():
        fields = ds.schemas[tid]
        locations = []
        for pn in sorted(ordinary[name]):
            page = ds.pages[pn]
            require(page.owner == tid and page.kind < 17, "row page owner mismatch")
            for slot, raw, trusted in page.rows():
                record = schema11._walk(raw, fields, max_drop=0) if trusted else None
                require(record is not None, "unreadable typed row")
                for col in fields:
                    field_name = col["name"]
                    value = record[field_name]
                    if isinstance(value, schema11.LongRef):
                        body, complete = schema11.resolve_long(ds.pages, value, col["domain"])
                        require(complete, "incomplete long value in reopened row")
                        record[field_name] = body
                locations.append((pn,slot,record))
        for pn in extension[name]:
            require(ds.pages[pn].owner == tid and ds.pages[pn].kind == 20, "invalid long chain owner")
        if name in catalog.SYSTEM:
            system_rows[name] = [rec for _,_,rec in locations]
            require(catalog_counts[name]["typed_records"] == len(locations),
                    "inconsistent system row count")
        for spec in specs_by_name[name]:
            tree = trees[tid,spec.index]
            domains, entries = _keys(fields,spec,locations)
            logical = {pn: physical.read_index(data,c7,pn) for pn in tree.pages}
            require(logical == tree.pages, "index page readback differs")
            result = ix.validate_index(logical,tid,spec.index,tree.root,tree.depth,domains,entries,
                                       unique=spec.unique,collations=spec.collations,descending=spec.descending)
            require(result["key_value_count"] == tree.key_value_count and
                    result["leaf_page_count"] == tree.leaf_page_count and
                    result["row_count"] == tree.row_count, "index counts differ")
    catalog.validate_records(system_rows,schemas,specs,counts,ordinary,extension,trees,
                             len(data)//PAGE,created_at,pages=ds.pages)
    return report


def _compare(db, path, data, c7, schemas, counts):
    import export11
    from qbsynth.fileio import open_sqlite_readonly
    with redirect_stdout(io.StringIO()):
        export11.export(data,c7,str(path),fixture=True)
    with closing(open_sqlite_readonly(path)) as out:
        require(out.execute("PRAGMA integrity_check").fetchone() == ("ok",)
                and tables(db) == tables(out), "reopened SQLite integrity or schema mismatch")
        require(not check_native_report(out,tables(out),exact=True), "incomplete catalog counts on readback")
        for name,count in counts.items():
            cols = schemas[name]
            expected = Counter(_rows(db,name,cols))
            require(sum(expected.values()) == count and expected == Counter(_rows(out,name,cols)),
                    "reopened record multiset differs")


def write_company(source, destination, *, seed=1, schemas=None, indexes=(),
                  id_indexes=False, created_at=None, collations=None, free_pages=12, chunk_size=380):
    """Publish only after independent decoding, allocation and value checks."""
    from qbsynth.fileio import check_qbw_path, open_sqlite_readonly
    dest = Path(destination)
    check_qbw_path(str(dest), False, inputs=(str(source),))
    created_at = created_at or datetime.now().replace(second=0,microsecond=0)
    with closing(open_sqlite_readonly(source)) as db, tempfile.TemporaryDirectory(
            dir=dest.parent, prefix=".company-") as directory:
        db.execute("BEGIN")
        require(db.execute("PRAGMA integrity_check").fetchone() == ("ok",), "source integrity failed")
        schemas, specs = _definitions(db,schemas,indexes,id_indexes,collations)
        staged, summary = stage_company(db, directory, schemas, specs, seed, created_at, free_pages=free_pages, chunk_size=chunk_size)
        os.link(staged,dest)
        return summary


def stage_company(db, directory, schemas, specs, seed, created_at, *, free_pages=12, chunk_size=380):
    """Assemble and verify inside a private directory. The caller publishes."""
    timings = {}
    started = perf_counter()
    plan = _plan(db,schemas,specs,created_at,free_pages=free_pages,chunk_size=chunk_size,timings=timings)
    timings["plan_seconds"] = perf_counter() - started
    header, pages, trees, ordinary, extension, counts, free, passes = plan
    checked = perf_counter()
    logical = logical_verify.verify(db,schemas,specs,created_at,plan)
    timings["logical_seconds"] = perf_counter() - checked
    encoded = perf_counter()
    staged = Path(directory)/"candidate.qbw"
    with staged.open("xb") as f:
        os.chmod(staged,0o600)
        f.write(physical.encode(header,pages,seed))
        f.flush()
        os.fsync(f.fileno())
    raw = staged.read_bytes()
    require(raw[:PAGE] == header and len(raw) == (1+len(pages))*PAGE, "header or length changed")
    timings["encoding_seconds"] = perf_counter() - encoded
    discovered = perf_counter()
    data,c7,decoded = physical.decode(raw)
    timings["discovery_seconds"] = perf_counter() - discovered
    verified = perf_counter()
    report = _audit(data,c7,decoded,schemas,specs,trees,ordinary,extension,free,
                    pages,counts,created_at)
    _compare(db,Path(directory)/"reopened.sqlite",data,c7,schemas,counts)
    timings["verification_seconds"] = perf_counter() - verified
    summary = dict(sha256=hashlib.sha256(raw).hexdigest(), pages=len(raw)//PAGE,
                   generated=True, engine_verified=False, catalog_passes=passes,
                   tables=len(counts), rows=sum(counts.values()),
                   cells=sum(n*len(schemas[k]) for k,n in counts.items()),
                   system_tables=len(catalog.SYSTEM), indexes=len(trees),
                   data_indexes=sum(s.table in counts for s in specs),
                   foreign_keys=sum(s.foreign is not None for s in specs),
                   descending_indexes=sum(any(s.descending) for s in specs),
                   index_pages=report["index_header_count"],
                   index_entries=sum(t.row_count for t in trees.values()),
                   max_depth=max(t.depth for t in trees.values()),
                   long_pages=sum(map(len,extension.values())), free_pages=len(free),
                   regional_maps=report["allocation"]["regional_maps"],
                   record_multiset_match=True, **logical, **timings)
    return staged, summary


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("source")
    cli.add_argument("destination")
    cli.add_argument("--seed", type=int, default=1)
    cli.add_argument("--created-at", type=datetime.fromisoformat)
    cli.add_argument("--id-indexes", action="store_true",
                     help="add a nonunique first *_id key to otherwise unindexed data tables")
    cli.add_argument("--definitions",type=Path,help="JSON object with optional schemas, indexes and collations")
    cli.add_argument("--free-pages", type=int, default=12)
    cli.add_argument("--chunk-size", type=int, default=380)
    args = cli.parse_args()
    config = (json.loads(args.definitions.read_text(encoding="utf-8"), object_pairs_hook=_unique_object)
              if args.definitions else {})
    require(isinstance(config,dict) and set(config) <= {"schemas","indexes","collations"}, "unknown definition")
    result = write_company(args.source,args.destination,seed=args.seed,created_at=args.created_at,
                           id_indexes=args.id_indexes,free_pages=args.free_pages,chunk_size=args.chunk_size,**config)
    print(json.dumps(result,sort_keys=True))


if __name__ == "__main__":
    main()
