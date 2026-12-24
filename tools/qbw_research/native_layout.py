"""Fresh research-only logical row/catalog/index allocation.

The directory is an explicit Python manifest, NOT a discovered native page-0,
free-space bitmap, or SQL Anywhere root format. Never writes a native QBW.
"""
from dataclasses import dataclass
from collections import defaultdict
from qbsynth.qbw import container as c, rows as r
from index_research import build_tree, validate_tree, make_key, Tree


class LayoutError(ValueError):
    pass


@dataclass(frozen=True)
class IndexRoot:
    owner: int
    index: int
    columns: tuple[str, ...]
    root: int
    pages: tuple[int, ...]


@dataclass
class Layout:
    pages: dict[int, bytes]
    allocation: dict[int, tuple[str, int, int]]
    catalogs: dict[int, tuple[int, ...]]
    tables: dict[int, tuple[int, ...]]
    indexes: tuple[IndexRoot, ...]
    internal: frozenset[int]


def _keys(cols, rows, spec):
    names = [col.name for col in cols]
    if not spec or len(set(spec)) != len(spec) or any(k not in names for k in spec):
        raise LayoutError("invalid index columns")
    positions = [names.index(k) for k in spec]
    return [make_key([values[i] for i in positions], [cols[i].domain for i in positions], pn, slot)
            for pn, slot, values in rows]


def build_layout(tables, specs, *, capacity=4032):
    """Allocate all new logical pages, including both catalogs and index roots."""
    if set(specs) - set(tables) or not tables:
        raise LayoutError("missing table or unknown indexed table")
    layout = Layout({}, {}, {}, {}, (), frozenset())
    roots, internal = [], set()
    def insert(pn, raw, allocation):
        if pn in layout.pages or pn != len(layout.pages) + 1:
            raise LayoutError("nonsequential or duplicate allocation")
        layout.pages[pn] = raw
        layout.allocation[pn] = allocation
    def row_pages(owner, records, kind):
        ids = []
        for batch in c.iter_row_pages(records):
            pn = len(layout.pages) + 1
            insert(pn, c.build_logical(pn, owner, batch), (kind, owner, 0))
            ids.append(pn)
        return tuple(ids)

    ids = {name: i for i, name in enumerate(sorted(tables), c.FIRST_TABLE_ID)}
    if len({n.lower() for n in ids}) != len(ids) or any(not c.NAME_RE.fullmatch(n) for n in ids):
        raise LayoutError("invalid or duplicate table name")
    for name, (cols, records) in tables.items():
        if not cols or len({col.name.lower() for col in cols}) != len(cols):
            raise LayoutError("missing or duplicate column")
    layout.catalogs[1] = row_pages(1, (c.isystab_row(tid, name) for name, tid in ids.items()), "catalog")
    layout.catalogs[2] = row_pages(2, (c.isystabcol_row(tid, cid, col, (tid << 16) | cid)
                                        for name, tid in ids.items()
                                        for cid, col in enumerate(tables[name][0], 1)), "catalog")
    for name, tid in ids.items():
        cols, records = tables[name]
        layout.tables[tid] = row_pages(tid, (r.encode_row(cols, values) for values in records), "row")
        # Derive row references from the allocated bytes, never guessed addresses.
        decoded = [(pn, slot, r.decode_row(cols, row)) for pn in layout.tables[tid]
                   for slot, row in enumerate(c.parse_logical(layout.pages[pn], pn)[1])]
        for index, spec in enumerate(specs.get(name, ()), 1):
            spec = tuple(spec)
            tree = build_tree(_keys(cols, decoded, spec), tid, index, len(layout.pages) + 1,
                              capacity=capacity)
            for pn, (is_internal, raw) in sorted(tree.pages.items()):
                insert(pn, raw, ("index", tid, index))
                if is_internal:
                    internal.add(pn)
            roots.append(IndexRoot(tid, index, spec, tree.root, tuple(sorted(tree.pages))))
    layout.indexes = tuple(roots)
    layout.internal = frozenset(internal)
    return layout


def validate_layout(layout, expected, specs):
    """Reparse bytes and verify exact row, catalog, index and allocation coverage."""
    if set(layout.pages) != set(range(1, len(layout.pages)+1)) or set(layout.pages) != set(layout.allocation):
        raise LayoutError("page inventory mismatch")
    seen = set()
    def claim(pn, kind, owner, index=0):
        if pn in seen or layout.allocation.get(pn) != (kind, owner, index):
            raise LayoutError("unallocated, multiply owned or wrong-owner page")
        if len(layout.pages[pn]) != 4096:
            raise LayoutError("invalid page length")
        seen.add(pn)
        return layout.pages[pn]
    def read_rows(ids, kind, owner):
        for pn in ids:
            actual, rows = c.parse_logical(claim(pn, kind, owner), pn)
            if actual != owner:
                raise LayoutError("row owner mismatch")
            yield from ((pn, slot, row) for slot, row in enumerate(rows))
    if set(layout.catalogs) != {1, 2}:
        raise LayoutError("missing/extra catalog")
    names, cols = {}, defaultdict(dict)
    for _, _, row in read_rows(layout.catalogs[1], "catalog", 1):
        tid, name = c.parse_isystab(row)
        if tid < c.FIRST_TABLE_ID or tid in names or name.lower() in {n.lower() for n in names.values()}:
            raise LayoutError("duplicate catalog entry")
        names[tid] = name
    for _, _, row in read_rows(layout.catalogs[2], "catalog", 2):
        tid, cid, col = c.parse_isystabcol(row)
        if tid not in names or cid in cols[tid]:
            raise LayoutError("orphan or duplicate catalog column")
        cols[tid][cid] = col
    if set(names.values()) != set(expected) or set(names) != set(layout.tables) or set(specs) - set(expected):
        raise LayoutError("catalog/table coverage mismatch")
    decoded = {}
    count = 0
    for tid, name in names.items():
        fields, records = expected[name]
        if sorted(cols[tid]) != list(range(1, len(fields)+1)) or [cols[tid][i] for i in sorted(cols[tid])] != list(fields):
            raise LayoutError("catalog schema mismatch")
        decoded[tid] = [(pn, slot, r.decode_row(fields, row))
                        for pn, slot, row in read_rows(layout.tables[tid], "row", tid)]
        if [tuple(v) for _, _, v in decoded[tid]] != [tuple(v) for v in records]:
            raise LayoutError("row round-trip mismatch")
        count += len(records)
    wanted = {(tid,i):tuple(spec) for tid,name in names.items()
              for i,spec in enumerate(specs.get(name, ()),1)}
    actual, index_pages, keys = {}, set(), 0
    for root in layout.indexes:
        key = (root.owner, root.index)
        if key in actual or wanted.get(key) != root.columns:
            raise LayoutError("unknown, duplicate or changed index root")
        actual[key] = root.columns
        tree = Tree(root.owner, root.index, root.root,
                    {pn:(pn in layout.internal, claim(pn,"index",*key)) for pn in root.pages})
        index_pages.update(root.pages)
        fields = expected[names[root.owner]][0]
        result = validate_tree(tree, _keys(fields, decoded[root.owner], root.columns))
        keys += result["leaf_keys"]
    if actual != wanted or not layout.internal <= index_pages or seen != set(layout.pages):
        raise LayoutError("unreachable allocation or missing index")
    return {"tables":len(names), "rows":count, "pages":len(seen),
            "catalog_pages":sum(map(len,layout.catalogs.values())),
            "index_pages":len(index_pages), "index_keys":keys, "indexes":len(actual),
            "native_compatible":False}


def verify_fixture(path):
    from qbsynth.qbw.reader import read_qbw
    from qbsynth.qbw.layers import Params, decode_page
    from qbsynth.qbw.writer import _encode_with_check
    source = read_qbw(path)
    from verify_index_fixture import SPECS
    specs = {name:(columns,) for name, columns in SPECS.items() if name in source.tables}
    layout = build_layout(source.tables,specs)
    result = validate_layout(layout,source.tables,specs)
    for pn, raw in layout.pages.items():
        if decode_page(_encode_with_check(raw,pn,Params(source.key_seed)),pn,Params(source.key_seed)) != raw:
            raise LayoutError("physical round-trip mismatch")
    result["physical_roundtrip"] = True
    return result


if __name__ == "__main__":
    import argparse, json
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("fixture")
    print(json.dumps(verify_fixture(cli.parse_args().fixture),sort_keys=True))
