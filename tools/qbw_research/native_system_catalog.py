"""Read-only SA11 system-catalog and stored allocation map audit.

Uses schemas from the matching file's documented SYS* views (not hardcoded
company values); does not export catalog contents or credentials. The
observed bootstrap owner IDs and field layouts must be corroborated against
metadata/headers. This is not a decoder of the dbspace-wide free-page map.
"""
from collections import Counter, defaultdict
from native_bitmap import decode_bitmap, BitmapError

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

def discover_schemas(names,schemas):
    """Return explicitly labeled hypotheses, refusing missing/mismatched metadata.

    For nonbootstrap tables use the original ISYSTABCOL schema, requiring its
    fields to be present in the corresponding system view. Some view fields
    are derived and excluded from the underlying table.
    """
    found={}
    for owner,view in VIEWS.items():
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
    import rowpage11 as rp
    out={}
    for pn in range(1,len(data)//4096):
        page=data[pn*4096:(pn+1)*4096]
        if page[0xff2]&0xbf not in (1,3):continue
        sec=page[:512]; ring=sec+sec[:3]; key=pn.to_bytes(4,"little")
        candidates=[]
        pos=ring.find(key)
        while 0<=pos<512:
            rot=rp.sector_rotation(pos,0,0 if pn&1 else 1)
            head=sec[rot:]+sec[:rot]
            if head[:4]==key and head[16]==5:
                owner,index=int.from_bytes(head[24:28],"little"),int.from_bytes(head[28:32],"little")
                if owner:candidates.append((owner,index))
            pos=ring.find(key,pos+1)
        if len(candidates)==1:out[pn]=candidates[0]
    return out

def exact_walk(row,cols):
    import schema11 as s
    result=s._walk(row,cols,max_drop=0)
    if result is None and any(c["domain"] in s.TEXT and 0<=c["width"]<=255 for c in cols):
        result=s._walk(row,cols,max_drop=0,extended_255=True)
    return result

def read_bitmap(pages,ref):
    import schema11 as s
    if not isinstance(ref,s.LongRef) or ref.usize is not None:
        raise BitmapError("unsupported bitmap descriptor")
    data=s.chunk_bytes(pages,ref)
    if data is None or len(data)<ref.total:
        raise BitmapError("incomplete bitmap")
    return decode_bitmap(data[:ref.total])

def audit_maps(records,pages,expected, *, index=False):
    counts=Counter();claims={};conflicts=set();groups={}
    for key,row in records:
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
        if key in groups:
            if groups[key]!=actual:conflicts.add(key)
            counts["duplicate_catalog_key"]+=1
        else:groups[key]=actual
        if index:
            counts["roots_in_map"]+=row["root"] in allocation
        if actual==expected.get(key,set()):counts["exact_page_sets"]+=1
        counts["complete_maps"]+=1
        counts["mapped_page_references"]+=len(actual)
        counts["unmatched_map_pages"]+=len(actual-expected.get(key,set()))
        counts["unmapped_header_pages"]+=len(expected.get(key,set())-actual)
        for pn in actual:
            if pn in claims and claims[pn]!=key:counts["cross_owner_claims"]+=1
            claims[pn]=key
    counts["conflicting_keys"]=len(conflicts)
    counts["groups"]=len(groups)
    return dict(counts)

def run_audit(data,pages,names,schemas):
    import schema11 as s
    derived=discover_schemas(names,schemas)
    owner_pages=defaultdict(list)
    for p in pages.values():owner_pages[p.owner].append(p)
    decoded={}
    catalog_counts={}
    for owner,(view,cols,evidence) in derived.items():
        counts=Counter();core_rows=[];refs=set()
        # System catalogs can contain long chunks; first obtain descriptors
        # against full typed schemas, then exclude referenced chunk slots.
        for p in owner_pages.get(owner,[]):
            if p.kind>=17:continue
            for slot,row,trusted in p.rows():
                if not trusted:
                    counts["untrusted"]+=1;continue
                if len(row)==9 and row[2]&4:
                    counts["forwarding"]+=1;continue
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
        if owner in CORE or owner in (6,70):decoded[owner]=rows
        catalog_counts[view]={"owner":owner,"evidence":evidence,**dict(counts)}
    headers=native_index_headers(data)
    expected=defaultdict(set)
    for pn,pair in headers.items():expected[pair].add(pn)
    idx_rows=decoded.get(4,[])
    index_records=[((r["table_id"],r["phys_index_id"]),r) for r in idx_rows]
    roots={(r["table_id"],r["phys_index_id"]):r["root"] for r in idx_rows}
    logical=[r for r in decoded.get(3,[])]
    logical_ids={(r["table_id"],r["index_id"]) for r in logical}
    index_keys=decoded.get(5,[])
    object_ids={r["object_id"] for r in decoded.get(60,[])}
    column_object_ids={c["object_id"] for cols in schemas.values() for c in cols}
    link_checks={
       "physical_root_header_matches":sum(headers.get(root)==pair for pair,root in roots.items()),
       "logical_to_physical_catalog_matches":sum((r["table_id"],r["phys_index_id"]) in roots for r in logical if r["phys_index_id"] is not None),
       "index_column_to_logical_matches":sum((r["table_id"],r["index_id"]) in logical_ids for r in index_keys),
       "foreign_keys_with_both_index_links":sum((r["foreign_table_id"],r["foreign_index_id"]) in logical_ids and (r["primary_table_id"],r["primary_index_id"]) in logical_ids for r in decoded.get(6,[])),
       "column_object_ids":len(column_object_ids),
       "column_object_ids_in_object_catalog":len(column_object_ids&object_ids)}
    table_maps={}
    table_source=source_columns(names,schemas,"SYSTAB")
    if table_source and tuple(c["name"] for c in table_source)==TABLE_FIELDS:
        base=table_source[:-2]
        table_schema=base[:14]+bitmap_fields()+base[14:]
        rows=[];counts=Counter()
        for p in owner_pages.get(1,[]):
            if p.kind>=17:continue
            for _,row,t in p.rows():
                if not t:counts["untrusted"]+=1;continue
                rec=exact_walk(row,table_schema)
                if rec is None or names.get(rec["table_id"])!=rec["table_name"]:
                    counts["unclassified"]+=1;continue
                rows.append((rec["table_id"],rec))
        counts["typed_records"]=len(rows)
        table_maps=dict(counts)
        table_maps.update(audit_maps(rows,pages,{k:{p.pn for p in v} for k,v in owner_pages.items()}))
    missing={owner for owner in owner_pages if owner>=3 and (owner not in names or not schemas.get(owner))}
    return {"system_catalogs":catalog_counts,"missing_owner_count":len(missing),
            "missing_owners_with_schema_hypothesis":len(missing&derived.keys()),
            "index_header_count":len(headers),"cross_checks":link_checks,
            "index_maps":audit_maps(index_records,pages,expected,index=True),
            "table_maps":table_maps,"native_free_page_map_decoded":False,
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
    print(json.dumps(run_audit(data,pages,schema11.load_names(data,c7,pages=pages.values()),
                              schema11.load_schema(data,c7,pages=pages.values())),sort_keys=True))
