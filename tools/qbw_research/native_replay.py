"""SA11 source-layout re-encoder. Research only; not an independent QBW writer.

Rebuilds unchanged typed records from a decoded SQLite snapshot using
original row layout metadata. Unknown/catalog/index pages and compressed
chunk representations remain source-template material. Rejects any change
to a value (which could invalidate internal indexes or other invariants).
All input and output files must remain local/private.
"""
from collections import Counter, defaultdict
import datetime
from decimal import Decimal, localcontext
import os, sqlite3, struct, tempfile
from pathlib import Path
from native_dataset import resolve_dataset
from snapshot_checks import check_native_report, forwarding as checked_forwarding, tables as sql_tables


class ReplayError(ValueError):
    pass


def text_bytes(value):
    import schema11 as s
    if isinstance(value,bytes):
        return value
    return b"".join(bytes([ord(ch)]) if ord(ch) <= 255 and ord(ch) in s.CP1252_UNDEFINED else ch.encode("cp1252") for ch in value)


def numeric_bytes(value, length, ctrl):
    """Preserve the native exponent/sign/width, deriving all digit bytes."""
    value=Decimal(value)
    with localcontext() as ctx:
        ctx.prec=max(300,len(value.as_tuple().digits)+256)
        coeff=abs(value).scaleb(-2*((ctrl&127)-64))
        if coeff!=coeff.to_integral_value() or (value!=0 and value.is_signed()!=bool(ctrl&128)):
            raise ReplayError("numeric layout mismatch")
        n=int(coeff)
    out=bytearray()
    for _ in range(length):
        n,d=divmod(n,100);out.append(d)
    if n:
        raise ReplayError("numeric coefficient overflow")
    return bytes([length,ctrl])+out


def capture(row,cols):
    """Find the same accepted walk as schema11, retaining only layout choices."""
    import schema11 as s
    r=s.strip_extra(row);n=len(r)
    for extended,max_drop in ((False,16),(True,0)):
        if extended and not any(c["domain"] in s.TEXT and 0<=c["width"]<=255 for c in cols):
            continue
        for drop in range(min(max_drop,len(cols))+1):
            use=cols[:len(cols)-drop]
            nn=sum(c["nullable"] for c in use);nb=(nn+7)//8
            bitmap=r[3:3+nb];o=3+nb;bit=0;forms=[];values={}
            try:
                for c in use:
                    if c["nullable"]:
                        present=bitmap[bit//8]&(128>>(bit%8));bit+=1
                        if not present:
                            forms.append(None);values[c["name"]]=None;continue
                    v,end=s.read_value(r,o,c,extended_255=extended)
                    if end>n:raise ReplayError("overrun")
                    dom=c["domain"];form=()
                    if isinstance(v,s.LongRef):
                        form=("ref",v,r[o+1+len(v.prefix)])
                    elif dom in s.NUMERIC:form=("numeric",r[o],r[o+1])
                    elif dom in s.TEXT:form=("ff" if end-o==len(text_bytes(v))+3 else "short",)
                    elif dom in (13,14):
                        td=v-s.DATE_EPOCH
                        form=("minute_bias",int.from_bytes(r[o:o+4],"little")-(td.days*1440+td.seconds//60))
                    forms.append(form);values[c["name"]]=v;o=end
            except (ValueError,IndexError,OverflowError,TypeError):continue
            if o!=n and not (o<n==9 and (not any(r[o:]) or (drop==0 and o==8))):continue
            values.update((c["name"],None) for c in cols[len(use):])
            return values,(use,forms,row[2],row[3:4] if row[2]&64 else b"",bitmap,r[o:])
    raise ReplayError("unsupported row layout")


def encode_value(v,c,form):
    import schema11 as s
    dom=c["domain"]
    if form and form[0]=="ref":
        _,ref,ctrl=form
        return (bytes([128|len(ref.prefix)])+ref.prefix+bytes([ctrl])
                +struct.pack("<IIHH",ref.total,ref.page,ref.unknown,ref.slot)
                +(struct.pack("<I",ref.usize) if ref.usize is not None else b""))
    if dom in s.NUMERIC:return numeric_bytes(v,*form[1:])
    if dom in s.TEXT:
        b=text_bytes(v)
        if form[0]=="ff":return b"\xff"+len(b).to_bytes(2,"big")+b
        return bytes([len(b)])+b
    if dom in (6,13,14):
        dt=datetime.datetime.fromisoformat(v) if isinstance(v,str) else v
        td=dt-s.DATE_EPOCH
        mins=td.days*1440+td.seconds//60
        if dom==6:
            if td.seconds%60 or td.microseconds:raise ReplayError("date precision")
            return mins.to_bytes(4,"little")
        bias=form[1];mins+=bias
        us=(td.seconds%60)*1000000+td.microseconds-bias*60000000
        return struct.pack("<II",mins,us)
    if dom==4:return struct.pack("<f",v)
    if dom==5:return struct.pack("<d",v)
    if dom in s.FIXED:return int(v).to_bytes(s.FIXED[dom],"little",signed=dom in (1,2,20))
    raise ReplayError("unsupported domain")


def encode_row(values,layout):
    use,forms,flags,extra,bitmap,padding=layout
    body=bytearray();bit=0;new_bitmap=bytearray(bitmap)
    for c,form in zip(use,forms,strict=True):
        v=values[c["name"]]
        if c["nullable"]:
            mask=128>>(bit%8)
            if v is None:new_bitmap[bit//8]&=255^mask
            else:new_bitmap[bit//8]|=mask
            bit+=1
        if v is None:
            if form is not None:raise ReplayError("null changed")
            continue
        if form is None:raise ReplayError("null changed")
        body.extend(encode_value(v,c,form))
    raw=bytes([flags])+extra+new_bitmap+body+padding
    return struct.pack("<H",len(raw)+2)+raw


def quote(name):
    return '"'+name.replace('"','""')+'"'


def replay_tables(db, dataset, forward_report):
    """Bind report, SQLite inventory and live source evidence before replay."""
    names = dataset.names
    schema = dataset.schemas
    ordinary = {
        tid for tid, name in names.items()
        if tid not in (dataset.table_owner, dataset.column_owner)
        and not name.upper().startswith("ISYS")
    }
    live = {page.owner for page in dataset.pages.values()}
    if any(tid not in names or not schema.get(tid) for tid in live):
        raise ReplayError("missing live page definition")
    typed = dataset.evidence.counts
    required = ordinary & (live | set(typed))
    fields = sql_tables(db)
    if check_native_report(db, fields):
        raise ReplayError("unknown catalog count")
    if checked_forwarding(db) != {**forward_report, "chunk_target_conflicts": 0}:
        raise ReplayError("forwarding evidence differs from live pages")
    seen = set()
    tables = {}
    for name, tid, count in db.execute("SELECT table_name,table_id,exported FROM _export_report"):
        if (tid not in ordinary or names[tid] != name or tid in seen or
                (tid in typed and count != typed[tid])):
            raise ReplayError("source export not reconciled with discovered catalog")
        seen.add(tid)
        if schema.get(tid):
            if fields.get(name) != [col["name"] for col in schema[tid]]:
                raise ReplayError("missing or changed SQL schema")
            # Walk even zero-count tables so an incorrect count cannot hide live rows.
            tables[name] = tid
        elif count or name in fields:
            raise ReplayError("missing catalog schema")
    if not required <= seen or not tables:
        raise ReplayError("incomplete source catalog coverage")
    return tables


def rebuild_rows(filled,pages,db,c7):
    """Return rebuilt logical row buffers, checking all SQL values in order."""
    import schema11 as s
    from forward11 import forwarding, live_rows
    from export11 import sql_value

    dataset=resolve_dataset(filled,pages)
    pages=dataset.pages
    schema=dataset.schemas
    targets,stubs,forward_report=forwarding(pages)
    report=Counter();buffers={};by_table=defaultdict(list);chunks=set()
    tables = replay_tables(db, dataset, forward_report)
    for p in sorted(pages.values(),key=lambda p:p.pn):
        if p.owner in tables.values():by_table[p.owner].append(p)
    # Determine actual long chunks before matching SQL order.
    for tid,pp in by_table.items():
        cols=schema[tid]
        if not any(c["domain"] in s.TEXT and (c["width"]>255 or c["domain"] in s.BINARY) for c in cols):continue
        for p in pp:
            for i,row,trusted in live_rows(p,targets,stubs):
                if not trusted:raise ReplayError("untrusted row")
                rec=s.walk(row,cols)
                if rec:
                    for v in rec.values():
                        if isinstance(v,s.LongRef):chunks.update(s.chunk_slots(pages,v))
    if targets & chunks:
        raise ReplayError("forwarding target overlaps a long-value chunk")
    for name,tid in tables.items():
        cols=schema[tid]
        cur=iter(db.execute("SELECT * FROM "+quote(name)+" ORDER BY rowid"))
        for p in by_table[tid]:
            for i,row,trusted in live_rows(p,targets,stubs):
                if (p.pn,i) in chunks:continue
                if not trusted:raise ReplayError("untrusted row")
                try:rec,layout=capture(row,cols)
                except ReplayError:raise ReplayError("unsupported row layout at selected record") from None
                sql=next(cur,None)
                if sql is None:raise ReplayError("missing SQL row")
                values=dict(zip((c["name"] for c in cols),sql,strict=True))
                for c in cols:
                    n=c["name"];v=rec[n]
                    if isinstance(v,s.LongRef):
                        resolved,ok=s.resolve_long(pages,v,c["domain"],recover=lambda ref:s.recover_single_compressed(filled,pages,c7,ref))
                        if not ok or sql_value(resolved)!=values[n]:raise ReplayError("long value mismatch")
                        report["verified_long_values"]+=1
                        if v.usize is not None:report["compressed_source_chunks"]+=1
                        else:
                            # Rebuild the uncompressed chain payload from SQL;
                            # the original chunk headers, links, slot extents
                            # and any bytes beyond the declared total are
                            # source-layout metadata.
                            payload=text_bytes(values[n])
                            if len(payload)!=v.total:raise ReplayError("long payload length mismatch")
                            pos=0
                            for page_no,slot in s.chunk_slots(pages,v):
                                cp=pages[page_no];start=28+cp.slots[slot]
                                length=int.from_bytes(cp.buf[start:start+2],"little")
                                hlen=7 if cp.buf[start+2]&4 else 3
                                amount=min(length-hlen,len(payload)-pos)
                                if amount<0:raise ReplayError("chunk length mismatch")
                                if amount:
                                    piece=payload[pos:pos+amount]
                                    if piece!=cp.buf[start+hlen:start+hlen+amount]:
                                        raise ReplayError("chunk payload mismatch")
                                    buffer=buffers.setdefault(page_no,bytearray(cp.buf))
                                    buffer[start+hlen:start+hlen+amount]=piece
                                    pos+=amount
                                    report["long_payload_bytes_reencoded"]+=amount
                            if pos!=len(payload):raise ReplayError("incomplete long reconstruction")
                            report["uncompressed_long_values_reencoded"]+=1
                    elif sql_value(v)!=values[n]:raise ReplayError("SQL value mismatch")
                encoded=encode_row(values,layout)
                if encoded!=row:
                    raise ReplayError("row re-encoding differs")
                buf=buffers.setdefault(p.pn,bytearray(p.buf))
                a=28+p.slots[i];buf[a:a+len(encoded)]=encoded
                report["rows_reencoded"]+=1
                report["row_bytes_reencoded"]+=len(encoded)
        if next(cur,None) is not None:raise ReplayError("extra SQL row")
        report["tables"]+=1
    report["row_and_chunk_pages_reencoded"]=len(buffers)
    return buffers,dict(report)


def fold(buf,lp):
    out=bytearray(buf)
    out[18:20]=buf[4080:4082];out[6:16]=buf[4082:4092]
    out[4080:4096]=lp[4080:4096]
    return bytes(out)


def rotate_right(b,k):
    return b[-k:]+b[:-k] if k else b


def inverse_sector7(lp,r7):
    t=(496-r7)%512
    if t>480:raise ReplayError("unsupported sector-seven rotation")
    s7=lp[3584:4080];trailer=lp[4080:]
    logical=s7[:t]+trailer+s7[t+16:]+s7[t:t+16]
    unit=rotate_right(logical,r7)
    if unit[496:]!=trailer:raise ReplayError("trailer mismatch")
    return unit[:496]


def reencode_head(lp,original_fill,pn):
    """Find each inverse rotation by exact 512-byte equality to source.

    This is an unchanged-source replay, so the source is independent
    evidence of the inverse. Identically zero/symmetric sectors may admit
    multiple equivalent shifts; those regenerate the same physical bytes.
    """
    import rowpage11 as rp
    r0=rp.find_r0(original_fill[:512],pn)
    if r0 is None or rotate_right(lp[:512],r0)!=original_fill[:512]:
        raise ReplayError("page anchor or sector zero differs")
    head=bytearray()
    for i in range(7):
        logical=lp[i*512:(i+1)*512]
        original=original_fill[i*512:(i+1)*512]
        rot=(original+original[:-1]).find(logical)
        if not 0<=rot<512:
            raise ReplayError("no evidenced exact inverse rotation")
        result=rotate_right(logical,rot)
        if result!=original:
            raise ReplayError("inverse rotation differs")
        head.extend(result)
    return bytes(head)


def reencode_page(lp,original_fill,pn,c7):
    """Regenerate a page using exact source-byte checks, not a fixed cutoff."""
    head=reencode_head(lp,original_fill,pn)
    import rowpage11 as rp
    r0=rp.find_r0(original_fill[:512],pn)
    # Both parity conventions and both half-sector orientations are
    # bounded hypotheses; accept only the one reproducing every byte.
    rotations=set()
    for q in (0,1):
        p=(r0-2*((7+q)//2))%512
        rotations.update((p,(p+256)%512))
    for rr in sorted(rotations):
        if rr not in c7:continue
        try:plain=inverse_sector7(lp,rr)
        except ReplayError:continue
        correction=c7[rr];actual=original_fill[3584:4080]
        for d in range(1,256,2):
            if all((x+d*y)&255==z for x,y,z in zip(plain,correction,actual,strict=True)):
                return head+bytes((x+d*y)&255 for x,y in zip(plain,correction,strict=True))+lp[4080:]
    raise ReplayError("sector-seven parameters not verified")


def apply_fill(filled,k,steps):
    if len(filled)%4096 or type(k) is not int or not 0<=k<256:
        raise ReplayError("invalid fill geometry")
    out=bytearray(filled)
    for pn in range(1,len(out)//4096):
        for si in range(8):
            off=pn*4096+si*512;n=512 if si<7 else 496
            base=(k+pn+si)&255;step=steps.get((pn+si+1)//2)
            if type(step) is not int or not 0<=step<256:
                raise ReplayError("missing or invalid fill step")
            out[off:off+n]=bytes((x+base+i*step)&255 for i,x in enumerate(out[off:off+n]))
    return bytes(out)


def replay(filled,pages,db,c7,k,steps,source,destination):
    """Only publish an exact reconstruction. Original source remains untouched."""
    buffers,report=rebuild_rows(filled,pages,db,c7)
    rebuilt=bytearray(filled)
    for pn,buf in buffers.items():
        p=pages[pn];lp=fold(buf,p.raw);off=pn*4096
        original=filled[off:off+4096]
        if p.safe_end<4092:
            # Only first seven sectors were verified. Preserve source sector
            # 7 and allow no changed byte outside the verified prefix.
            if lp[3584:]!=p.raw[3584:]:
                raise ReplayError("untrusted sector changed")
            head=reencode_head(lp,original,pn)
            rebuilt[off:off+4096]=head+original[3584:]
            report["source_sector7_preserved"]=report.get("source_sector7_preserved",0)+1
        else:
            rebuilt[off:off+4096]=reencode_page(lp,original,pn,c7)
    output=apply_fill(rebuilt,k,steps)
    if output!=source:raise ReplayError("physical reconstruction differs")
    target=Path(destination)
    # Caller chooses a new local path; never replace a source or overwrite.
    with tempfile.TemporaryDirectory(prefix=".native-replay-", dir=target.absolute().parent) as tmp:
        staged = Path(tmp) / "verified.qbw"
        with staged.open("xb") as f:
            os.chmod(staged, 0o600)
            f.write(output)
            f.flush()
            os.fsync(f.fileno())
        os.link(staged, target)  # exclusive atomic publication after close
    return {**report,"physical_pages":len(output)//4096,"byte_identical":True,
            "source_template_required":True,"independent_native_export":False}

def main():
    import argparse,json
    import rowpage11 as rp
    import fill11,page11
    from contextlib import closing
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("source_qbw",help="legitimate original native file, never modified")
    p.add_argument("decoded_sqlite",help="unchanged fully reconciled decoder export")
    p.add_argument("calibration_json",help="legitimate matching sector-seven calibration")
    p.add_argument("new_qbw",help="new private research output; must not exist")
    p.add_argument("--ack-source-template",action="store_true",required=True,
                   help="acknowledge that original layout/index/unknown bytes are retained")
    a=p.parse_args()
    try:
        if Path(a.new_qbw).exists() or Path(a.new_qbw).suffix.lower()!=".qbw":
            raise ReplayError("new destination required")
        source=Path(a.source_qbw).read_bytes()
        k=fill11.find_k(source);steps=fill11.find_steps(source,k)
        fill11.repair_steps(source,k,steps)
        filled=fill11.decode(source,k,steps)
        c7=rp.load_c7(a.calibration_json);rp.learn_flip(filled);rp.learn_d_hints(filled,c7)
        pages={p.pn:p for p in page11.iter_pages(filled,c7=c7)}
        with closing(sqlite3.connect(Path(a.decoded_sqlite).resolve().as_uri()+"?mode=ro",uri=True)) as db:
            db.execute("BEGIN")
            report=replay(filled,pages,db,c7,k,steps,source,a.new_qbw)
        print(json.dumps(report,sort_keys=True))
    except (OSError,ValueError,sqlite3.Error,OverflowError,IndexError):
        p.exit(1,"Native source-layout replay refused; no output published.\n")

if __name__=="__main__":main()
