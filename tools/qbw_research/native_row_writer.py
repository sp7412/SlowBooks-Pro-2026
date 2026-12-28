"""Source-free typed-row and allocation primitives for SA11 research.

Generate the observed row/value/long-chain and regional bitmap *structures*
from new data, not a source layout. These functions do not generate a native
superblock, transaction logs, page checksums, physical index metadata or
unknown engine fields, and never claim to produce a QuickBooks-openable QBW.
"""
from datetime import datetime, date, time
from decimal import Decimal
import math
import struct

PAGE = 4096
ROW_END = 4092
HEAD = 28
EPOCH = datetime(1600, 2, 29)
MAX_LONG = 64 * 1024 * 1024
FIXED = {1: 2, 2: 4, 19: 1, 20: 8, 21: 4, 22: 2, 23: 8, 24: 1}
SIGNED = {1, 2, 20}
TEXT = {7, 8, 9, 10}
BINARY = {11, 12, 28, 31}
NUMERIC = {3, 27}
UNDEFINED = frozenset((0x81,0x8d,0x8f,0x90,0x9d))


class WriterError(ValueError):
    pass


def uint(value, width):
    if type(value) is not int or not 0<=value<1<<(width*8):
        raise WriterError("unsigned integer outside supported width")
    return value.to_bytes(width,"little")


def text_bytes(value):
    if not isinstance(value,str):
        raise WriterError("text value required")
    try:
        return b"".join(bytes([ord(c)]) if ord(c) in UNDEFINED else c.encode("cp1252") for c in value)
    except UnicodeError:
        raise WriterError("text cannot be represented losslessly as CP1252") from None


def encode_numeric(value):
    """Exact canonical base-100 coefficient; no floats or rounding."""
    if isinstance(value,bool) or not isinstance(value,(Decimal,int,str)):
        raise WriterError("numeric must be exact Decimal, integer or string")
    try:
        n=Decimal(value)
    except ArithmeticError:
        raise WriterError("invalid numeric") from None
    if not n.is_finite():
        raise WriterError("nonfinite numeric")
    sign,digits,exponent=n.as_tuple()
    if not n:
        return b"\x00\x81"
    if len(digits)>510:
        raise WriterError("numeric coefficient exceeds bound")
    coefficient=0
    for digit in digits:
        coefficient=coefficient*10+digit
    exp,odd=divmod(exponent,2)
    if odd:
        coefficient*=10
    while coefficient%100==0:
        coefficient//=100;exp+=1
    if not -64<=exp<=63:
        raise WriterError("numeric exponent exceeds observed encoding")
    packed=bytearray()
    while coefficient:
        coefficient,digit=divmod(coefficient,100)
        packed.append(digit)
    if len(packed)>255:
        raise WriterError("numeric digit count exceeds one-byte field")
    return bytes((len(packed),(exp+64)|(128 if sign else 0)))+packed


def encode_temporal(value,domain):
    if isinstance(value,str):
        try:
            value=datetime.fromisoformat(value)
        except ValueError:
            raise WriterError("invalid ISO temporal value") from None
    if isinstance(value,date) and not isinstance(value,datetime):
        value=datetime.combine(value,time())
    if not isinstance(value,datetime) or value.tzinfo is not None:
        raise WriterError("naive datetime required")
    delta=value-EPOCH
    minutes=delta.days*1440+delta.seconds//60
    microseconds=1_000_000*(delta.seconds%60)+delta.microseconds
    if domain==6:
        if microseconds:
            raise WriterError("minute-only date cannot store subminute precision")
        return uint(minutes,4)
    return uint(minutes,4)+uint(microseconds,4)


def encode_row_page(pn,owner,rows, *, kind=1,physical_type=5):
    """Create a fresh logical row page with exact backward-packed extent.

    None rows are deleted slots. Nonempty rows are packed without gaps;
    sector-seven trailer-displaced row bytes are stashed in the header.
    """
    if not pn or not owner:
        raise WriterError("positive page and owner required")
    buf=bytearray(PAGE)
    buf[:4]=uint(pn,4);buf[16]=4;buf[17:18]=uint(kind,1)
    buf[24:28]=uint(owner,4)
    rows=list(rows)
    if len(rows)>(ROW_END-HEAD)//2:
        raise WriterError("too many row directory entries")
    buf[22:24]=uint(len(rows),2)
    end=ROW_END
    for slot,row in reversed(tuple(enumerate(rows))):
        if row is None:
            continue
        if not isinstance(row,bytes) or len(row)<3 or int.from_bytes(row[:2],"little")!=len(row):
            raise WriterError("invalid typed or chunk row length")
        start=end-len(row)
        if start<HEAD+2*len(rows):
            raise WriterError("rows exceed page capacity")
        buf[start:end]=row;buf[28+2*slot:30+2*slot]=uint(start-HEAD,2)
        end=start
    buf[20:22]=uint(end-HEAD,2)
    # The row data through offset 4092 may overlap the physical trailer;
    # move the observed final 12 logical bytes into their header stash.
    stash=bytes(buf[4080:4092])
    buf[18:20]=stash[:2];buf[6:16]=stash[2:]
    buf[4080:4096]=bytes(16);buf[0xff2:0xff3]=uint(physical_type,1)
    return bytes(buf)


def row_bytes(body,flags=0):
    return uint(len(body)+3,2)+uint(flags,1)+body


class LongPagePool:
    """Allocate fresh one-chunk pages from caller-provided unclaimed IDs.

    IDs, including gaps and reserved map/metadata pages, are planned by the
    caller. Allocation never borrows a source page number or layout.
    """
    def __init__(self, owner, available_pages, *, chunk_payload=3000, kind=20):
        if not 1<=chunk_payload<=ROW_END-HEAD-9:
            raise WriterError("invalid chunk capacity")
        self.owner=owner
        self.ids=tuple(available_pages)
        if (len(set(self.ids))!=len(self.ids)
                or any(type(p) is not int or not 0<p<1<<32 for p in self.ids)):
            raise WriterError("invalid available page inventory")
        self.chunk_payload=chunk_payload
        self.kind=kind
        self.pos=0
        self.pages={}

    def mark(self):
        return self.pos

    def rollback(self, mark):
        for pn in self.ids[mark:self.pos]:
            self.pages.pop(pn,None)
        self.pos=mark

    def descriptor(self,payload, *, prefix_size=0):
        if not 0<len(payload)<=MAX_LONG or not 0<=prefix_size<=127:
            raise WriterError("invalid long value size or prefix")
        n=(len(payload)+self.chunk_payload-1)//self.chunk_payload
        ids=self.ids[self.pos:self.pos+n]
        if len(ids)!=n:
            raise WriterError("insufficient independently allocated long pages")
        staged={}
        for i,pn in enumerate(ids):
            body=payload[i*self.chunk_payload:(i+1)*self.chunk_payload]
            link=i+1<n
            row=row_bytes((uint(ids[i+1],4) if link else b"")+body,4 if link else 0)
            staged[pn]=encode_row_page(pn,self.owner,[row],kind=self.kind)
        self.pages.update(staged)
        self.pos+=n
        prefix=payload[:prefix_size]
        return bytes([0x80|len(prefix)])+prefix+b"\0"+struct.pack("<IIHH",len(payload),ids[0],0,0)


def encode_value(value,col, *, long_pool=None, spill_threshold=1024):
    domain=col["domain"]
    if domain in FIXED:
        if type(value) is not int:
            raise WriterError("integer value required")
        try:
            return value.to_bytes(FIXED[domain],"little",signed=domain in SIGNED)
        except OverflowError:
            raise WriterError("integer outside supported domain range") from None
    if domain in (4,5):
        if type(value) is not float or not math.isfinite(value):
            raise WriterError("finite float value required")
        fmt="<f" if domain==4 else "<d"
        try:
            raw=struct.pack(fmt,value)
        except OverflowError:
            raise WriterError("floating value outside domain range") from None
        if struct.unpack(fmt,raw)[0]!=value:
            raise WriterError("float would round in target domain")
        return raw
    if domain in NUMERIC:
        return encode_numeric(value)
    if domain in (6,13,14):
        return encode_temporal(value,domain)
    if domain not in TEXT|BINARY:
        raise WriterError("unsupported native row domain")
    payload=text_bytes(value) if domain in TEXT else value
    if not isinstance(payload,bytes):
        raise WriterError("binary value requires bytes")
    width=col["width"]
    if type(width) is not int or width<0 or len(payload)>width:
        raise WriterError("value exceeds declared width")
    if width<=255:
        return bytes([len(payload)])+payload
    if long_pool is not None and len(payload)>spill_threshold:
        return long_pool.descriptor(payload)
    if len(payload)<128:
        return bytes([len(payload)])+payload
    if len(payload)>65535:
        raise WriterError("inline payload exceeds two-byte length; allocate long pages")
    return b"\xff"+len(payload).to_bytes(2,"big")+payload


def encode_row(values,cols, *, long_pool=None,spill_threshold=1024):
    """Encode from typed values and catalog schema alone.

    An allocation is rolled back if any field or the final row is invalid.
    Unknown domains, precision loss and oversize records are refused.
    """
    cols=list(cols)
    names=[c["name"] for c in cols]
    if not cols or len(set(names))!=len(names) or set(values)!=set(names):
        raise WriterError("missing, duplicate or unexpected schema field")
    if type(spill_threshold) is not int or spill_threshold<0:
        raise WriterError("invalid spill threshold")
    nb=(sum(c["nullable"] for c in cols)+7)//8
    bitmap=bytearray(nb);body=bytearray();bit=0
    mark=long_pool.mark() if long_pool is not None else None
    try:
        for c in cols:
            v=values[c["name"]]
            if c["nullable"]:
                if v is not None:
                    bitmap[bit//8]|=128>>(bit%8)
                bit+=1
                if v is None:continue
            elif v is None:
                raise WriterError("NULL in nonnullable column")
            body.extend(encode_value(v,c,long_pool=long_pool,spill_threshold=spill_threshold))
        payload=bytes(bitmap)+body
        row=row_bytes(payload+bytes(max(0,6-len(payload))))
        if len(row)>ROW_END-HEAD-2:
            raise WriterError("encoded row does not fit a fresh page")
        return row
    except Exception:
        if long_pool is not None:
            long_pool.rollback(mark)
        raise


def regional_maps(page_count,free_pages,live_kinds, *, stride=4064,offset=20,
                  first=1,base_delta=0,lsb_first=True,extra_planes=((),())):
    """Build seven observed regional-map planes as fresh logical pages.

    Plane 0 is free membership and planes 1..4 are low-nibble row-kind
    thresholds. Plane 5/6 have no inferred semantics: caller-supplied raw
    membership is allowed for research, but a default zero is not an engine
    compatibility assertion. Plane 7 and physical encoding are not built.
    """
    if (type(page_count) is not int or page_count<2 or type(stride) is not int
            or stride<=0 or stride%8 or not 0<first<=stride or first>=page_count
            or offset<20 or offset%4 or offset+7*(stride//8)>3584
            or type(base_delta) is not int or type(lsb_first) is not bool
            or len(extra_planes)!=2):
        raise WriterError("unsupported regional-map geometry")
    anchors=tuple(range(first,page_count,stride));anchor_set=set(anchors)
    base=first+base_delta
    if base>1 or base+len(anchors)*stride<page_count:
        raise WriterError("regional maps do not cover file")
    free=set(free_pages)
    if free&anchor_set or free&set(live_kinds) or anchor_set&set(live_kinds):
        raise WriterError("overlapping free, allocated or map page claims")
    for kind in live_kinds.values():
        if type(kind) is not int or not 0<=kind<=255:
            raise WriterError("invalid row kind")
    planes=(free,)+tuple({pn for pn,k in live_kinds.items() if k&15<threshold}
                         for threshold in range(1,5))+tuple(set(x) for x in extra_planes)
    if any(type(pn) is not int or not 0<pn<page_count for plane in planes for pn in plane):
        raise WriterError("regional membership outside file")
    width=stride//8
    pages={}
    for pn in anchors:
        buf=bytearray(PAGE);buf[:4]=uint(pn,4);buf[16]=2;buf[0xff2]=9
        pages[pn]=buf
    for plane,items in enumerate(planes):
        for pn in items:
            region,bit=divmod(pn-base,stride)
            if not 0<=region<len(anchors):
                raise WriterError("membership has no owning region")
            i,bit=divmod(bit,8)
            pages[anchors[region]][offset+plane*width+i]|=1<<(bit if lsb_first else 7-bit)
    return {pn:bytes(raw) for pn,raw in pages.items()}
