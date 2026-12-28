"""Test new index structures on a clearly labeled qbsynth fixture, read-only."""
import argparse
from collections import defaultdict
import hashlib
import json
from qbsynth.qbw.container import read_page0, parse_logical, parse_isystab, parse_isystabcol
from qbsynth.qbw.layers import Params, decode_page, PAGE
from qbsynth.qbw.reader import read_qbw
from qbsynth.qbw.rows import decode_row
from qbsynth.qbw.writer import _encode_with_check
from index_research import build_tree, validate_tree, lookup, make_key

SPECS = {
    "abmc_account_user": ("account_id",),
    "abmc_invoice_lineitem": ("transaction_id", "target_id"),
    "abmc_transaction_link": ("transaction_id",),
    "abmc_bill_lineitem": ("transaction_id",),
}


def run(path):
    names, schema, keys, rows = {}, defaultdict(dict), defaultdict(list), defaultdict(list)
    sha = hashlib.sha256()
    with open(path, "rb") as f:
        info = read_page0(f.read(PAGE))
        p = Params(info["key_seed"])
        for pn in range(1, info["pages"]):
            raw = f.read(PAGE)
            sha.update(raw)
            owner, records = parse_logical(decode_page(raw, pn, p), pn)
            if owner == 1:
                for r in records:
                    tid, name = parse_isystab(r)
                    names[tid] = name
            elif owner == 2:
                for r in records:
                    tid, cid, c = parse_isystabcol(r)
                    schema[tid][cid] = c
            elif names.get(owner) in SPECS:
                cols = [c for _,c in sorted(schema[owner].items())]
                pos = [[c.name for c in cols].index(k) for k in SPECS[names[owner]]]
                domains = [cols[i].domain for i in pos]
                for slot, r in enumerate(records):
                    vals = decode_row(cols,r)
                    rows[owner].append(tuple(vals))
                    keys[owner].append(make_key([vals[i] for i in pos], domains, pn, slot))
        if f.read(1):
            raise ValueError("trailing bytes")
        if info.get("body_sha256") != sha.hexdigest():
            raise ValueError("fixture digest mismatch or unavailable")
    if not set(SPECS) <= set(names.values()):
        raise ValueError("required synthetic fixture tables missing")
    oracle = read_qbw(path)
    total, pages, maxdepth = 0, 0, 0
    next_page = info["pages"]
    for owner, name in names.items():
        if name not in SPECS:
            continue
        if rows[owner] != [tuple(r) for r in oracle.tables[name][1]]:
            raise ValueError("independent reader row mismatch")
        tree = build_tree(keys[owner], owner, 1, next_page)
        s = validate_tree(tree, keys[owner])
        # Physically encode the new logical index pages using synthetic parameters,
        # not a native page allocator. Exact recovery checked page-for-page.
        for pn, (_, logical) in tree.pages.items():
            encoded = _encode_with_check(logical, pn, p)
            if decode_page(encoded,pn,p) != logical:
                raise ValueError("physical page mismatch")
        for k in keys[owner][::max(1,len(keys[owner])//100)]:
            if not lookup(tree,k):
                raise ValueError("lookup failed")
        total += s["leaf_keys"]
        pages += s["index_pages"]
        maxdepth = max(maxdepth,s["depth"])
        next_page += s["index_pages"]
    return {"indexes": len(SPECS), "row_keys": total, "index_pages": pages,
            "max_depth": maxdepth, "physical_roundtrip": True, "native_compatible": False}


if __name__ == "__main__":
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument("fixture")
    print(json.dumps(run(ap.parse_args().fixture),sort_keys=True))
