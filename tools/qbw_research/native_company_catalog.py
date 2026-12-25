"""Typed, self-describing SA11 catalog subset for fresh single-file images.

Field types and primary keys follow the SQL Anywhere 11.0.1 system views
(https://infocenter.sybase.com/help/topic/com.sybase.help.sqlanywhere.11.0.1/dbreference_en11/rf-system-views.html).
The on-disk order follows the bootstrap offsets in QBW_FORMAT.md and the
ISYSTAB, ISYSIDX, ISYSFKEY and ISYSPHYSIDX walks in native_system_catalog. Public
views are not a specification of the internal database format. This subset
has no principals, permissions, recovery log, or optimizer history.
"""
from native_bitmap import Bitmap, encode_bitmap
from native_row_writer import FIXED


def _column(name, domain, width=None, nullable=False):
    return dict(name=name, domain=domain, width=FIXED[domain] if width is None else width,
                scale=0, nullable=nullable)


def _bitmap(name):
    return _column(name, 31, 32767, True)


# One null-map byte in each bootstrap record. After the 3-byte row header
# the first ten ISYSTAB fields occupy 50 bytes. The ISYSTABCOL prefix before
# column_name occupies 34 bytes (including the length byte of nulls).
SYSTEM = {
    "ISYSTAB": [
        _column("table_id", 21), _column("dbspace_id", 1), _column("count", 23),
        _column("creator", 21), _column("table_page_count", 2), _column("ext_page_count", 2),
        _column("commit_action", 2), _column("share_type", 2), _column("object_id", 23),
        _column("last_modified_at", 13, 8), _column("table_name", 7, 128),
        _column("table_type", 19), _column("replicate", 7, 1), _column("server_type", 19),
        _bitmap("tab_page_list"), _bitmap("ext_page_list"),
        _column("pct_free", 21, nullable=True), _column("clustered_index_id", 21, nullable=True),
        _column("encrypted", 7, 1), _column("last_modified_tsn", 23, nullable=True),
    ],
    "ISYSTABCOL": [
        _column("table_id", 21), _column("column_id", 21), _column("domain_id", 1),
        _column("nulls", 7, 1), _column("width", 21), _column("scale", 1),
        _column("object_id", 23), _column("max_identity", 20), _column("column_name", 7, 128),
        _column("default", 9, 32767, True), _column("user_type", 1, nullable=True),
        _column("column_type", 7, 1), _column("compressed", 19), _column("collect_stats", 19),
        _column("inline_max", 1, nullable=True), _column("inline_long", 1, nullable=True),
        _column("lob_index", 19, nullable=True),
    ],
    "ISYSIDX": [
        _column("table_id", 21), _column("index_id", 21), _column("object_id", 23),
        _column("phys_index_id", 21, nullable=True), _column("dbspace_id", 1),
        _column("index_category", 19), _column("unique", 19), _column("index_name", 7, 128),
        _column("not_enforced", 7, 1),
    ],
    "ISYSPHYSIDX": [
        _column("table_id", 21), _column("phys_index_id", 21), _column("root", 2),
        _column("key_value_count", 21), _column("leaf_page_count", 21), _column("depth", 22),
        _column("max_key_distance", 21), _column("seq_transitions", 21),
        _column("rand_transitions", 21), _column("rand_distance", 21),
        _bitmap("allocation_bitmap"), _bitmap("long_value_bitmap"),
    ],
    "ISYSIDXCOL": [
        _column("table_id", 21), _column("index_id", 21), _column("sequence", 1),
        _column("column_id", 21), _column("order", 7, 1, True),
        _column("primary_column_id", 21, nullable=True),
    ],
    "ISYSFKEY": [
        _column("foreign_table_id", 21), _column("foreign_index_id", 21),
        _column("primary_table_id", 21), _column("primary_index_id", 21),
        _column("match_type", 19), _column("check_on_commit", 7, 1), _column("nulls", 7, 1),
    ],
    "ISYSDBSPACE": [
        _column("dbspace_id", 1), _column("object_id", 23),
        _column("dbspace_name", 7, 128), _column("store_type", 19),
    ],
    "ISYSOBJECT": [
        _column("object_id", 23), _column("status", 19), _column("object_type", 19),
        _column("creation_time", 13, 8),
    ],
    "ISYSDBFILE": [
        _column("dbfile_id", 1), _column("dbspace_id", 1), _column("dbfile_name", 7, 128),
        _column("file_name", 9, 32767, True), _bitmap("lob_map"),
    ],
}

PRIMARY = {
    "ISYSTAB": ("table_id",),
    "ISYSTABCOL": ("table_id", "column_id"),
    "ISYSIDX": ("table_id", "index_id"),
    "ISYSPHYSIDX": ("table_id", "phys_index_id"),
    "ISYSIDXCOL": ("table_id", "index_id", "column_id"),
    "ISYSFKEY": ("foreign_table_id", "foreign_index_id"),
    "ISYSDBSPACE": ("dbspace_id",),
    "ISYSOBJECT": ("object_id",),
    "ISYSDBFILE": ("dbfile_id",),
}


def _directions(spec):
    flags = getattr(spec, "descending", ())
    _require(isinstance(flags, (tuple, list)) and len(flags) in (0, len(spec.columns))
             and all(type(flag) is bool for flag in flags), "invalid index directions")
    return tuple("D" if flag else "A" for flag in flags) if flags else ("A",) * len(spec.columns)


def _parent_keys(schemas, specs):
    """Select the referenced non-null unique keys before emitting any index.

    SQL Anywhere 11 CREATE TABLE requires a primary key or UNIQUE constraint.
    Only an equivalent non-null source key can be represented that way.
    """
    indexes = {(s.table, s.index): s for s in specs}
    _require(len(indexes) == len(specs), "duplicate logical index")
    fields = {name: {c["name"]: c for c in cols} for name, cols in schemas.items()}
    targets = set()
    for child in specs:
        ref = getattr(child, "foreign", None)
        if ref is None:
            continue
        key = ref.table, ref.index
        parent = indexes.get(key)
        _require(parent is not None and (parent.primary or parent.unique)
                 and getattr(parent, "foreign", None) is None and not child.primary
                 and not child.unique, "invalid foreign key target or category")
        _require(child.columns and len(child.columns) == len(set(child.columns))
                 == len(ref.columns) == len(set(ref.columns))
                 and tuple(ref.columns) == tuple(parent.columns), "foreign key column mismatch")
        _require("D" not in _directions(child) + _directions(parent),
                 "descending foreign key or parent key")
        for source, target in zip(child.columns, ref.columns, strict=True):
            a = fields.get(child.table, {}).get(source)
            b = fields.get(parent.table, {}).get(target)
            _require(a and b and not b["nullable"] and
                     all(a[k] == b[k] for k in ("domain", "width", "scale")),
                     "incompatible foreign key columns")
        targets.add(key)
    return targets


def records(schemas, specs, counts, ordinary, extension, trees, page_count, created_at):
    """Build one allocation pass. Missing page sets and trees start empty.

    All catalogs describe themselves. Object IDs are assigned to
    tables first, then columns, indexes and the sole dbspace. Every pass
    derives these IDs from schema and index order, independently of layout.
    """
    result = {name: [] for name in SYSTEM}
    ids = {name: tid for tid, name in enumerate(schemas, 1)}
    column_ids = {}

    def object_id(kind):
        objects = result["ISYSOBJECT"]
        oid = len(objects) + 1
        objects.append(dict(object_id=oid, status=1, object_type=kind, creation_time=created_at))
        return oid

    def bitmap(pages=()):
        return encode_bitmap(Bitmap(page_count, frozenset(pages)))

    for name, tid in ids.items():
        main = ordinary.get(name, ())
        extra = extension.get(name, ())
        # No user catalog is constructed. Zero is an unassigned creator
        # placeholder. No transaction number or clustered index is inferred.
        result["ISYSTAB"].append(dict(
            table_id=tid, dbspace_id=0, count=0, creator=0,
            table_page_count=len(main), ext_page_count=len(extra),
            commit_action=0, share_type=5, object_id=object_id(1),
            last_modified_at=created_at, table_name=name, table_type=1,
            replicate="N", server_type=1, tab_page_list=bitmap(main),
            ext_page_list=bitmap(extra), pct_free=None, clustered_index_id=None,
            encrypted="N", last_modified_tsn=None,
        ))

    for name, columns in schemas.items():
        column_ids[name] = {}
        for cid, col in enumerate(columns, 1):
            column_ids[name][col["name"]] = cid
            result["ISYSTABCOL"].append(dict(
                table_id=ids[name], column_id=cid, domain_id=col["domain"],
                nulls="Y" if col["nullable"] else "N", width=col["width"], scale=col["scale"],
                object_id=object_id(4), max_identity=0, column_name=col["name"],
                default=None, user_type=None, column_type="R", compressed=0, collect_stats=0,
                inline_max=None, inline_long=None, lob_index=None,
            ))

    targets = _parent_keys(schemas, specs)
    for spec in specs:
        tid = ids[spec.table]
        ref = getattr(spec, "foreign", None)
        directions = _directions(spec)
        if ref is not None:
            # SYSFKEY.nulls is the key-level NOT NULL modifier, independent
            # of the individual column declarations. SQLite has no such
            # modifier. Immediate MATCH SIMPLE permits partially null keys.
            result["ISYSFKEY"].append(dict(
                foreign_table_id=tid, foreign_index_id=spec.index,
                primary_table_id=ids[ref.table], primary_index_id=ref.index,
                match_type=1, check_on_commit="N", nulls="Y",
            ))
        tree = trees.get((tid, spec.index))
        unique = 1 if spec.primary or spec.unique else 4
        if not spec.primary and (spec.table, spec.index) in targets:
            unique = 2  # Referenced UNIQUE constraint.
        result["ISYSIDX"].append(dict(
            table_id=tid, index_id=spec.index, object_id=object_id(5), phys_index_id=spec.index,
            dbspace_id=0, index_category=2 if ref is not None else (1 if spec.primary else 3),
            unique=unique,
            index_name=spec.name, not_enforced="N",
        ))
        for seq, column in enumerate(spec.columns):
            result["ISYSIDXCOL"].append(dict(
                table_id=tid, index_id=spec.index, sequence=seq,
                column_id=column_ids[spec.table][column], order=directions[seq],
                primary_column_id=column_ids[ref.table][ref.columns[seq]] if ref is not None else None,
            ))
        # No out-of-line keys or optimizer statistics in fresh trees.
        result["ISYSPHYSIDX"].append(dict(
            table_id=tid, phys_index_id=spec.index, root=tree.root if tree else 0,
            key_value_count=tree.key_value_count if tree else 0,
            leaf_page_count=tree.leaf_page_count if tree else 0,
            depth=tree.depth if tree else 0, max_key_distance=0,
            seq_transitions=0, rand_transitions=0, rand_distance=0,
            allocation_bitmap=bitmap(tree.pages if tree else ()), long_value_bitmap=bitmap(),
        ))

    # The system dbspace has id 0. Its internal store-type flag is
    # unverified and zero-initialized. Do not embed host file paths.
    result["ISYSDBSPACE"].append(dict(
        dbspace_id=0, object_id=object_id(18), dbspace_name="system", store_type=0,
    ))
    result["ISYSDBFILE"].append(dict(
        dbfile_id=0, dbspace_id=0, dbfile_name="system", file_name=None, lob_map=None,
    ))
    for row in result["ISYSTAB"]:
        name = row["table_name"]
        row["count"] = len(result[name]) if name in result else counts[name]
    return result


def _require(condition, message):
    if not condition:
        raise ValueError(message)


def _keyed(name, rows):
    """Index readback by its declared primary key, rejecting duplicate records."""
    result = {}
    fields = {c["name"] for c in SYSTEM[name]}
    for row in rows:
        _require(isinstance(row, dict) and set(row) == fields, f"unexpected {name} columns")
        key = tuple(row[c] for c in PRIMARY[name])
        _require(all(type(v) is int for v in key), f"invalid {name} primary key")
        _require(key not in result, f"duplicate {name} primary key")
        result[key] = row
    return result


def _read_bitmap(value, pages):
    from native_bitmap import decode_bitmap
    from native_row_writer import text_bytes
    # schema11._walk returns reversible CP1252 strings for inline binary
    # values. Out-of-row maps must be resolved against the reopened image.
    if isinstance(value, str):
        value = text_bytes(value)
    if isinstance(value, bytes):
        return decode_bitmap(value)
    if pages is not None:
        from native_system_catalog import read_bitmap
        return read_bitmap(pages, value)
    raise ValueError("unresolved catalog bitmap")


def _linked_parents(inventory):
    """Join the reopened rows without consulting the source index specs."""
    indexes = inventory["ISYSIDX"]
    links = inventory["ISYSFKEY"]
    fields = inventory["ISYSTABCOL"]
    _require(set(links) == {key for key, row in indexes.items() if row["index_category"] == 2},
             "foreign index and key inventory differ")
    if not links:
        return set()
    parts = {}
    for (tid, iid, cid), part in inventory["ISYSIDXCOL"].items():
        seq = part["sequence"]
        group = parts.setdefault((tid, iid), {})
        _require(type(seq) is int and seq not in group, "invalid index column sequence")
        group[seq] = part
    parents = set()
    for key, link in links.items():
        target = link["primary_table_id"], link["primary_index_id"]
        _require(all(type(v) is int for v in target), "invalid parent index reference")
        parent = indexes.get(target)
        _require(parent and (parent["index_category"], parent["unique"]) in ((1, 1), (3, 2))
                 and indexes[key]["unique"] == 4, "foreign key lacks eligible parent")
        left, right = parts.get(key, {}), parts.get(target, {})
        _require(left and set(left) == set(right) == set(range(len(left))),
                 "incomplete foreign key sequence")
        for seq, child in left.items():
            peer = right[seq]
            a = fields.get((key[0], child["column_id"]))
            b = fields.get((target[0], peer["column_id"]))
            _require(a and b and b["nulls"] == "N" and child["order"] == peer["order"] == "A"
                     and child["primary_column_id"] == peer["column_id"]
                     and all(a[k] == b[k] for k in ("domain_id", "width", "scale")),
                     "invalid foreign key column link")
        parents.add(target)
    return parents


def validate_records(decoded, schemas, specs, counts, ordinary, extension, trees,
                     page_count, created_at, *, pages=None):
    """Check independently decoded records against actual allocations and keys.

    No reserialization or reliance on physical row order. Consume each primary
    key once, require all references to resolve, and reject surplus records.
    Index pages themselves are checked separately by the tree validator.
    """
    _require(set(decoded) == set(SYSTEM), "missing or unexpected system catalog")
    _require(all(schemas.get(n) == cols for n, cols in SYSTEM.items()), "system schema mismatch")
    _require(set(counts) == set(schemas) - set(SYSTEM), "incomplete data counts")
    _require(set(ordinary) | set(extension) <= set(schemas), "unknown allocation owner")
    inventory = {n: _keyed(n, rows) for n, rows in decoded.items()}
    parents = _linked_parents(inventory)
    cardinality = {**counts, **{n: len(rows) for n, rows in inventory.items()}}
    ids = {n: tid for tid, n in enumerate(schemas, 1)}
    claimed = set()

    def consume(name, *key, **values):
        row = inventory[name].pop(key, None)
        _require(row is not None, f"missing or reused {name} key")
        for field, value in values.items():
            _require(type(row[field]) is type(value) and row[field] == value,
                     f"inconsistent {name}.{field}")
        return row

    def check_object(row, kind):
        oid = row["object_id"]
        _require(type(oid) is int and oid > 0, "invalid object reference")
        consume("ISYSOBJECT", oid, status=1, object_type=kind, creation_time=created_at)

    def check_map(value, expected):
        bm = _read_bitmap(value, pages)
        _require(bm.capacity == page_count and bm.pages == frozenset(expected),
                 "incorrect catalog bitmap capacity or membership")
        _require(0 not in bm.pages and claimed.isdisjoint(bm.pages), "conflicting page claims")
        claimed.update(bm.pages)

    dbspace = consume("ISYSDBSPACE", 0, dbspace_name="system", store_type=0)
    check_object(dbspace, 18)
    consume("ISYSDBFILE", 0, dbspace_id=0, dbfile_name="system", file_name=None, lob_map=None)
    columns = {}
    for name, tid in ids.items():
        main, extra = ordinary.get(name, ()), extension.get(name, ())
        table = consume("ISYSTAB", tid, table_name=name, dbspace_id=0, count=cardinality[name],
                        table_page_count=len(main), ext_page_count=len(extra), creator=0,
                        last_modified_at=created_at, last_modified_tsn=None, object_id=tid,
                        commit_action=0, share_type=5, table_type=1, replicate="N",
                        server_type=1, pct_free=None, clustered_index_id=None, encrypted="N")
        check_object(table, 1)
        check_map(table["tab_page_list"], main)
        check_map(table["ext_page_list"], extra)
        for cid, col in enumerate(schemas[name], 1):
            item = consume("ISYSTABCOL", tid, cid, column_name=col["name"],
                           domain_id=col["domain"], width=col["width"], scale=col["scale"],
                           nulls="Y" if col["nullable"] else "N", max_identity=0, default=None,
                           user_type=None, column_type="R", compressed=0, collect_stats=0,
                           inline_max=None, inline_long=None, lob_index=None)
            check_object(item, 4)
            columns[name, item["column_name"]] = cid

    _require(set(trees) == {(ids.get(s.table), s.index) for s in specs},
             "missing or unexpected physical index")
    for spec in specs:
        tid, iid = ids[spec.table], spec.index
        ref = getattr(spec, "foreign", None)
        category = 1 if spec.primary else 3
        unique = 1 if spec.primary or spec.unique else 4
        if ref is not None:
            _require(not spec.unique and not spec.primary and len(spec.columns) == len(ref.columns),
                     "invalid source foreign key")
            category = 2
            consume("ISYSFKEY", tid, iid, primary_table_id=ids.get(ref.table),
                    primary_index_id=ref.index, match_type=1, check_on_commit="N", nulls="Y")
        elif not spec.primary and (tid, iid) in parents:
            _require(spec.unique, "referenced index is not unique")
            unique = 2
        item = consume("ISYSIDX", tid, iid, index_name=spec.name, phys_index_id=iid,
                       index_category=category, dbspace_id=0, unique=unique, not_enforced="N")
        check_object(item, 5)
        directions = _directions(spec)
        for seq, name in enumerate(spec.columns):
            cid = columns.get((spec.table, name))
            target = columns.get((ref.table, ref.columns[seq])) if ref is not None else None
            consume("ISYSIDXCOL", tid, iid, cid, sequence=seq, order=directions[seq],
                    primary_column_id=target)
        tree = trees[tid, iid]
        _require((tree.owner, tree.index) == (tid, iid) and tree.root in tree.pages
                 and tree.row_count == cardinality[spec.table], "inconsistent physical tree")
        physical = consume("ISYSPHYSIDX", tid, iid, root=tree.root, depth=tree.depth,
                           key_value_count=tree.key_value_count, leaf_page_count=tree.leaf_page_count,
                           max_key_distance=0, seq_transitions=0, rand_transitions=0, rand_distance=0)
        check_map(physical["allocation_bitmap"], tree.pages)
        check_map(physical["long_value_bitmap"], ())
    _require(not any(inventory.values()), "orphan catalog record")
