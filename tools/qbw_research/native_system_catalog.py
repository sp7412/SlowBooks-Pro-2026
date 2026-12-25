"""Read-only SA11 system-catalog and stored allocation map audit.

Uses schemas from the matching file's documented SYS* views (not hardcoded
company values); does not export catalog contents or credentials. The
observed bootstrap owner IDs and field layouts must be corroborated against
metadata/headers. The independently decoded dbspace-wide free-page map excludes stale headers.
"""
from collections import Counter, defaultdict
from native_bitmap import decode_bitmap, decode_bitmap_prefix, BitmapError
from native_dataset import resolve_dataset

# Observed bootstrap IDs, corroborated by matching system-view schemas and
# (for core index/object catalogs) independent link/bitmap evidence.
VIEWS = {3:"SYSIDX",4:"SYSPHYSIDX",5:"SYSIDXCOL",6:"SYSFKEY",7:"SYSDBSPACE",
         8:"SYSDOMAIN",9:"SYSUSER",10:"SYSTABLEPERM",12:"SYSOPTION",13:"SYSGROUP",
         14:"SYSPROCEDURE",15:"SYSPROCPARM",16:"SYSTRIGGER",17:"SYSPROCPERM",
         24:"SYSUSERTYPE",25:"SYSREMOTETYPE",26:"SYSSQLSERVERTYPE",48:"SYSEVENT",
         60:"SYSOBJECT",63:"SYSUSERAUTHORITY",70:"SYSDBFILE",72:"SYSDBSPACEPERM",
         79:"SYSLOGINPOLICY",80:"SYSLOGINPOLICYOPTION"}
CORE = {3:("table_id","index_id","object_id","phys_index_id","dbspace_id",
           "index_category","unique","index_name","not_enforced","file_id"),
        4:("table_id","phys_index_id","root","key_value_count","leaf_page_count",
           "depth","max_key_distance","seq_transitions","rand_transitions","rand_distance"),
        5:("table_id","index_id","sequence","column_id","order","primary_column_id"),
        60:("object_id","status","object_type","creation_time")}
TABLE_FIELDS = ("table_id","dbspace_id","count","creator","table_page_count","ext_page_count",
                "commit_action","share_type","object_id","last_modified_at","table_name",
                "table_type","replicate","server_type","pct_free","clustered_index_id",
                "encrypted","last_modified_tsn","file_id","table_type_str")

def bitmap_fields():
    return [dict(name=k,domain=28,width=32767,nullable=True)
            for k in ("allocation_bitmap","long_value_bitmap")]

def source_columns(names, schemas, name):
    ids=[tid for tid,n in names.items() if n==name]
    if len(ids)!=1:return None
    return schemas.get(ids[0])

def column_signature(cols):
    return tuple((c["name"],c["domain"],c["width"]) for c in cols)

def discover_schemas(names,schemas, *, allow_legacy_views=True):
    """Return explicitly labeled hypotheses, refusing missing/mismatched metadata.

    For nonbootstrap tables use the original ISYSTABCOL schema, requiring its
    fields to be present in the corresponding system view. Some view fields
    are derived and excluded from the underlying table.
    """
    found={}
    # Type-1 bootstrap row pages provide the actual names and schemas.
    # Prefer exact catalog column definitions, including domain 31 maps.
    for owner, name in names.items():
        cols = schemas.get(owner)
        if not name.upper().startswith("ISYS"):
            continue
        if not cols or [c.get("column_id") for c in cols] != list(range(1, len(cols)+1)):
            continue
        if len({c["name"].casefold() for c in cols}) != len(cols):
            raise ValueError("ambiguous system catalog columns")
        if any(role == name.upper() for role, _, _ in found.values()):
            raise ValueError("ambiguous system catalog role")
        found[owner] = (name.upper(), cols, "native catalog column definitions")
    if not allow_legacy_views:
        return found
    for owner,view in VIEWS.items():
        # Never assign the historical bootstrap ID when the actual catalog
        # identifies the same role at a different owner.
        if owner in names or any(n.upper()=="I"+view for n in names.values()):continue
        source=source_columns(names,schemas,view)
        if not source:continue
        if owner in CORE:
            if tuple(c["name"] for c in source)!=CORE[owner]:continue
            cols=[dict(c) for c in source]
            if owner==3:cols=cols[:-1] # compatibility-only file_id
            if owner==4:cols+=bitmap_fields()
            evidence="view-derived bootstrap layout"
        else:
            cols=schemas.get(owner)
            if not cols or not set(column_signature(cols))<=set(column_signature(source)):continue
            evidence="catalog columns corroborated by system view"
            if owner==6:
                # Actual ISYSTABCOL starts at column 2. The missing first
                # field is corroborated by both foreign and primary index links.
                if (tuple(c["name"] for c in source)[0]!="foreign_table_id"
                        or [c.get("column_id") for c in cols]!=list(range(2,8))
                        or column_signature(cols)!=column_signature(source[1:])):
                    continue
                cols=[dict(source[0])]+list(cols)
                evidence="missing leading column supplied by corroborated view"
            if owner==70:
                # Vendor documents the internal lob_map; the appended
                # descriptor decodes as a valid bitmap in the native sample.
                cols=list(cols)+[dict(name="lob_map",domain=28,width=32767,nullable=True)]
                evidence="catalog columns plus appended internal lob map"
        found[owner]=(view,cols,evidence)
    return found

def native_index_headers(data):
    """Find a unique marker-5 anchor for both observed native index types.

    Do not use the row-page marker-4 disambiguator for index pages.
    Physical type 3 is accepted only through the independent header check.
    """
    if len(data) % 4096:
        raise ValueError("incomplete page in index header scan")
    out={}
    for pn in range(1,len(data)//4096):
        page=data[pn*4096:(pn+1)*4096]
        if page[0xff2]&0xbf not in (1,3):continue
        sec=page[:512]; ring=sec+sec[:3]; key=pn.to_bytes(4,"little")
        candidates=[]
        pos=ring.find(key)
        while 0<=pos<512:
            head=sec[pos:]+sec[:pos]
            if head[:4]==key and head[16]==5 and int.from_bytes(head[20:22],"little") <= 4032:
                owner,index=int.from_bytes(head[24:28],"little"),int.from_bytes(head[28:32],"little")
                if owner:candidates.append((owner,index,head[36:40]))
            pos=ring.find(key,pos+1)
        if len(candidates)>1:
            # A key can repeat both the page number and marker by chance.
            # Break ties only with the observed four-byte header pair.
            # Keep unique anchors valid for layouts with other thresholds.
            candidates=[c for c in candidates if c[2]==b"\xcc\x0e\xcc\x0f"]
        if len(candidates)==1:out[pn]=candidates[0][:2]
    return out

def exact_walk(row,cols):
    import schema11 as s
    result=s._walk(row,cols,max_drop=0)
    if result is None and any(c["domain"] in s.TEXT and 0<=c["width"]<=255 for c in cols):
        result=s._walk(row,cols,max_drop=0,extended_255=True)
    return result

def read_bitmap(pages,ref):
    if isinstance(ref,bytes):
        return decode_bitmap(ref)
    if ref is None:
        raise BitmapError("absent bitmap")
    import schema11 as s
    if isinstance(ref,s.LongRef) and ref.usize is None:
        data=s.chunk_bytes(pages,ref)
        if data is None or len(data)<ref.total:
            raise BitmapError("incomplete bitmap")
        return decode_bitmap(data[:ref.total])
    if isinstance(ref,str):
        try:
            data=b"".join(bytes([ord(c)]) if ord(c)<=255 and ord(c) in s.CP1252_UNDEFINED else c.encode("cp1252") for c in ref)
        except UnicodeError:
            raise BitmapError("invalid short bitmap text representation") from None
        return decode_bitmap(data)
    raise BitmapError("unsupported bitmap descriptor")

def audit_maps(records,pages,expected, *, index=False):
    counts=Counter();claims={};conflicts=set();groups={}
    seen = set()
    for key,row in records:
        if key in seen:
            counts["duplicate_catalog_key"] += 1
        seen.add(key)
        maps=[]
        for field in ("allocation_bitmap","long_value_bitmap"):
            ref=row[field]
            if ref is None:
                counts[field+"_null"]+=1;maps.append(None);continue
            try:
                bm=read_bitmap(pages,ref)
                counts[field+"_decoded"]+=1;maps.append(bm.pages)
            except BitmapError:
                counts[field+"_unresolved"]+=1;maps.append(None)
        if None in maps:continue
        allocation,longmap=maps
        actual=allocation|longmap
        if key in groups and groups[key] != (allocation, longmap):
            conflicts.add(key)
        groups[key] = (allocation, longmap)
        overlap = allocation & longmap
        if overlap:
            counts["ordinary_extension_overlaps"] += len(overlap)
        if index:
            counts["roots_in_map"] += row["root"] in allocation - longmap
        if not overlap and actual == expected.get(key,set()):
            counts["exact_page_sets"] += 1
        counts["complete_maps"]+=1
        counts["mapped_page_references"]+=len(actual)
        counts["unmatched_map_pages"]+=len(actual-expected.get(key,set()))
        counts["unmapped_header_pages"]+=len(expected.get(key,set())-actual)
        for pn in actual:
            if pn in claims and claims[pn]!=key:counts["cross_owner_claims"]+=1
            claims[pn]=key
    # Groups with a missing catalog record or an incomplete pair cannot
    # corroborate their headers. Keep null pairs separate from mismatches.
    counts["headers_without_complete_map"] = sum(
        len(expected[key]) for key in expected.keys() - groups.keys()
    )
    counts["conflicting_keys"]=len(conflicts)
    counts["groups"]=len(groups)
    return dict(counts)


def discover_index_bitmap_fields(records,columns,pages,expected):
    """Find the ordered physical-index/long-map field pair by root evidence.

    Field positions and identifiers alone are not sufficient. A candidate
    has to decode both sparse streams, put each available physical root in
    the ordinary map only, and agree exactly with independent index headers
    for every index. Tied candidate pairs remain unresolved.
    """
    candidates=[c["name"] for c in columns if c.get("domain")==31 or
                c.get("domain") in (11,12,28) and c.get("width",0)>255]
    # Decode once per field and catalog record; all pairs use the same
    # candidate values. Unknown/not-present descriptors are not evidence.
    from itertools import permutations
    if len(candidates)>8:  # refuse an unbounded search over unknown fields
        return None
    entries=[]
    for rec in records:
        pair=(rec["table_id"],rec["phys_index_id"])
        maps={}
        for field in candidates:
            try:maps[field]=read_bitmap(pages,rec[field]).pages
            except (BitmapError,KeyError):pass
        entries.append((pair,rec["root"],maps))
    # Treat every decoded root and owned page as evidence. A single match
    # cannot outweigh a contradictory header, invalid stream or missing key.
    if not entries or len(entries) != len(expected) or {e[0] for e in entries} != set(expected):
        return None
    winners = []
    for a,b in permutations(candidates,2):
        for key,root,maps in entries:
            if a not in maps or b not in maps:
                break
            ordinary,extension=maps[a],maps[b]
            if (root not in ordinary or ordinary & extension
                    or ordinary | extension != expected[key]):
                break
        else:
            winners.append((a,b))
    return winners[0] if len(winners)==1 else None


def audit_links(decoded, schemas, headers):
    """Cross-check structural identities without exposing catalog values.

    Counts reflect only present records. Missing optional catalogs cannot
    establish completeness, even if no orphan links are observed.
    """
    def keyed(view, *fields):
        result = {}
        for row in decoded.get(view, ()):
            key = tuple(row[field] for field in fields)
            if any(type(v) is not int for v in key) or key in result:
                raise ValueError("missing or duplicate system catalog identity")
            result[key] = row
        return result

    physical = keyed("SYSPHYSIDX", "table_id", "phys_index_id")
    logical = keyed("SYSIDX", "table_id", "index_id")
    objects = keyed("SYSOBJECT", "object_id")
    keys = keyed("SYSIDXCOL", "table_id", "index_id", "column_id")
    columns = {(tid, col["column_id"]): col["object_id"]
               for tid, fields in schemas.items() for col in fields}
    object_ids = set(columns.values())
    sequences = set()
    for (tid, iid, _), row in keys.items():
        if "sequence" in row:
            position = (tid, iid, row["sequence"])
            if position in sequences:
                raise ValueError("duplicate index column position")
            sequences.add(position)
    links = [(tid, row["phys_index_id"]) for (tid, _), row in logical.items()
             if row["phys_index_id"] is not None]
    foreign = decoded.get("SYSFKEY", ())
    return {
        "physical_root_header_matches": sum(headers.get(row["root"]) == pair
                                            for pair, row in physical.items()),
        "physical_indexes": len(physical),
        "logical_indexes": len(logical),
        "logical_to_physical_links": len(links),
        "logical_to_physical_catalog_matches": sum(pair in physical for pair in links),
        "index_columns": len(keys),
        "index_column_to_logical_matches": sum((tid, iid) in logical for tid, iid, _ in keys),
        "index_column_to_schema_matches": sum((tid, cid) in columns for tid, _, cid in keys),
        "foreign_keys": len(foreign),
        "foreign_keys_with_both_index_links": sum(
            (r["foreign_table_id"], r["foreign_index_id"]) in logical and
            (r["primary_table_id"], r["primary_index_id"]) in logical for r in foreign
        ),
        "column_object_ids": len(object_ids),
        "column_object_ids_in_object_catalog": sum((oid,) in objects for oid in object_ids),
    }


def run_audit(data,pages,names,schemas,c7=None):
    import schema11 as s
    from forward11 import forwarding, live_rows
    from dbspace11 import MapError, head_sectors, regional_planes, last_plane_zero_candidates
    dataset=resolve_dataset(data,pages,require_allocation=False)
    allocation=dataset.allocation
    stale_rows=len(set(pages)-set(dataset.pages))
    pages=dataset.pages
    table_owner,column_owner=dataset.table_owner,dataset.column_owner
    names,schemas=dataset.names,dataset.schemas
    targets,stubs,forward_counts=forwarding(pages)
    # Real self-described catalogs do not need fixed bootstrap numbers.
    derived=discover_schemas(names,schemas,allow_legacy_views=allocation is None)
    owner_pages=defaultdict(list)
    for p in pages.values():owner_pages[p.owner].append(p)
    decoded={}
    index_columns=[]
    catalog_counts={}
    for owner,(view,cols,evidence) in derived.items():
        counts=Counter();core_rows=[];refs=set()
        # System catalogs can contain long chunks; first obtain descriptors
        # against full typed schemas, then exclude referenced chunk slots.
        for p in owner_pages.get(owner,[]):
            for slot,row,trusted in live_rows(p,targets,stubs):
                if not trusted:
                    counts["untrusted"]+=1;continue
                rec=exact_walk(row,cols)
                if rec is None:
                    counts["unclassified"]+=1;continue
                core_rows.append((p.pn,slot,rec))
                for v in rec.values():
                    if isinstance(v,s.LongRef):refs.update(s.chunk_slots(pages,v))
        rows=[rec for pn,slot,rec in core_rows if (pn,slot) not in refs]
        counts["typed_records"]=len(rows)
        # Only structural core records are retained for cross checks. No
        # credential/security catalog values are returned or serialized.
        logical_view=view[1:] if view.startswith("ISYS") else view
        required={
            "SYSIDX":{"table_id","index_id","phys_index_id"},
            "SYSPHYSIDX":{"table_id","phys_index_id","root"},
            "SYSIDXCOL":{"table_id","index_id","column_id"},
            "SYSOBJECT":{"object_id"},
            "SYSFKEY":{"foreign_table_id","foreign_index_id","primary_table_id","primary_index_id"},
        }
        fields={c["name"] for c in cols}
        if logical_view in required and required[logical_view]<=fields:
            if logical_view in decoded:
                raise ValueError("ambiguous physical catalog role")
            decoded[logical_view]=rows
            if logical_view=="SYSPHYSIDX":index_columns=cols
        catalog_counts[view]={"owner":owner,"evidence":evidence,**dict(counts)}
    headers=native_index_headers(data)
    stale_indexes=0
    if allocation:
        stale_indexes=len(set(headers)&allocation.free_pages)
        headers={pn:pair for pn,pair in headers.items() if pn not in allocation.free_pages}
    expected=defaultdict(set)
    for pn,pair in headers.items():expected[pair].add(pn)
    idx_rows=decoded.get("SYSPHYSIDX",[])
    bitmap_fields=discover_index_bitmap_fields(idx_rows,index_columns,pages,expected)
    index_records=[]
    if bitmap_fields:
        a,b=bitmap_fields
        index_records=[((r["table_id"],r["phys_index_id"]),
                        dict(r,allocation_bitmap=r[a],long_value_bitmap=r[b])) for r in idx_rows]
    link_checks = audit_links(decoded, schemas, headers)
    table_maps={}
    aux_claims=set()
    table_source=source_columns(names,schemas,"SYSTAB")
    table_schema=schemas.get(table_owner)
    if not (table_schema and names.get(table_owner,"").upper() in ("ISYSTAB","ISYSTABLE") and
            ({"tab_page_list","ext_page_list"} <= {c["name"] for c in table_schema}
             or {"allocation_bitmap","long_value_bitmap"} <= {c["name"] for c in table_schema})):
        table_schema=None
        if allocation is None and table_source and tuple(c["name"] for c in table_source)==TABLE_FIELDS:
            base=table_source[:-2]
            table_schema=base[:14]+bitmap_fields()+base[14:]
    if table_schema:
        rows=[];counts=Counter()
        for p in owner_pages.get(table_owner,[]):
            for _,row,t in live_rows(p,targets,stubs):
                if not t:counts["untrusted"]+=1;continue
                rec=exact_walk(row,table_schema)
                if rec is None or names.get(rec["table_id"])!=rec["table_name"]:
                    counts["unclassified"]+=1;continue
                if "tab_page_list" in rec:
                    rec["allocation_bitmap"]=rec["tab_page_list"]
                    rec["long_value_bitmap"]=rec["ext_page_list"]
                rows.append((rec["table_id"],rec))
        counts["typed_records"]=len(rows)
        table_maps=dict(counts)
        expected_tables={k:{p.pn for p in v} for k,v in owner_pages.items()}
        # Native auxiliary metadata pages lack marker-4 row headers.
        # Identify the two observed markers from the owning catalog map;
        # report them separately, never reinterpret them as typed rows.
        # Do not use claimed auxiliary pages to hide free/map conflicts.
        free_conflicts=set()
        for key,rec in rows:
            for field in ("allocation_bitmap","long_value_bitmap"):
                try:claimed=read_bitmap(pages,rec[field]).pages
                except BitmapError:continue
                for pn in claimed:
                    if allocation and pn in allocation.free_pages:
                        free_conflicts.add(pn)
                    if pn in pages or pn in headers or not 0<pn<len(data)//4096:
                        continue
                    if allocation and pn in allocation.free_pages:continue
                    try:h=head_sectors(data,pn,1)
                    except MapError:continue
                    if data[pn*4096+0xff2]&0xbf==5 and h[16] in (11,20):
                        expected_tables.setdefault(key,set()).add(pn)
                        aux_claims.add(pn)
        table_maps.update(audit_maps(rows,pages,expected_tables))
        table_maps["claimed_auxiliary_metadata_pages"]=len(aux_claims)
        table_maps["free_page_claim_conflicts"]=len(free_conflicts)
    # Bootstrap catalog owner 1 is described by separate marker-20 maps
    # rather than self-referential row descriptors. Match their union to
    # independent live headers. Marker-21's purpose remains unclassified,
    # but its sparse payload and index references can be checked.
    special=Counter()
    bootstrap=set()
    metadata=Counter()
    unclassified=0
    all_claimed=set(pages)|set(headers)|aux_claims
    if allocation:
        all_claimed|=allocation.free_pages|allocation.map_pages|{0}
        for pn in range(1,allocation.page_count):
            if pn in all_claimed:continue
            try:h=head_sectors(data,pn)
            except MapError:
                unclassified+=1;continue
            typ=data[pn*4096+0xff2]&0xbf
            marker=h[16]
            metadata[(typ,marker)]+=1
            if (typ,marker) not in ((8,20),(5,21)):continue
            try:bm,_=decode_bitmap_prefix(h[24:])
            except BitmapError:
                special["undecodable"]+=1;continue
            if typ==8:
                bootstrap.update(bm.pages)
                special["bootstrap_maps"]+=1
            else:
                special["marker21_maps"]+=1
                special["marker21_index_references"]+=len(bm.pages&headers.keys())
                special["marker21_references"]+=len(bm.pages)
        special["bootstrap_mapped_pages"]=len(bootstrap)
        expected_bootstrap={p.pn for p in owner_pages.get(table_owner,[])}
        special["bootstrap_exact"] = int(bool(bootstrap) and bootstrap==expected_bootstrap)
        special["bootstrap_free_conflicts"]=len(bootstrap&allocation.free_pages)
    plane_report={}
    if allocation:
        planes=regional_planes(data,allocation)
        plane_report={"set_bits":[len(p) for p in planes],
                      "outside_file":[sum(v>=allocation.page_count for v in p) for p in planes],
                      "nested_category_differences":[len(planes[i]-planes[i+1]) for i in range(1,4)],
                      "row_header_categories_checked":len(pages),
                      "row_header_category_matches":sum(
                          all((pn in planes[k])==((p.kind&15)<k) for k in range(1,5))
                          for pn,p in pages.items()),
                      "plane6_long_kind20":sum(pn in pages and pages[pn].kind==20 for pn in planes[6])}
        if c7:plane_report["eighth_plane_unique_zero_candidates"]=last_plane_zero_candidates(data,allocation,c7)
    missing={owner for owner in owner_pages if owner not in (table_owner,column_owner) and (owner not in names or not schemas.get(owner))}
    return {"system_catalogs":catalog_counts,"missing_owner_count":len(missing),
            "missing_owners_with_schema_hypothesis":len(missing&derived.keys()),
            "index_header_count":len(headers),"cross_checks":link_checks,
            "index_maps":{**audit_maps(index_records,pages,expected,index=True),
                          "field_pair_discovered":bitmap_fields is not None},
            "table_maps":table_maps,"forwarding":forward_counts,
            "native_free_page_map_decoded":allocation is not None,
            "allocation": {"free_pages":len(allocation.free_pages) if allocation else 0,
                           "regional_maps":len(allocation.map_pages) if allocation else 0,
                           "regional_geometry_candidates":allocation.candidate_layouts if allocation else 0,
                           "regional_stride":allocation.stride if allocation else None,
                           "discovered_table_owner":table_owner if allocation else None,
                           "discovered_column_owner":column_owner if allocation else None,
                           "stale_row_headers":stale_rows,"stale_index_headers":stale_indexes,
                           "unclassified_headers":unclassified,
                           "metadata_headers":{f"{typ}:{marker}":count for (typ,marker),count in metadata.items()},
                           "physically_accounted_pages":len(all_claimed)+sum(metadata.values()),
                           "special_bitmaps":dict(special),"regional_planes":plane_report},
            "native_catalog_complete":False}

if __name__=="__main__":
    import argparse,json
    import page11,rowpage11,schema11
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument("fill_decoded_file")
    cli.add_argument("calibration_json")
    args=cli.parse_args()
    with open(args.fill_decoded_file,"rb") as f:data=f.read()
    c7=rowpage11.load_c7(args.calibration_json)
    rowpage11.learn_flip(data);rowpage11.learn_d_hints(data,c7)
    pages={p.pn:p for p in page11.iter_pages(data,c7=c7)}
    print(json.dumps(run_audit(data,pages,None,None,c7),sort_keys=True))
