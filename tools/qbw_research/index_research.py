"""Experimental logical SA11-like index pages, never a native QBW file.

Only the explicit-entry variant is generated. Index roots, allocation, native
collations, page flags, fences, duplicate runs and on-disk metadata are NOT
established. This module deliberately never patches a QBW.
"""
from __future__ import annotations
from dataclasses import dataclass
from datetime import datetime
from bisect import bisect_right

PAGE = 4096
START = 48
END = 4080
SENTINEL = b"\xe0"
EXPLICIT = 8
SIGNED = {1: 2, 2: 4, 20: 8}
# Domain 19 index width of 4 (distinct from row width of 1) is a hypothesis.
UNSIGNED = {19: 4, 21: 4, 22: 2, 23: 8, 24: 1}
EPOCH = datetime(1600, 2, 29)


class IndexError(ValueError):
    pass


def uint(value, width):
    if type(value) is not int or not 0 <= value < 1 << (8 * width):
        raise IndexError("unsigned value outside supported width")
    return value.to_bytes(width, "big")


def component(value, domain):
    """Conservative numeric/date keys; no guessed native text collation."""
    if domain not in SIGNED and domain not in UNSIGNED and domain not in (6, 13, 14):
        raise IndexError("unsupported index domain")
    if value is None:
        return b"\x40"
    if domain in SIGNED:
        w = SIGNED[domain]
        return b"\x60" + uint(value + (1 << (w * 8 - 1)), w) if type(value) is int else _bad_type()
    if domain in UNSIGNED:
        return b"\x60" + uint(value, UNSIGNED[domain])
    if not isinstance(value, str):
        raise IndexError("expected an ISO date or timestamp")
    try:
        t = datetime.fromisoformat(value)
    except ValueError:
        raise IndexError("invalid date or timestamp") from None
    if t.tzinfo is not None:
        raise IndexError("timezone-aware timestamp not supported")
    delta = t - EPOCH
    minute = delta.days * 1440 + delta.seconds // 60
    us = (delta.seconds % 60) * 1_000_000 + delta.microseconds
    if domain == 6:
        if t.hour or t.minute or t.second or t.microsecond:
            raise IndexError("date has non-midnight time")
        return b"\x60" + uint(minute, 4)
    return b"\x60" + uint(minute, 4) + uint(us, 4)


def _bad_type():
    raise IndexError("expected exact integer")


def rowid(page, slot):
    if type(page) is not int or page <= 0 or type(slot) is not int or slot < 0:
        raise IndexError("invalid row reference")
    return b"\x60" + uint(page, 4) + uint(slot * 2, 2)


def key_ref(key):
    if len(key) < 8 or key[-7] != 0x60 or key[-1] & 1:
        raise IndexError("invalid explicit rowid")
    page = int.from_bytes(key[-6:-2], "big")
    if page == 0:
        raise IndexError("zero row page")
    return page, int.from_bytes(key[-2:], "big") // 2


def make_key(values, domains, page, slot):
    if not domains or len(values) != len(domains):
        raise IndexError("missing or mismatched key columns")
    key = b"".join(component(v, d) for v, d in zip(values, domains, strict=True)) + rowid(page, slot)
    if len(key) > 255:
        raise IndexError("key exceeds conservative width")
    return key


@dataclass(frozen=True)
class Entry:
    flag: int
    key: bytes
    child: int | None = None


def lcp(a, b):
    i = 0
    while i < min(len(a), len(b)) and a[i] == b[i]:
        i += 1
    return i


def entry_bytes(entry, previous, internal):
    if type(entry.flag) is not int or not 0 <= entry.flag <= 255:
        raise IndexError("invalid entry flag")
    if not isinstance(entry.key, bytes) or not 1 <= len(entry.key) <= 255:
        raise IndexError("invalid key width")
    p = lcp(previous, entry.key)
    suffix = entry.key[p:]
    tail = b""
    if internal:
        if not entry.child:
            raise IndexError("missing child")
        tail = uint(entry.child, 4)[::-1]
    elif entry.child is not None:
        raise IndexError("leaf has child")
    return bytes((entry.flag, p, len(suffix))) + suffix + tail


def pack_page(page, owner, index, entries, *, internal):
    if page <= 0 or owner <= 0 or index < 0:
        raise IndexError("invalid page metadata")
    buf = bytearray(PAGE)
    buf[:4] = uint(page, 4)[::-1]
    buf[16], buf[17] = 5, 0  # logical index marker, unknown kind not guessed
    buf[24:28] = uint(owner, 4)[::-1]
    buf[28:32] = uint(index, 4)[::-1]
    pos, prev = START, b""
    for e in entries:
        data = entry_bytes(e, prev, internal)
        if pos + len(data) > END:
            raise IndexError("index page overflow")
        buf[pos:pos+len(data)] = data
        pos += len(data)
        prev = e.key
    buf[20:22] = uint(pos - START, 2)[::-1]
    buf[22:24] = uint(len(entries), 2)[::-1]  # generated count, observed native leaf count is unresolved
    buf[0xFF2] = 1
    return bytes(buf)


def parse_page(raw, *, internal, expected_page=None):
    """Strict parser of the supported generated variant; reject ambiguous bounds."""
    if len(raw) != PAGE or raw[16] != 5 or raw[0xFF2] & 0xBF != 1:
        raise IndexError("not a logical index page")
    page = int.from_bytes(raw[:4], "little")
    if not page or expected_page is not None and page != expected_page:
        raise IndexError("page identity mismatch")
    end = START + int.from_bytes(raw[20:22], "little")
    if end > END:
        raise IndexError("entry area crosses trailer")
    count = int.from_bytes(raw[22:24], "little")
    pos, previous, entries = START, b"", []
    while pos < end:
        if pos + 3 > end:
            raise IndexError("truncated entry")
        flag, prefix, suffix = raw[pos:pos+3]
        pos += 3
        total = suffix + (4 if internal else 0)
        if prefix > len(previous) or pos + total > end:
            raise IndexError("invalid prefix or truncated suffix/child")
        key = previous[:prefix] + raw[pos:pos+suffix]
        pos += suffix
        if not 1 <= len(key) <= 255 or lcp(previous, key) != prefix:
            raise IndexError("noncanonical key")
        child = None
        if internal:
            child = int.from_bytes(raw[pos:pos+4], "little")
            pos += 4
            if child == 0:
                raise IndexError("zero child")
        entries.append(Entry(flag, key, child))
        previous = key
    if pos != end or len(entries) != count:
        raise IndexError("entry count/area mismatch")
    return entries


@dataclass(frozen=True)
class Tree:
    owner: int
    index: int
    root: int
    pages: dict[int, tuple[bool, bytes]]


def separator(left, right):
    """Research routing bound, not proof of native separator bytes."""
    if not left < right:
        raise IndexError("overlapping children")
    for n in range(1, len(right) + 1):
        if left < right[:n]:
            return right[:n]
    raise IndexError("cannot separate children")


def build_tree(keys, owner, index, first_page, *, capacity=END-START):
    """Build explicit sorted leaves and upper-bound internal nodes.

    Page ids are assigned afresh in the *research tree*, not allocated inside
    any native file. Capacity override exists to test multi-level splits.
    """
    if type(capacity) is not int or not 32 <= capacity <= END-START:
        raise IndexError("invalid page capacity")
    keys = sorted(keys)
    if any(not isinstance(k, bytes) or k[:1] not in (b"\x40", b"\x60") for k in keys):
        raise IndexError("invalid leaf key")
    refs = [key_ref(k) for k in keys]
    if len(set(refs)) != len(refs):
        raise IndexError("duplicate referenced row")
    pages = {}
    next_page = first_page

    def emit(entries, internal):
        nonlocal next_page
        pn = next_page
        next_page += 1
        pages[pn] = (internal, pack_page(pn, owner, index, entries, internal=internal))
        return pn

    leaves, batch, used, prev = [], [], 0, b""
    for k in keys:
        e = Entry(EXPLICIT, k)
        n = len(entry_bytes(e, prev, False))
        if used + n > capacity and batch:
            pn = emit(batch, False)
            leaves.append((pn, batch[0].key, batch[-1].key))
            batch, used, prev = [], 0, b""
            n = len(entry_bytes(e, prev, False))
        if n > capacity:
            raise IndexError("leaf key cannot fit")
        batch.append(e)
        used += n
        prev = k
    if not keys:
        return Tree(owner, index, emit([], False), pages)
    leaves.append((emit(batch, False), batch[0].key, batch[-1].key))

    level = leaves
    while len(level) > 1:
        groups, start = [], 0
        while start < len(level):
            # A final sentinel has no native compatibility implication.
            entries, prev, used, i = [], b"", 0, start
            while i + 1 < len(level):
                pn, lo, hi = level[i]
                e = Entry(EXPLICIT, separator(hi, level[i+1][1]), pn)
                item = len(entry_bytes(e, prev, True))
                sentinel_bytes = len(entry_bytes(Entry(EXPLICIT, SENTINEL, level[i+1][0]), e.key, True))
                if used + item + sentinel_bytes > capacity:
                    break
                entries.append(e)
                used += item
                prev = e.key
                i += 1
            end = Entry(EXPLICIT, SENTINEL, level[i][0])
            if used + len(entry_bytes(end, prev, True)) > capacity:
                raise IndexError("internal key cannot fit")
            entries.append(end)
            pn = emit(entries, True)
            groups.append((pn, level[start][1], level[i][2]))
            start = i + 1
        if len(groups) >= len(level):
            raise IndexError("internal nodes cannot reduce level")
        level = groups
    return Tree(owner, index, level[0][0], pages)


def validate_tree(tree, expected_keys):
    """Independently parse every page and prove routing, coverage and leaf depth."""
    seen, refs, actual, depths = set(), set(), [], set()

    def node(pn, depth):
        if pn in seen or pn not in tree.pages:
            raise IndexError("cycle, shared or missing page")
        if depth > 64:
            raise IndexError("tree depth limit")
        seen.add(pn)
        internal, raw = tree.pages[pn]
        if int.from_bytes(raw[24:28], "little") != tree.owner or int.from_bytes(raw[28:32], "little") != tree.index:
            raise IndexError("owner/index mismatch")
        es = parse_page(raw, internal=internal, expected_page=pn)
        if any(e.flag != EXPLICIT for e in es):
            raise IndexError("unsupported flag")
        if not internal:
            depths.add(depth)
            ks = [e.key for e in es]
            if ks != sorted(set(ks)) or not ks and pn != tree.root:
                raise IndexError("unsorted/duplicate/empty leaf")
            for k in ks:
                rid = key_ref(k)
                if rid in refs:
                    raise IndexError("row referenced more than once")
                refs.add(rid)
            actual.extend(ks)
            return (ks[0], ks[-1]) if ks else (None, None)
        if not es or es[-1].key != SENTINEL or SENTINEL in [e.key for e in es[:-1]]:
            raise IndexError("missing or misplaced sentinel")
        bounds = [node(e.child, depth + 1) for e in es]
        for i in range(len(es)-1):
            if not bounds[i][1] < es[i].key <= bounds[i+1][0]:
                raise IndexError("invalid routing separator")
        return bounds[0][0], bounds[-1][1]

    node(tree.root, 0)
    if seen != set(tree.pages) or len(depths) != 1 or actual != sorted(expected_keys):
        raise IndexError("unreachable pages, uneven depth or missing/extra keys")
    return {"index_pages": len(seen), "leaf_keys": len(actual), "depth": next(iter(depths))}


def lookup(tree, key):
    pn = tree.root
    for _ in range(65):
        internal, raw = tree.pages[pn]
        es = parse_page(raw, internal=internal, expected_page=pn)
        if not internal:
            return key in [e.key for e in es]
        pn = es[bisect_right([e.key for e in es[:-1]], key)].child
    raise IndexError("lookup depth exceeded")
