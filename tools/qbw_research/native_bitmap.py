"""Observed SA11 sparse allocation/long-value bitmap codec.

A little-endian u32 bit capacity precedes a sequence of u32 run controls.
The high 25 bits give the number of repeated words; bit 6 selects
all-ones (set) instead of zero (clear); the low six bits give the number
of following literal little-endian u32 words. Bit 0 is
the least significant bit. A complete stream spans ceil(capacity/32)
words. This is not a decoder for the database-wide free-page map.
"""
from dataclasses import dataclass
import struct


class BitmapError(ValueError):
    pass


@dataclass(frozen=True)
class Bitmap:
    capacity: int
    pages: frozenset[int]


MAX_BITS = 64 * 1024 * 1024
MAX_SET_BITS = 1_000_000


def decode_bitmap(raw, *, max_bits=MAX_BITS, max_set_bits=MAX_SET_BITS):
    if len(raw) < 4 or len(raw) % 4:
        raise BitmapError("invalid byte length")
    capacity = int.from_bytes(raw[:4], "little")
    if capacity > max_bits:
        raise BitmapError("bitmap capacity exceeds bound")
    words = (capacity + 31) // 32
    offset, pos = 4, 0
    pages = set()
    while offset < len(raw):
        if pos >= words:
            raise BitmapError("trailing run")
        control = int.from_bytes(raw[offset:offset+4], "little")
        offset += 4
        skip, count = control >> 7, control & 63
        fill = bool(control & 64)
        if not skip and not count:
            raise BitmapError("empty run")
        if pos + skip + count > words or offset + count * 4 > len(raw):
            raise BitmapError("run exceeds span or input")
        if fill:
            start, end = pos*32, (pos+skip)*32
            if end > capacity or len(pages)+end-start > max_set_bits:
                raise BitmapError("dense run exceeds capacity or set-bit limit")
            pages.update(range(start,end))
        pos += skip
        for _ in range(count):
            mask = int.from_bytes(raw[offset:offset+4], "little")
            offset += 4
            if len(pages)+mask.bit_count()>max_set_bits:
                raise BitmapError("set-bit limit")
            while mask:
                bit = (mask & -mask).bit_length() - 1
                pn = pos * 32 + bit
                if pn >= capacity:
                    raise BitmapError("bit outside capacity")
                pages.add(pn)
                mask &= mask - 1
            pos += 1
    if pos != words:
        raise BitmapError("incomplete bitmap span")
    return Bitmap(capacity, frozenset(pages))


def encode_bitmap(bitmap, *, max_bits=MAX_BITS, max_set_bits=MAX_SET_BITS):
    """Canonical sparse encoding, for research fixtures, not native file writing."""
    cap = bitmap.capacity
    if type(cap) is not int or not 0 <= cap <= max_bits:
        raise BitmapError("invalid capacity")
    if len(bitmap.pages)>max_set_bits:
        raise BitmapError("set-bit limit")
    masks = {}
    for pn in bitmap.pages:
        if type(pn) is not int or not 0 <= pn < cap:
            raise BitmapError("page outside capacity")
        word, bit = divmod(pn, 32)
        masks[word] = masks.get(word, 0) | (1 << bit)
    keys = sorted(masks)
    out = bytearray(struct.pack("<I", cap))
    pos = i = 0
    while i < len(keys):
        start = keys[i]
        j = i + 1
        while j < len(keys) and j - i < 63 and keys[j] == keys[j-1] + 1:
            j += 1
        out.extend(struct.pack("<I", ((start - pos) << 7) | (j-i)))
        for k in keys[i:j]:
            out.extend(struct.pack("<I", masks[k]))
        pos = keys[j-1] + 1
        i = j
    words = (cap + 31)//32
    if pos < words:
        out.extend(struct.pack("<I", (words-pos)<<7))
    return bytes(out)

def decode_bitmap_prefix(raw, *, max_bits=MAX_BITS):
    """Decode one sparse stream followed by unrelated page payload."""
    if len(raw)<4:
        raise BitmapError("short capacity")
    capacity=int.from_bytes(raw[:4],"little")
    if capacity>max_bits:
        raise BitmapError("bitmap capacity exceeds bound")
    words=(capacity+31)//32
    pos,offset=0,4
    while pos<words:
        if offset+4>len(raw):
            raise BitmapError("truncated prefix")
        control=int.from_bytes(raw[offset:offset+4],"little")
        skip,count=control>>7,control&63
        if not skip and not count or pos+skip+count>words:
            raise BitmapError("invalid prefix run")
        offset+=4+4*count
        if offset>len(raw):
            raise BitmapError("truncated literals")
        pos+=skip+count
    return decode_bitmap(raw[:offset],max_bits=max_bits),offset
