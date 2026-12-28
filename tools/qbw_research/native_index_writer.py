"""Allocate, serialize and validate fresh SA11-style index pages.

The supplied writer research (roundtrip_report.md, section 6) documents
marker 5, the threshold bytes at +36, prefix coding, run endpoints, fences
and a separator rule. We write one canonical new-tree policy. Unknown
engine flags and row-id low bits are zero, the generated leaf header count
is the expanded real row count, and there is no stale page history. These
choices still require engine testing. Depth counts levels and the catalog
key-value count excludes the row ID, per the SQL Anywhere 11 SYSPHYSIDX view.

SQL Anywhere 11 SYSIDXCOL documents per-column A/D ordering. Neither that
view nor the supplied idx_keys.py establishes descending physical bytes.
For generated trees only, complement a descending component in full. Each
ascending component is prefix-free for its declared domain, so reversing
each byte reverses comparison, including NULL placement and text prefixes.
The ascending row-ID suffix remains an independent tie-breaker.
"""
from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date, datetime, timedelta
import re
from itertools import islice
from struct import pack, pack_into, unpack_from

import index_research as codec

PAGE = codec.PAGE
START = codec.START
END = codec.END
CAPACITY = END - START
SENTINEL = codec.SENTINEL
EXPLICIT = codec.EXPLICIT
FENCE, OPEN, CLOSE = 0x80, EXPLICIT | 2, EXPLICIT | 1
# Observed on the 4 KiB index headers described in the supplied research.
# The engine interpretation of the pair is not yet established.
THRESHOLDS = bytes.fromhex("cc 0e cc 0f")
TEXT = frozenset((7, 8, 9, 10))
SUPPORTED = set(codec.SIGNED) | set(codec.UNSIGNED) | {6, 13, 14} | TEXT
_REVERSE_BYTES = bytes(range(255, -1, -1))
MAX_SLOTS = (4092 - 28) // 2
MAX_DEPTH = 64
Entry = codec.Entry


class IndexWriteError(ValueError):
    pass


@dataclass(frozen=True)
class PhysicalIndex:
    owner: int
    index: int
    root: int
    depth: int
    leaf_page_count: int
    key_value_count: int
    row_count: int
    pages: dict[int, bytes]
    internal: frozenset[int]


@dataclass(frozen=True)
class _Node:
    entries: tuple[Entry, ...]
    lo: bytes
    hi: bytes
    internal: bool


def _number(value, *, zero=False):
    minimum = 0 if zero else 1
    if type(value) is not int or not minimum <= value <= 0xFFFFFFFF:
        raise IndexWriteError("invalid index, owner or page number")
    return value


def _check_schema(domains, collations):
    domains = tuple(domains)
    if not domains or len(domains) > 248 or any(type(d) is not int or d not in SUPPORTED for d in domains):
        raise IndexWriteError("missing or unsupported key domains")
    maps = {} if collations is None else collations
    if not isinstance(maps, Mapping) or any(type(k) is not int for k in maps):
        raise IndexWriteError("invalid column collation mapping")
    if set(maps) != {i for i, d in enumerate(domains) if d in TEXT}:
        raise IndexWriteError("one explicit weight table required for each text component")
    for mapping in maps.values():
        if (not isinstance(mapping, Mapping) or not mapping
                or any(type(c) is not str or len(c) != 1 or type(w) is not int or
                       not 1 <= w <= 255 for c, w in mapping.items())):
            raise IndexWriteError("text weights must be nonzero bytes")
    return domains, maps


def _key_part(v, d, weights):
    if d in TEXT:
        if v is None:
            return b"\x40"
        if type(v) is not str or len(v) > 246 or any(c not in weights for c in v):
            raise IndexWriteError("invalid text, key too long or missing collation weight")
        return b"\x60" + bytes(weights[c] for c in v) + b"\0"
    if d == 19 and v is not None and (type(v) is not int or not 0 <= v <= 255):
        raise IndexWriteError("tinyint key value outside row domain")
    if d == 24 and v is not None and (type(v) is not int or v not in (0, 1)):
        raise IndexWriteError("invalid bit key")
    if d in (6, 13, 14) and v is not None:
        v = _temporal(v, d).isoformat()
    return codec.component(v, d)


def _temporal(value, domain):
    if isinstance(value, str):
        # datetime.fromisoformat silently truncates sub-microsecond precision.
        if re.search(r"[.,]\d{7}", value):
            raise IndexWriteError("excess temporal key precision")
        value = datetime.fromisoformat(value)
    elif isinstance(value, date) and not isinstance(value, datetime):
        value = datetime.combine(value, datetime.min.time())
    if not isinstance(value, datetime) or value.tzinfo is not None:
        raise IndexWriteError("expected naive temporal key")
    if domain == 6 and value.time() != datetime.min.time():
        raise IndexWriteError("non-midnight date key")
    return value


def _inventory(rows, domains, maps, directions):
    """Sort typed rows independently of component encoding and compression."""
    expected = []
    refs = set()
    for pn, slot, values in rows:
        ref = (_number(pn), slot)
        if type(slot) is not int or not 0 <= slot < MAX_SLOTS or ref in refs:
            raise IndexWriteError("invalid or repeated row reference")
        refs.add(ref)
        parts = []
        for i, (value, domain) in enumerate(zip(values, domains, strict=True)):
            if value is None:
                parts.append((False, None))
                continue
            if domain in TEXT:
                if type(value) is not str or len(value) > 246:
                    raise IndexWriteError("invalid text value")
                try:
                    value = bytes(maps[i][c] for c in value)
                except KeyError:
                    raise IndexWriteError("missing collation weight") from None
            elif domain in (6, 13, 14):
                value = _temporal(value, domain)
            elif type(value) is not int:
                raise IndexWriteError("expected integer key")
            parts.append((True, value))
        expected.append((tuple(parts), ref))
    if any(directions):
        # Stable least-significant-first sorts preserve ascending row IDs
        # for equal keys independently of how key bytes are complemented.
        expected.sort(key=lambda item: item[1])
        for i in reversed(range(len(domains))):
            expected.sort(key=lambda item, i=i: item[0][i], reverse=directions[i])
    else:
        expected.sort()
    return expected, {pn for pn, _ in refs}


def _read_key(key, domains, directions):
    """Inverse of the generated research profile, independent of codec.component."""
    payload = key[:-7]
    if len(key) < 8 or key[-7] != 0x60:
        raise IndexWriteError("missing row reference")
    pn, word = unpack_from(">IH", key, len(key)-6)
    if not pn or word % 2 or word // 2 >= MAX_SLOTS:
        raise IndexWriteError("invalid row reference")
    parts = []
    pos = 0

    def take(width):
        nonlocal pos
        if pos + width > len(payload):
            raise IndexWriteError("truncated index component")
        pos += width
        raw = int.from_bytes(payload[pos-width:pos], "big")
        return raw ^ ((1 << (8*width))-1) if descending else raw

    for domain, descending in zip(domains, directions, strict=True):
        marker = take(1)
        if marker == 0x40:
            parts.append((False, None))
            continue
        if marker != 0x60:
            raise IndexWriteError("invalid component marker")
        if domain in TEXT:
            end = payload.find(b"\xff" if descending else b"\0", pos)
            if end < 0:
                raise IndexWriteError("unterminated weight string")
            value = payload[pos:end]
            if descending:
                value = bytes(255-x for x in value)
            pos = end + 1
        elif domain in (6, 13, 14):
            minutes = take(4)
            micros = 0 if domain == 6 else take(4)
            if micros >= 60_000_000 or domain == 6 and minutes % 1440:
                raise IndexWriteError("invalid temporal key")
            try:
                value = datetime(1600, 2, 29) + timedelta(minutes=minutes, microseconds=micros)
            except OverflowError:
                raise IndexWriteError("temporal key exceeds datetime range") from None
        else:
            # Width 4 for tinyint is specific to this provisional index profile.
            width = {1:2, 2:4, 19:4, 20:8, 21:4, 22:2, 23:8, 24:1}[domain]
            value = take(width)
            if domain in (1, 2, 20):
                value -= 1 << (8*width-1)
            if domain == 19 and value > 255 or domain == 24 and value > 1:
                raise IndexWriteError("key outside row domain")
        parts.append((True, value))
    if pos != len(payload):
        raise IndexWriteError("extra index component bytes")
    return tuple(parts), (pn, word // 2)


def _directions(domains, descending):
    if not isinstance(descending, tuple) or (descending and len(descending) != len(domains)) or any(
            type(direction) is not bool for direction in descending):
        raise IndexWriteError("descending must be empty or contain one boolean per key column")
    return descending or (False,) * len(domains)


def _keys(rows, domains, collations, unique, descending):
    domains, maps = _check_schema(domains, collations)
    if type(unique) is not bool:
        raise IndexWriteError("unique must be boolean")
    directions = _directions(domains, descending)
    refs = set()
    keys = []
    for pn, slot, values in rows:
        _number(pn)
        if type(slot) is not int or not 0 <= slot < MAX_SLOTS:
            raise IndexWriteError("invalid row slot")
        if (pn, slot) in refs:
            raise IndexWriteError("repeated row reference")
        refs.add((pn, slot))
        parts = bytearray()
        for i, (v, dom) in enumerate(zip(values, domains, strict=True)):
            part = _key_part(v, dom, maps.get(i))
            parts.extend(part.translate(_REVERSE_BYTES) if directions[i] else part)
            if len(parts) > 248:
                raise IndexWriteError("index key too wide")
        keys.append(bytes(parts) + codec.rowid(pn, slot))
    keys.sort()
    distinct = sum(i == 0 or key[:-7] != keys[i-1][:-7] for i, key in enumerate(keys))
    if unique and distinct != len(keys):
        raise IndexWriteError("duplicate key in unique index")
    return keys, distinct, {pn for pn, _ in refs}


def separator(left, right):
    """Choose the first incremented left prefix strictly below the right.

    With a complete composite key and the even slot suffix there is normally
    a gap. When there isn't one, use a proper bound or refuse the split.
    """
    if left >= right:
        raise IndexWriteError("overlapping adjacent subtrees")
    for j in range(codec.lcp(left, right), len(left)):
        if left[j] != 255:
            bound = left[:j] + bytes((left[j] + 1,))
            if bound < right[:j+1]:
                return bound
    if len(left) < 255 and left + b"\0" < right:
        return left + b"\0"
    raise IndexWriteError("no representable strict separator")


def _segments(keys, compress):
    """Coalesce only runs whose interior keys are exactly reconstructible."""
    i = 0
    while i < len(keys):
        j = i + 1
        if compress:
            # Identical value and row-page bytes, adjacent even slot words.
            while (j < len(keys) and keys[j][:-2] == keys[i][:-2]
                   and int.from_bytes(keys[j][-2:], "big") ==
                   int.from_bytes(keys[j-1][-2:], "big") + 2):
                j += 1
        if j-i >= 3:
            yield (Entry(OPEN, keys[i]), Entry(CLOSE, keys[j-1]))
        else:
            for key in keys[i:j]:
                yield (Entry(EXPLICIT, key),)
        i = j


def _leaves(keys, capacity, compress):
    if not keys:
        yield _Node((Entry(FENCE, SENTINEL),), b"", b"", False)
        return
    chunks = list(_segments(keys, compress))
    start = 0
    low = None
    while start < len(chunks):
        entries = [] if low is None else [Entry(FENCE, low)]
        used = 0 if low is None else len(low) + 3
        previous = low or b""
        expanded = 0
        for i in range(start, len(chunks)):
            segment = chunks[i]
            rows = 1
            if len(segment) == 2:
                rows += codec.key_ref(segment[1].key)[1] - codec.key_ref(segment[0].key)[1]
            # A full leaf of long runs can exhaust its 16-bit row count
            # well before the encoded entry bytes reach the page limit.
            if expanded + rows > 0xFFFF:
                break
            extra = 0
            for e in segment:
                extra += len(codec.entry_bytes(e, previous, False))
                previous = e.key
            high = (separator(previous, chunks[i+1][0].key)
                    if i+1 < len(chunks) else SENTINEL)
            if used + extra + len(codec.entry_bytes(Entry(FENCE, high), previous, False)) > capacity:
                break
            entries.extend(segment)
            expanded += rows
            used += extra
            chosen = high
            end = i+1
        if len(entries) == int(low is not None):
            raise IndexWriteError("key and required fence entries exceed leaf capacity")
        entries.append(Entry(FENCE, chosen))
        yield _Node(tuple(entries), chunks[start][0].key, chunks[end-1][-1].key, False)
        start = end
        low = chosen


def _parents(nodes, level, capacity):
    start = 0
    while start < len(level):
        previous, used, entries = b"", 0, []
        i = start
        while i+1 < len(level):
            left, right = level[i], level[i+1]
            key = separator(nodes[left].hi, nodes[right].lo)
            e = Entry(EXPLICIT, key, left)
            size = len(codec.entry_bytes(e, previous, True))
            # The terminal bound never shares a prefix with a user key.
            if used + size + 8 > capacity:
                break
            entries.append(e)
            previous = key
            used += size
            i += 1
        entries.append(Entry(EXPLICIT, SENTINEL, level[i]))
        yield _Node(tuple(entries), nodes[level[start]].lo, nodes[level[i]].hi, True)
        start = i+1


def _expanded(entries):
    """Yield real keys after validating every duplicate-run endpoint."""
    it = iter(entries)
    for e in it:
        if e.flag == EXPLICIT:
            if codec.key_ref(e.key)[1] >= MAX_SLOTS:
                raise IndexWriteError("invalid row slot")
            yield e.key
        elif e.flag == OPEN:
            end = next(it, None)
            if end is None or end.flag != CLOSE or end.key[:-2] != e.key[:-2]:
                raise IndexWriteError("invalid duplicate run endpoints")
            page, a = codec.key_ref(e.key)
            other, b = codec.key_ref(end.key)
            if page != other or b >= MAX_SLOTS or b-a < 2:
                raise IndexWriteError("invalid duplicate run bounds")
            for slot in range(a, b+1):
                yield e.key[:-2] + pack(">H", slot * 2)
        else:
            raise IndexWriteError("unsupported leaf flag or misplaced fence")


def _serialize(node, page, owner, index, mapping):
    entries = node.entries
    if node.internal:
        entries = tuple(Entry(e.flag, e.key, mapping[e.child]) for e in entries)
    raw = bytearray(codec.pack_page(page, owner, index, entries, internal=node.internal))
    raw[36:40] = THRESHOLDS
    if not node.internal:
        count = sum(1 for _ in _expanded(e for e in entries if e.flag != FENCE))
        if count > 65535:
            raise IndexWriteError("expanded leaf count overflows header")
        pack_into("<H", raw, 22, count)
    return bytes(raw)


def build_index(owner, index, domains, rows, allocate, *, capacity=CAPACITY, unique=False,
                reserved=(), collations=None, compress_duplicates=True, descending=()):
    """Build an index from (physical row page, slot, key values).

    Supply one descending boolean per key column, or () for all ascending.
    The generated convention sorts NULL first for ASC and last for DESC.

    Allocate a whole tree in a single callback. The allocator must supply
    exactly that many fresh page IDs, including the root. Pass reserved map,
    row and metadata pages to prevent cross-allocation. Row IDs are always
    excluded even if the caller does not specify the reserved inventory.
    """
    _number(owner)
    _number(index, zero=True)
    if type(compress_duplicates) is not bool:
        raise IndexWriteError("compress_duplicates must be boolean")
    if type(capacity) is not int or not 32 <= capacity <= CAPACITY:
        raise IndexWriteError("invalid entry area capacity")
    keys, distinct, row_pages = _keys(rows, domains, collations, unique, descending)
    nodes = {i: p for i, p in enumerate(_leaves(keys, capacity, compress_duplicates), 1)}
    leaves = len(nodes)
    level = list(nodes)
    depth = 1
    while len(level) > 1:
        parents = list(_parents(nodes, level, capacity))
        if len(parents) >= len(level) or depth >= MAX_DEPTH:
            raise IndexWriteError("cannot reduce index level")
        level = []
        for parent in parents:
            local_id = len(nodes) + 1
            nodes[local_id] = parent
            level.append(local_id)
        depth += 1
    blocked = set(reserved) | row_pages
    ids = list(islice(allocate(len(nodes)), len(nodes)+1))
    if len(ids) != len(nodes) or len({_number(p) for p in ids}) != len(ids) or blocked.intersection(ids):
        raise IndexWriteError("allocator returned missing, excess, repeated or occupied page")
    mapping = dict(zip(nodes, ids, strict=True))
    pages = {mapping[i]: _serialize(node, mapping[i], owner, index, mapping)
             for i, node in nodes.items()}
    internal = frozenset(mapping[i] for i, node in nodes.items() if node.internal)
    return PhysicalIndex(owner, index, mapping[level[0]], depth, leaves, distinct, len(keys), pages, internal)


def _header(raw, pn):
    if len(raw) != PAGE or raw[16] != 5 or (raw[0xff2] & 0xbf) not in (1, 3):
        raise IndexWriteError("invalid physical index marker or trailer")
    if int.from_bytes(raw[:4], "little") != _number(pn):
        raise IndexWriteError("index page number mismatch")
    used, count, owner, index = unpack_from("<HHII", raw, 20)
    if not owner or used > CAPACITY or raw[36:40] != THRESHOLDS:
        raise IndexWriteError("invalid index header geometry")
    return used, count, owner, index


def parse_page(raw, pn, *, internal):
    """Strict parser for this writer's canonical logical page variant."""
    if type(internal) is not bool:
        raise IndexWriteError("invalid page level")
    used, count, _, _ = _header(raw, pn)
    if raw[0xff2] != 1:
        raise IndexWriteError("unexpected generated index trailer")
    # A newly emitted page must contain no historical bytes.
    if (any(raw[4:16]) or any(raw[17:20]) or any(raw[32:36]) or any(raw[40:START])
            or any(raw[START+used:END]) or any(raw[END:END+2]) or any(raw[END+3:])):
        raise IndexWriteError("unexpected bytes in a reserved field or index tail")
    entries, previous, pos, end = [], b"", START, START + used
    while pos < end:
        if pos + 3 > end:
            raise IndexWriteError("truncated prefix header")
        flag, prefix, suffix = raw[pos:pos+3]
        pos += 3
        if prefix > len(previous) or pos + suffix + 4*internal > end:
            raise IndexWriteError("invalid suffix extent or prefix length")
        key = previous[:prefix] + bytes(raw[pos:pos+suffix])
        if not key or len(key) > 255 or codec.lcp(previous, key) != prefix or previous >= key:
            raise IndexWriteError("noncanonical compressed key")
        pos += suffix
        child = None
        if internal:
            child = _number(int.from_bytes(raw[pos:pos+4], "little"))
            pos += 4
            if flag != EXPLICIT:
                raise IndexWriteError("unsupported internal entry")
        entries.append(Entry(flag, key, child))
        previous = key
    if not entries or (internal and entries[-1].key != SENTINEL):
        raise IndexWriteError("empty page or missing terminal sentinel")
    if internal:
        if len(entries) != count or any(e.key == SENTINEL for e in entries[:-1]):
            raise IndexWriteError("invalid internal entry count or sentinel")
    else:
        if entries[-1].flag != FENCE:
            raise IndexWriteError("missing upper fence")
        body = entries[int(entries[0].flag == FENCE):-1]
        if not body and (len(entries) != 1 or entries[0].key != SENTINEL):
            raise IndexWriteError("invalid empty leaf")
        if sum(1 for _ in _expanded(body)) != count:
            raise IndexWriteError("invalid expanded leaf count")
    return tuple(entries)


def validate_index(pages, owner, index, root, depth, domains, rows, *, unique=False,
                   collations=None, reserved=(), descending=()):
    """Traverse bytes from the catalog root and verify all reachability.

    No grouping, level or leaf metadata from the in-memory builder is used.
    Leaf row IDs must match the caller's complete independent row inventory.
    """
    _number(owner)
    _number(index, zero=True)
    _number(root)
    if type(depth) is not int or not 1 <= depth <= MAX_DEPTH:
        raise IndexWriteError("invalid catalog index depth")
    domains, maps = _check_schema(domains, collations)
    if type(unique) is not bool:
        raise IndexWriteError("unique must be boolean")
    directions = _directions(domains, descending)
    expected, row_pages = _inventory(rows, domains, maps, directions)
    distinct = sum(i == 0 or row[0] != expected[i-1][0] for i, row in enumerate(expected))
    if unique and distinct != len(expected):
        raise IndexWriteError("duplicate key in unique index")
    if set(pages) & (row_pages | set(reserved)):
        raise IndexWriteError("index overlaps data or reserved pages")
    visited = set()
    actual_count = leaf_count = 0

    def visit(pn, level, low, high):
        nonlocal actual_count, leaf_count
        if pn in visited or pn not in pages:
            raise IndexWriteError("missing, shared or cyclic child page")
        visited.add(pn)
        raw = pages[pn]
        if _header(raw, pn)[2:] != (owner, index):
            raise IndexWriteError("index ownership or physical index ID mismatch")
        entries = parse_page(raw, pn, internal=level > 1)
        if level == 1:
            leaf_count += 1
            if low is not None and entries[0] != Entry(FENCE, low):
                raise IndexWriteError("lower fence disagrees with ancestor")
            if entries[-1] != Entry(FENCE, high):
                raise IndexWriteError("upper fence disagrees with ancestor")
            first = last = None
            for k in _expanded(entries[int(low is not None):-1]):
                if actual_count >= len(expected) or _read_key(k, domains, directions) != expected[actual_count]:
                    raise IndexWriteError("unexpected key, row ID, duplicate or key order")
                if not (low is None or low < k) or not k < high:
                    raise IndexWriteError("key outside subtree bounds")
                if first is None:
                    first = k
                last = k
                actual_count += 1
            if first is None and pn != root:
                raise IndexWriteError("empty non-root leaf")
            return first, last
        if pn == root and len(entries) < 2:
            raise IndexWriteError("redundant root level")
        previous = None
        for i, e in enumerate(entries):
            bound = high if e.key == SENTINEL else e.key
            if (low is not None and bound <= low) or bound > high:
                raise IndexWriteError("invalid child bounds")
            lo, hi = visit(e.child, level-1, low, bound)
            if i and separator(previous, lo) != low:
                raise IndexWriteError("noncanonical routing separator")
            if i == 0:
                first = lo
            previous = hi
            low = bound
        return first, previous

    visit(root, depth, None, SENTINEL)
    if visited != set(pages) or actual_count != len(expected):
        raise IndexWriteError("unreachable index pages or missing rows")
    return {"index_pages": len(visited), "leaf_page_count": leaf_count, "depth": depth,
            "key_value_count": distinct, "row_count": actual_count}


def _anchor(sec, pn):
    key = pn.to_bytes(4, "little")
    ring = sec + sec[:40]
    hits = []
    j = ring.find(key)
    while 0 <= j < 512:
        if ring[j+16] == 5 and any(ring[j+24:j+28]):
            hits.append(j)
        j = ring.find(key, j+1)
    if len(hits) > 1:
        hits = [j for j in hits if ring[j+36:j+40] == THRESHOLDS]
    if len(hits) != 1:
        raise IndexWriteError("missing or ambiguous index-page anchor")
    return hits[0]


def encode_page(logical, params, pn=None):
    """Encode one new page with a caller-supplied research fixture profile."""
    from qbsynth.qbw import layers
    if pn is None:
        pn = int.from_bytes(logical[:4], "little")
    _header(logical, pn)
    profile = params.profile
    c = [logical[i*512:(i+1)*512] for i in range(7)]
    for attempt in range(128):
        r0 = params.r0(pn, attempt)
        r7 = profile.rotation(r0, 7, pn)
        if (496-r7) % 512 > 480:
            continue
        sectors = [layers._rot_right(v, profile.rotation(r0, i, pn)) for i,v in enumerate(c)]
        try:
            _anchor(sectors[0], pn)
        except IndexWriteError:
            continue
        last = layers._unplace7(logical[3584:END], logical[END:], r7)
        d = params.d(pn)
        packed = bytes((x + d*y) & 255 for x,y in zip(last, params.c7(r7), strict=True))
        raw = layers._fill(b"".join(sectors) + packed + logical[END:], pn, params, 1)
        if decode_page(raw, pn, params) == logical:
            return raw
    raise IndexWriteError("no valid, unambiguous index rotation")


def decode_page(raw, pn, params):
    """Recover one generated index page from its complete physical encoding."""
    from qbsynth.qbw import layers
    if len(raw) != PAGE:
        raise IndexWriteError("short index page")
    filled = layers._fill(raw, _number(pn), params, -1)
    r0 = _anchor(filled[:512], pn)
    rotations = [params.profile.rotation(r0, i, pn) for i in range(8)]
    r7 = rotations[7]
    if (496-r7) % 512 > 480:
        raise IndexWriteError("unsupported sector-seven placement")
    d = params.d(pn)
    plain = bytes((x - d*y) & 255 for x,y in zip(filled[3584:END], params.c7(r7), strict=True))
    sections = [layers._rot_left(filled[i*512:(i+1)*512], rotations[i]) for i in range(7)]
    out = b"".join(sections) + layers._place7(plain, filled[END:], r7) + filled[END:]
    _header(out, pn)
    return out
