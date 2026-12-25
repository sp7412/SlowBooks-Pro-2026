"""Read-only verification of the generated research profile.

Only the physical image and explicit text weights are inputs. No SQLite,
generator settings, saved source rows, or planning objects are used. This
tests internal consistency. It cannot establish provenance, original data
fidelity or acceptance by SQL Anywhere or QuickBooks Desktop.

CLI: python verify_company_indexes.py candidate.qbw [--collations weights.json]
Weights map table name -> index name -> zero-based key position -> character
to integer weight, e.g. {"items":{"by_code":{"0":{"A":17,"B":18}}}}.
"""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import timedelta
import json
import math
from pathlib import Path
import struct
import sys

import native_company_catalog as catalog
import native_company_pages as physical
from native_bitmap import decode_bitmap
from native_dataset import Dataset, resolve_dataset
import native_engine_metadata as metadata
import native_index_writer as ix
import native_row_writer as rows

PAGE = physical.PAGE
BASE = {"ISYSTAB", "ISYSTABCOL", "ISYSIDX", "ISYSPHYSIDX", "ISYSIDXCOL",
        "ISYSOBJECT", "ISYSDBSPACE", "ISYSDBFILE"}


class VerificationError(ValueError):
    pass


def check(ok, reason):
    if not ok:
        raise VerificationError(reason)


def parse_collations(spec):
    result = {}
    if spec is None:
        return result
    check(isinstance(spec, dict), "expected a table-to-index collation map")
    for table, names in spec.items():
        check(isinstance(names, dict) and names, "missing index collation")
        for name, positions in names.items():
            check(isinstance(positions, dict) and positions, "missing column collation")
            weights = {}
            for pos, mapping in positions.items():
                check(type(pos) in (int, str) and str(pos).isascii() and str(pos).isdigit()
                      and str(int(pos)) == str(pos) and int(pos) not in weights,
                      "invalid or duplicate key position")
                weights[int(pos)] = mapping
            result[table, name] = weights
    return result


def _schemas(ds):
    import schema11 as s
    check(set(ds.schemas) == set(ds.names) and
          len({name.casefold() for name in ds.names.values()}) == len(ds.names),
          "incomplete schema or duplicate table name")
    systems = {name for name in ds.names.values() if name.upper().startswith("ISYS")}
    check(systems in (BASE, BASE | {"ISYSFKEY"}) and systems <= set(catalog.SYSTEM),
          "unexpected system catalog inventory")
    check(ds.names.get(ds.table_owner) == "ISYSTAB" and
          ds.names.get(ds.column_owner) == "ISYSTABCOL", "wrong bootstrap ownership")
    for tid, name in ds.names.items():
        fields = ds.schemas[tid]
        check(fields and len({c["name"].casefold() for c in fields}) == len(fields),
              "empty schema or duplicate column")
        if name in systems:
            expected = catalog.SYSTEM[name]
            check(len(fields) == len(expected) and all(
                all(c[k] == v for k, v in e.items()) for c, e in zip(fields, expected)),
                "invalid system catalog schema")
        for cid, c in enumerate(fields, 1):
            d = c["domain"]
            check(c["table_id"] == tid and c["column_id"] == cid and d in s.DOMAINS
                  and 0 < c["width"] < 2**31 and c["width"] == s.FIXED.get(d, c["width"])
                  and 0 <= c["scale"] <= min(c["width"], 32767)
                  and (d in s.NUMERIC or not c["scale"]), "invalid column descriptor")
    return systems


def _records(ds, systems):
    import schema11 as s
    records, ordinary, extension = defaultdict(list), defaultdict(set), defaultdict(set)
    used = set()
    for pn, page in ds.pages.items():
        tid = page.owner
        check(tid in ds.names and page.kind in (1, 20) and page.slot_count,
              "invalid live row owner, kind or slot count")
        values = list(page.rows())
        check(len(values) == page.slot_count and all(ok for _, _, ok in values),
              "untrusted or deleted slot")
        typ = 1 if ds.names[tid] in systems and page.kind == 1 else 5
        check(rows.encode_row_page(pn, tid, [raw for _, raw, _ in values],
                                   kind=page.kind, physical_type=typ) == page.raw,
              "noncanonical row directory or trailer")
        if page.kind == 20:
            check(len(values) == 1 and values[0][1][2] in (0, 4), "invalid long-value chunk")
            extension[tid].add(pn)
            continue
        ordinary[tid].add(pn)
        for slot, raw, _ in values:
            item = s._walk(raw, ds.schemas[tid], max_drop=0)
            check(raw[2] == 0 and item is not None, "unreadable typed record")
            for c in ds.schemas[tid]:
                col, domain = c["name"], c["domain"]
                v = item[col]
                if isinstance(v, s.LongRef):
                    check(v.usize is None and not v.unknown and not v.slot and not v.prefix
                          and 0 < v.total <= c["width"], "invalid long descriptor")
                    for chunk, index in s.chunk_slots(ds.pages, v):
                        p = ds.pages[chunk]
                        check(not index and chunk not in used and p.owner == tid and p.kind == 20,
                              "wrong owner or duplicate long-value chunk")
                        used.add(chunk)
                    body = s.chunk_bytes(ds.pages, v)
                    check(body is not None and len(body) == v.total, "incomplete long value")
                    v = body if domain in s.BINARY else s.decode_text(body)
                elif domain in s.BINARY and isinstance(v, str):
                    v = rows.text_bytes(v)
                if v is not None:
                    check((domain not in s.TEXT or len(v) <= c["width"])
                          and (domain != 24 or v in (0, 1))
                          and (domain not in (4, 5) or math.isfinite(v)), "invalid typed value")
                item[col] = v
            records[tid].append((pn, slot, item))
    check(used == set().union(*extension.values()), "orphan long-value pages")
    return records, ordinary, extension


def _catalogs(ds, systems, records, ordinary, extension, when):
    """Walk every declared system key without using the writer's record builder."""
    tables = {}
    for tid, name in ds.names.items():
        if name not in systems:
            continue
        inventory = tables[name] = {}
        for _, _, row in records[tid]:
            key = tuple(row[k] for k in catalog.PRIMARY[name])
            check(key not in inventory, "duplicate catalog record")
            inventory[key] = row
    objects = dict(tables["ISYSOBJECT"])

    def claim(record, kind):
        obj = objects.pop((record["object_id"],), None)
        check(obj and obj["object_id"] > 0 and obj["object_type"] == kind and obj["status"] == 1
              and obj["creation_time"] == when, "missing, shared or invalid object reference")

    space, file = tables["ISYSDBSPACE"], tables["ISYSDBFILE"]
    check(set(space) == set(file) == {(0,)} and space[0,]["dbspace_name"] == "system"
          and space[0,]["store_type"] == 0 and file[0,]["dbspace_id"] == 0
          and file[0,]["dbfile_name"] == "system" and file[0,]["file_name"] is None
          and file[0,]["lob_map"] is None, "invalid file or dbspace inventory")
    claim(space[0,], 18)
    tab = tables["ISYSTAB"]
    cols = tables["ISYSTABCOL"]
    check(set(tab) == {(tid,) for tid in ds.names} and
          len(cols) == sum(map(len, ds.schemas.values())), "orphan table or column")
    for tid, name in ds.names.items():
        t = tab[tid,]
        check(t["table_name"] == name and t["count"] == len(records[tid]) and t["dbspace_id"] == 0
              and t["last_modified_at"] == when and t["encrypted"] == "N"
              and t["object_id"] == tid and t["table_type"] == t["server_type"] == 1
              and t["commit_action"] == t["creator"] == 0 and t["replicate"] == "N"
              and t["share_type"] == 5 and t["pct_free"] is None and t["last_modified_tsn"] is None
              and t["clustered_index_id"] is None, "inconsistent table metadata")
        claim(t, 1)
        for prefix, count, found in (("tab", "table", ordinary[tid]), ("ext", "ext", extension[tid])):
            check(t[count+"_page_count"] == len(found) and
                  _bitmap(t[prefix+"_page_list"], ds.allocation.page_count) == found,
                  "incorrect table page map")
        for c in ds.schemas[tid]:
            rec = cols.get((tid, c["column_id"]))
            check(rec and (rec["column_name"], rec["domain_id"], rec["width"], rec["scale"],
                           rec["nulls"], rec["object_id"]) ==
                  (c["name"], c["domain"], c["width"], c["scale"],
                   "Y" if c["nullable"] else "N", c["object_id"]), "column metadata mismatch")
            check(rec["column_type"] == "R" and
                  rec["compressed"] == rec["collect_stats"] == rec["max_identity"] == 0 and
                  all(rec[k] is None for k in ("default", "user_type", "inline_max", "inline_long",
                                               "lob_index")), "unsupported column attributes")
            claim(rec, 4)
    for rec in tables["ISYSIDX"].values():
        claim(rec, 5)
    check(not objects, "orphan object record")
    return tables


def _bitmap(raw, count):
    check(isinstance(raw, bytes), "missing allocation bitmap")
    bm = decode_bitmap(raw, max_bits=count)
    check(bm.capacity == count and 0 not in bm.pages, "incorrect bitmap capacity or reserved page")
    return bm.pages


def _inventory(data, c7, decoded, ds, ordinary, trees):
    allocation = ds.allocation
    n = allocation.page_count
    check(allocation.free_pages <= decoded.keys(), "invalid free page")
    for pn in allocation.free_pages:
        check(decoded[pn].raw == rows.encode_row_page(pn, ds.table_owner, []),
              "free page contains unexpected data")
    regional = rows.regional_maps(n, allocation.free_pages, {p: r.kind for p, r in ds.pages.items()},
                                  stride=allocation.stride, offset=allocation.offset,
                                  first=min(allocation.map_pages), base_delta=allocation.base_delta,
                                  lsb_first=allocation.lsb_first)
    check(set(regional) == allocation.map_pages and all(
        physical.read_map(data, c7, pn) == page for pn, page in regional.items()),
        "invalid regional map")
    special, found = {}, defaultdict(dict)
    for pn in range(1, n):
        if pn in regional or pn in decoded:
            continue
        if data[pn*PAGE+0xff2] & 0xbf in (1, 3):
            logical = physical.read_index(data, c7, pn)
            key = struct.unpack_from("<II", logical, 24)
            found[key][pn] = logical
        else:
            special[pn] = physical.read_map(data, c7, pn)
    roots = [t["root"] for t in trees.values()]
    metadata.validate_metadata(data[:PAGE], special, page_count=n, catalog_pages=ordinary[ds.table_owner],
                               index_pages=roots, free_pages=allocation.free_pages,
                               reserved_pages=regional)
    check(set(found) == set(trees), "unclaimed or absent physical index")
    return found


def _definitions(ds, systems, tables, weights):
    logical = tables["ISYSIDX"]
    parts = defaultdict(list)
    for (tid, iid, cid), part in tables["ISYSIDXCOL"].items():
        check((tid, cid) in tables["ISYSTABCOL"] and part["order"] in ("A", "D"),
              "invalid index column reference or direction")
        parts[tid, iid].append(part)
    check(set(parts) == set(logical) == set(tables["ISYSPHYSIDX"]),
          "logical, physical and key-column inventories differ")
    names, primary, definitions = set(), set(), {}
    for key, item in logical.items():
        tid, iid = key
        name = item["index_name"]
        table = ds.names[tid]
        category = item["index_category"]
        check(0 < iid == item["phys_index_id"] and item["dbspace_id"] == 0
              and item["not_enforced"] == "N" and name and (tid, name.casefold()) not in names
              and (category, item["unique"]) in ((1, 1), (2, 4), (3, 1), (3, 2), (3, 4)),
              "invalid logical index metadata")
        names.add((tid, name.casefold()))
        ordered = sorted(parts[key], key=lambda p: p["sequence"])
        check(all(i == p["sequence"] and (p["primary_column_id"] is not None) == (category == 2)
                  for i, p in enumerate(ordered)), "invalid index column sequence or parent")
        fields = [ds.schemas[tid][p["column_id"]-1] for p in ordered]
        if category == 1:
            check(tid not in primary and not any(c["nullable"] for c in fields),
                  "duplicate primary key or nullable primary column")
            primary.add(tid)
        if table in systems:
            check(category == 1 and tuple(c["name"] for c in fields) == catalog.PRIMARY[table]
                  and all(p["order"] == "A" for p in ordered), "incorrect system primary key")
        definitions[key] = fields, ordered, weights.pop((table, name), {})
    for key, fk in tables.get("ISYSFKEY", {}).items():
        parent = fk["primary_table_id"], fk["primary_index_id"]
        check(key in definitions and parent in definitions, "missing foreign index")
        if not definitions[key][2]:
            fields, order, _ = definitions[key]
            definitions[key] = fields, order, definitions[parent][2]
    check(not weights, "unused text collation specification")
    check(systems <= {ds.names[t] for t in primary}, "missing system primary index")
    return definitions


def _values(records, fields):
    names = tuple(c["name"] for c in fields)
    for pn, slot, row in records:
        yield pn, slot, tuple(row[name] for name in names)


def _foreign_keys(tables, definitions, records):
    links = tables.get("ISYSFKEY", {})
    logical = tables["ISYSIDX"]
    check(set(links) == {k for k, v in logical.items() if v["index_category"] == 2},
          "foreign index inventory mismatch")
    checked, targets = 0, set()
    for key, link in links.items():
        target = link["primary_table_id"], link["primary_index_id"]
        targets.add(target)
        check(target in logical and link["match_type"] == 1 and link["nulls"] == "Y"
              and link["check_on_commit"] == "N" and
              (logical[target]["index_category"], logical[target]["unique"]) in ((1, 1), (3, 2)),
              "invalid foreign key policy or parent")
        left, parts, weights = definitions[key]
        right, linked, other = definitions[target]
        check(len(left) == len(right) and weights == other, "foreign key arity or collation mismatch")
        for a, b, p, q in zip(left, right, parts, linked, strict=True):
            check(not b["nullable"] and p["order"] == q["order"] == "A"
                  and p["primary_column_id"] == b["column_id"] and
                  all(a[k] == b[k] for k in ("domain", "width", "scale")),
                  "invalid foreign key linkage")

        def normalized(values):
            return tuple(bytes(weights[i][ch] for ch in v) if i in weights else v
                         for i, v in enumerate(values))

        keys = {normalized(v) for _, _, v in _values(records[target[0]], right)}
        for _, _, values in _values(records[key[0]], left):
            if None not in values:
                check(normalized(values) in keys, "unresolved foreign key value")
                checked += 1
    check(all(item["unique"] != 2 or key in targets for key, item in logical.items()),
          "unreferenced parent constraint")
    return checked


@dataclass(repr=False)
class ValidatedImage:
    """Private in-memory records for local rebuilds. Only report is for publication."""
    report: dict
    ds: Dataset
    systems: set
    tables: dict
    definitions: dict
    records: dict
    data: bytes
    c7: dict


def validated_image(raw, *, collations=None):
    """Return local typed data only after completing all structural checks."""
    weights = parse_collations(collations)
    data, c7, decoded = physical.decode(raw)
    ds = resolve_dataset(data, decoded)
    systems = _schemas(ds)
    records, ordinary, extension = _records(ds, systems)
    n = ds.allocation.page_count
    header = metadata.inspect_header(data[:PAGE], page_count=n)
    when = metadata.EPOCH + timedelta(minutes=header["created_minutes"])
    tables = _catalogs(ds, systems, records, ordinary, extension, when)
    trees = tables["ISYSPHYSIDX"]
    found = _inventory(data, c7, decoded, ds, ordinary, trees)
    definitions = _definitions(ds, systems, tables, weights)
    totals = Counter()
    for key, tree in trees.items():
        tid, iid = key
        pages = found[key]
        check(_bitmap(tree["allocation_bitmap"], n) == pages.keys() and
              not _bitmap(tree["long_value_bitmap"], n) and tree["root"] in pages,
              "incorrect physical index allocation")
        check(not any(tree[k] for k in ("max_key_distance", "seq_transitions",
                                        "rand_transitions", "rand_distance")),
              "unexpected index history")
        fields, parts, mapping = definitions[key]
        dirs = tuple(p["order"] == "D" for p in parts)
        stats = ix.validate_index(pages, tid, iid, tree["root"], tree["depth"],
                                  [c["domain"] for c in fields], _values(records[tid], fields),
                                  unique=tables["ISYSIDX"][key]["unique"] != 4, collations=mapping,
                                  **({"descending": dirs} if any(dirs) else {}))
        check(all(stats[k] == tree[k] for k in ("key_value_count", "leaf_page_count"))
              and stats["row_count"] == len(records[tid]), "index counts disagree with catalog")
        totals.update(stats)
        totals["max_depth"] = max(totals["max_depth"], stats["depth"])
        totals["descending_indexes"] += any(dirs)
    matched = _foreign_keys(tables, definitions, records)
    user = [tid for tid, name in ds.names.items() if name not in systems]
    report = dict(indexes_verified=True, engine_verified=False, source_equivalence_verified=False,
                pages=n, tables=len(user), system_tables=len(systems), rows=sum(len(records[t]) for t in user),
                columns=len(tables["ISYSTABCOL"]), indexes=len(trees), data_indexes=len(trees)-len(systems),
                index_columns=len(tables["ISYSIDXCOL"]), index_pages=totals["index_pages"],
                index_entries=totals["row_count"], key_value_count=totals["key_value_count"],
                leaf_pages=totals["leaf_page_count"], max_depth=totals["max_depth"],
                descending_indexes=totals["descending_indexes"], foreign_keys=len(tables.get("ISYSFKEY", {})),
                foreign_values_checked=matched, free_pages=len(ds.allocation.free_pages),
                long_pages=sum(map(len, extension.values())))
    return ValidatedImage(report, ds, systems, tables, definitions, records, data, c7)


def verify_image(raw, *, collations=None):
    """Validate fresh-image indexes against their own typed physical records."""
    return validated_image(raw, collations=collations).report


def verify_company(path, *, collations=None):
    return verify_image(Path(path).read_bytes(), collations=collations)


def _unique_object(pairs):
    obj = dict(pairs)
    check(len(obj) == len(pairs), "duplicate JSON field")
    return obj


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("candidate", type=Path)
    parser.add_argument("--collations", type=Path)
    args = parser.parse_args(argv)
    try:
        weights = None
        if args.collations:
            weights = json.loads(args.collations.read_text(encoding="utf-8"), object_pairs_hook=_unique_object)
            check(isinstance(weights, dict), "invalid collation file")
        report = verify_company(args.candidate, collations=weights)
    except (OSError, ValueError, LookupError, TypeError, ArithmeticError, struct.error, RecursionError) as exc:
        # A read failure must not echo file names, column names or financial records.
        reason = str(exc) if isinstance(exc, VerificationError) else type(exc).__name__
        print(json.dumps(dict(indexes_verified=False, engine_verified=False, error=reason)), file=sys.stderr)
        return 1
    print(json.dumps(report, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
