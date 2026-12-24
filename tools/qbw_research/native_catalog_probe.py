"""Read-only native SA11 catalog coverage and index-root evidence.

Requires the separately supplied, patched qbw_tools/decoder on PYTHONPATH.
Accepts fill-decoded bytes, not an original encrypted/encoded company file.
No individual table names, record values, pointers, or keys are printed.
"""
from collections import Counter, defaultdict


def index_headers(data):
    """Extract only corroborated type-1, marker-5 sector-zero headers."""
    import rowpage11 as rp
    headers = {}
    for pn in range(1,len(data)//4096):
        page = data[pn*4096:(pn+1)*4096]
        if page[0xff2] & 0xbf != 1:
            continue
        r0 = rp.find_r0(page[:512],pn)
        if r0 is None:
            continue
        rot = rp.sector_rotation(r0,0,0 if pn&1 else 1)
        sec=page[:512]
        head=sec[rot:]+sec[:rot]
        if int.from_bytes(head[:4],"little") != pn or head[16]!=5:
            continue
        owner=int.from_bytes(head[24:28],"little")
        index=int.from_bytes(head[28:32],"little")
        if owner:
            headers[pn]=(owner,index)
    return headers


def root_evidence(pages, headers, page_count):
    """Corroborate owner-4 field layout against independent header bytes.

    Treat other slots as unclassified (possible long chunks, stale rows,
    missing calibration, etc.); never infer a root from a pointer alone.
    Offsets are after the optional extra row byte, and are observational.
    """
    counts=Counter()
    roots=defaultdict(set)
    for page in pages:
        if page.owner!=4:
            continue
        for _,raw,trusted in page.rows():
            if not trusted:
                counts["untrusted"]+=1
                continue
            if len(raw)<3:
                counts["short"]+=1
                continue
            if len(raw)==9 and raw[2]&4:
                counts["forwarding_stub"]+=1
                continue
            row=raw[:3]+raw[4:] if raw[2]&0x40 else raw
            if len(row)<16:
                counts["short"]+=1
                continue
            owner=int.from_bytes(row[4:8],"little")
            index=int.from_bytes(row[8:12],"little")
            root=int.from_bytes(row[12:16],"little")
            pair=(owner,index)
            if root==0:
                counts["zero"]+=1
            elif owner and headers.get(root)==pair and root<page_count:
                counts["confirmed"]+=1
                roots[pair].add(root)
            elif root>=page_count:
                counts["out_of_range"]+=1
            elif root in headers:
                counts["header_mismatch"]+=1
            else:
                counts["other_or_unreadable_page"]+=1
    return {"candidate_slots":dict(sorted(counts.items())),
            "distinct_owner_index_pairs":len(roots),
            "conflicting_pairs":sum(len(v)>1 for v in roots.values()),
            "distinct_confirmed_pages":len({pn for roots_for_pair in roots.values()
                                            for pn in roots_for_pair}),
            "native_catalog_complete":False}


def coverage(pages,names,schemas):
    """Count pages/owners omitted by the current normal export.

    Trusted slots in excluded pages are *not* necessarily data records.
    Catalog-only pages supply metadata rather than normal exported tables.
    """
    groups=defaultdict(list)
    for p in pages:
        if p.owner in (1,2):
            key="catalog_only"
        elif p.owner<3:
            key="reserved_or_unknown"
        elif p.owner not in names or not schemas.get(p.owner):
            key="missing_schema_or_name"
        else:
            key="export_eligible"
        groups[key].append(p)
    out={}
    for key,pp in sorted(groups.items()):
        entry={"pages":len(pp),"owners":len({p.owner for p in pp})}
        if key!="export_eligible":
            entry["trusted_slots"]=sum(trusted for p in pp for _,_,trusted in p.rows())
        out[key]=entry
    return out


def run(data,c7):
    import rowpage11 as rp
    import page11
    import schema11
    rp.learn_flip(data)
    rp.learn_d_hints(data,c7)
    pages=list(page11.iter_pages(data,c7=c7))
    names=schema11.load_names(data,c7,pages=pages)
    schemas=schema11.load_schema(data,c7,pages=pages)
    headers=index_headers(data)
    return {"type1_index_headers":len(headers),
            "coverage":coverage(pages,names,schemas),
            "root_evidence":root_evidence(pages,headers,len(data)//4096)}


if __name__=="__main__":
    import argparse,json
    import rowpage11
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument("fill_decoded_file")
    ap.add_argument("calibration_json")
    args=ap.parse_args()
    with open(args.fill_decoded_file,"rb") as f:
        print(json.dumps(run(f.read(),rowpage11.load_c7(args.calibration_json)),sort_keys=True))
