"""Typed, self-describing SA11 catalog subset for fresh single-file images.

Field types and primary keys follow the SQL Anywhere 11.0.1 system views
(https://infocenter.sybase.com/help/topic/com.sybase.help.sqlanywhere.11.0.1/dbreference_en11/rf-system-views.html).
The on-disk order follows the bootstrap offsets in QBW_FORMAT.md and the
ISYSTAB, ISYSIDX and ISYSPHYSIDX walks in native_system_catalog. Public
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
    "ISYSOBJECT": [
        _column("object_id", 23), _column("status", 19), _column("object_type", 19),
        _column("creation_time", 13, 8),
    ],
    "ISYSDBSPACE": [
        _column("dbspace_id", 1), _column("object_id", 23),
        _column("dbspace_name", 7, 128), _column("store_type", 19),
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
    "ISYSOBJECT": ("object_id",),
    "ISYSDBSPACE": ("dbspace_id",),
    "ISYSDBFILE": ("dbfile_id",),
}


def records(schemas, specs, counts, ordinary, extension, trees, page_count, created_at):
    """Build one allocation pass. Missing page sets and trees start empty.

    All eight catalogs describe themselves. Object IDs are assigned to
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

    for spec in specs:
        tid = ids[spec.table]
        tree = trees.get((tid, spec.index))
        result["ISYSIDX"].append(dict(
            table_id=tid, index_id=spec.index, object_id=object_id(5), phys_index_id=spec.index,
            dbspace_id=0, index_category=1 if spec.primary else 3,
            unique=1 if spec.primary or spec.unique else 4,
            index_name=spec.name, not_enforced="N",
        ))
        for seq, column in enumerate(spec.columns):
            result["ISYSIDXCOL"].append(dict(
                table_id=tid, index_id=spec.index, sequence=seq,
                column_id=column_ids[spec.table][column], order="A", primary_column_id=None,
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
        item = consume("ISYSIDX", tid, iid, index_name=spec.name, phys_index_id=iid,
                       index_category=1 if spec.primary else 3, dbspace_id=0,
                       unique=1 if spec.primary or spec.unique else 4, not_enforced="N")
        check_object(item, 5)
        for seq, name in enumerate(spec.columns):
            cid = columns.get((spec.table, name))
            consume("ISYSIDXCOL", tid, iid, cid, sequence=seq, order="A", primary_column_id=None)
        tree = trees[tid, iid]
        _require((tree.owner, tree.index) == (tid, iid) and tree.root in tree.pages
                 and tree.row_count == cardinality[spec.table], "inconsistent physical tree")
        physical = consume("ISYSPHYSIDX", tid, iid, root=tree.root, depth=tree.depth,
                           key_value_count=tree.key_value_count, leaf_page_count=tree.leaf_page_count,
                           max_key_distance=0, seq_transitions=0, rand_transitions=0, rand_distance=0)
        check_map(physical["allocation_bitmap"], tree.pages)
        check_map(physical["long_value_bitmap"], ())
    _require(not any(inventory.values()), "orphan catalog record")
