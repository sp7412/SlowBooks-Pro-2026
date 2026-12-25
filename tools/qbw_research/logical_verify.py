"""Audit an in-memory fresh writer plan before physical encoding.

This checks the restricted logical layout in NATIVE_COMPANY_WRITER.md.
It accepts no file, seed, sector profile or calibration. Physical discovery
and database engine acceptance require separate independent checks.
"""

from collections import Counter
from datetime import datetime, timedelta
from decimal import Decimal
import math
import re
import struct

import native_company_catalog as catalog
import native_engine_metadata as metadata
import native_index_writer as ix
from snapshot_checks import quote, tables

EPOCH = datetime(1600, 2, 29)
INTEGER = {1: "h", 2: "i", 19: "B", 20: "q", 21: "I", 22: "H", 23: "Q", 24: "B"}
TEXT = {7, 8, 9, 10}
BINARY = {11, 12, 28, 31}
# The five undefined CP1252 byte positions survive as their Latin-1 controls.
CHARS = "".join(
    bytes([b]).decode("cp1252", errors="replace").replace("\ufffd", chr(b))
    for b in range(256)
)
BYTES = {c: i for i, c in enumerate(CHARS)}


def require(condition, message):
    if not condition:
        raise ValueError(message)


def _slots(raw, owner, kind, trailer):
    """Validate every slot, including the row bytes displaced by the trailer."""
    require(
        raw[16:18] == bytes([4, kind])
        and raw[4:6] == bytes(2)
        and raw[4080:] == bytes(2) + bytes([trailer]) + bytes(13),
        "row header or trailer mismatch",
    )
    low, count, actual = struct.unpack_from("<HHI", raw, 20)
    require(
        actual == owner and 2 * count <= low <= 4064, "row owner or extent mismatch"
    )
    buf = raw[:4080] + raw[18:20] + raw[6:16]
    offsets = struct.unpack_from(f"<{count}H", buf, 28)
    require(
        low == (offsets[0] if offsets else 4064)
        and not any(buf[28 + 2 * count : 28 + low]),
        "invalid row directory",
    )
    result = []
    for a, b in zip(offsets, offsets[1:] + (4064,)):
        require(2 * count <= a < b <= 4064 and b - a >= 3, "invalid slot boundaries")
        row = buf[28 + a : 28 + b]
        require(int.from_bytes(row[:2], "little") == b - a, "broken row chain")
        result.append(row)
    return result


def _long(chunks, pn, size):
    require(0 < size <= 64 * 1024 * 1024, "invalid long length")
    data = bytearray()
    for _ in range(10000):
        row = chunks.pop(pn, None)
        require(row is not None, "missing, shared, cyclic or cross-owner chunk")
        flags = row[2]
        require(flags in (0, 4) and len(row) > 3 + flags, "invalid chunk header")
        data.extend(row[3 + flags :])
        if not flags:
            require(len(data) == size, "long length mismatch")
            return bytes(data)
        require(len(data) < size, "unexpected continuation")
        pn = int.from_bytes(row[3:7], "little")
    raise ValueError("long chain exceeds limit")


def _decode(row, fields, chunks, stats):
    require(len(row) >= 9 and row[2] == 0, "invalid fresh row flags or extent")
    pos = 3

    def take(n):
        nonlocal pos
        pos += n
        require(pos <= len(row), "truncated field")
        return row[pos - n : pos]

    nullable = sum(c["nullable"] for c in fields)
    mask = int.from_bytes(take((nullable + 7) // 8), "big")
    bit = (-nullable) % 8 + nullable
    require(not mask & ((1 << (bit - nullable)) - 1), "nonzero unused null bits")
    values = []
    for col in fields:
        if col["nullable"]:
            bit -= 1
            if not mask & (1 << bit):
                values.append(None)
                continue
        d = col["domain"]
        width = col["width"]
        if d in INTEGER:
            fmt = "<" + INTEGER[d]
            (value,) = struct.unpack(fmt, take(struct.calcsize(fmt)))
            require(d != 24 or value <= 1, "invalid bit")
        elif d in (4, 5):
            (value,) = struct.unpack("<f" if d == 4 else "<d", take(4 if d == 4 else 8))
            require(math.isfinite(value), "invalid float")
        elif d in (6, 13, 14):
            minute = int.from_bytes(take(4), "little")
            us = 0 if d == 6 else int.from_bytes(take(4), "little")
            require(us < 60_000_000, "invalid sub-minute time")
            try:
                value = EPOCH + timedelta(minutes=minute, microseconds=us)
            except OverflowError:
                raise ValueError("temporal value out of range") from None
        elif d in (3, 27):
            length, control = take(2)
            digits = take(length)
            if length:
                require(
                    digits[0] and digits[-1] and max(digits) < 100,
                    "invalid base-100 digits",
                )
                coefficient = tuple(v for b in reversed(digits) for v in divmod(b, 10))
                value = Decimal((control >> 7, coefficient, 2 * ((control & 127) - 64)))
                scale = col["scale"]
                require(
                    value.adjusted() < width - scale
                    and value.as_tuple().exponent + int(digits[0] % 10 == 0) >= -scale,
                    "numeric outside declared precision",
                )
            else:
                require(control == 129, "invalid numeric zero")
                value = Decimal(0)
        elif d in TEXT | BINARY:
            length = take(1)[0]
            if width <= 255 or length < 128:
                data = take(length)
            elif length == 255:
                size = int.from_bytes(take(2), "big")
                require(size >= 128, "noncanonical inline length")
                data = take(size)
            else:
                flags, size, pn, reserved, slot = struct.unpack("<BIIHH", take(13))
                require(
                    length == 128 and not (flags or reserved or slot) and size <= width,
                    "unsupported long descriptor",
                )
                data = _long(chunks, pn, size)
                stats["logical_long_values_checked"] += 1
            require(len(data) <= width, "payload exceeds width")
            value = "".join(CHARS[x] for x in data) if d in TEXT else data
        else:
            raise ValueError("unsupported domain")
        values.append(value)
    require(len(row) == max(9, pos) and not any(row[pos:]), "unexpected row padding")
    return tuple(values)


def _normalized(v, domain):
    if v is None:
        return None
    if domain in (3, 27):
        require(type(v) in (str, int), "inexact source numeric")
        return Decimal(v)
    if domain in (6, 13, 14):
        require(
            type(v) is str and not re.search(r"[.,]\d{7}", v),
            "invalid source timestamp",
        )
        return datetime.fromisoformat(v)
    if domain in BINARY and isinstance(v, str):
        try:
            return bytes(BYTES[c] for c in v)
        except KeyError:
            raise ValueError("invalid source binary text") from None
    if domain in INTEGER:
        require(type(v) is int, "invalid source integer")
    if domain in (4, 5):
        require(type(v) is float, "invalid source float")
        return struct.pack(">d", v)
    return v


def _allocation(header, pages, trees, main, extra, free, created_at):
    n = len(pages) + 1
    require(set(pages) == set(range(1, n)), "non-contiguous image")
    for pn, raw in pages.items():
        require(
            type(pn) is int
            and len(raw) == 4096
            and int.from_bytes(raw[:4], "little") == pn,
            "page identity mismatch",
        )
    maps = {pn: r for pn, r in pages.items() if r[16] in (20, 21)}
    regional = set(range(1, n, 4064))
    groups = [
        *main.values(),
        *extra.values(),
        *(t.pages for t in trees.values()),
        maps,
        regional,
        free,
    ]
    require(
        sum(map(len, groups)) == len(pages) and set().union(*groups) == set(pages),
        "page ownership conflict or omission",
    )
    info = metadata.validate_metadata(
        header,
        maps,
        page_count=n,
        catalog_pages=main["ISYSTAB"],
        index_pages=[t.root for t in trees.values()],
        free_pages=free,
        reserved_pages=regional,
    )
    require(
        info["bootstrap_maps"] == info["marker21_maps"] == 1
        and info["format_version"] == metadata.VERSION
        and info["fingerprint_at"] == metadata.FINGERPRINT_AT
        and header[metadata.FINGERPRINT_AT :].startswith(metadata.FINGERPRINT)
        and EPOCH + timedelta(minutes=info["created_minutes"]) == created_at
        and all(raw[4082] in (5, 8) for raw in maps.values()),
        "unexpected header profile",
    )
    for pn in regional:
        raw = pages[pn]
        require(
            not any(raw[4:16])
            and raw[16] == 2
            and not any(raw[17:20])
            and not any(raw[2560:4082])
            and raw[4082] == 9
            and not any(raw[4083:]),
            "invalid regional map header or reserved bits",
        )
        for bit in range(4064):
            target = pn + bit
            page = pages.get(target)
            row = page and page[16] == 4 and target not in free
            for k in range(5):
                member = target in free if k == 0 else bool(row and (page[17] & 15) < k)
                actual = raw[20 + k * 508 + bit // 8] & (1 << (bit % 8))
                require(bool(actual) == member, "regional plane mismatch")


def verify(db, schemas, specs, created_at, plan):
    """Read all logical pages and compare row multisets and index references."""
    header, pages, trees, main, extra, counts, free, passes = plan
    require(
        set(main) == set(extra) == set(schemas) and 1 <= passes <= 16,
        "invalid plan inventory",
    )
    require(
        tables(db)
        == {
            t: [c["name"] for c in cols]
            for t, cols in schemas.items()
            if t not in catalog.SYSTEM
        },
        "source schema mismatch",
    )
    _allocation(header, pages, trees, main, extra, free, created_at)
    ids = {name: i for i, name in enumerate(schemas, 1)}
    for pn in free:
        require(not _slots(pages[pn], ids["ISYSTAB"], 1, 5), "unexpected free row")
    stats = dict(
        logical_rows_checked=0,
        logical_cells_checked=0,
        logical_indexes_checked=0,
        logical_index_entries_checked=0,
        logical_long_values_checked=0,
        logical_pages_checked=len(pages) + 1,
        logical_catalog_rows_checked=0,
        logical_foreign_values_checked=0,
    )
    system = {name: [] for name in catalog.SYSTEM}
    # Collect distinct values only for referenced keys. Tables may reference
    # themselves or a parent that occurs later in the catalog.
    parents = {(s.foreign.table, s.foreign.index): set() for s in specs if s.foreign}
    children = {key: set() for key in parents}
    for name, fields in schemas.items():
        tid = ids[name]
        chunks = {}
        for pn in extra[name]:
            items = _slots(pages[pn], tid, 20, 5)
            require(len(items) == 1, "unexpected chunk count")
            chunks[pn] = items[0]
        labels = [c["name"] for c in fields]
        domains = [c["domain"] for c in fields]
        keys = [
            (s, [labels.index(k) for k in s.columns], [])
            for s in specs
            if s.table == name
        ]
        expected = Counter()
        if name not in system:
            select = ", ".join(map(quote, labels))
            for row in db.execute(f"SELECT {select} FROM {quote(name)}"):
                expected[
                    tuple(_normalized(v, d) for v, d in zip(row, domains, strict=True))
                ] += 1
            require(sum(expected.values()) == counts.get(name), "source count mismatch")
        for pn in sorted(main[name]):
            rows = _slots(pages[pn], tid, 1, 1 if name in system else 5)
            require(rows, "empty allocated row page")
            for slot, raw in enumerate(rows):
                values = _decode(raw, fields, chunks, stats)
                if name in system:
                    system[name].append(dict(zip(labels, values, strict=True)))
                    stats["logical_catalog_rows_checked"] += 1
                else:
                    key = tuple(
                        struct.pack(">d", v) if type(v) is float else v for v in values
                    )
                    require(expected[key] > 0, "logical record differs from source")
                    expected[key] -= 1
                    if not expected[key]:
                        del expected[key]
                    stats["logical_rows_checked"] += 1
                    stats["logical_cells_checked"] += len(values)
                for _, positions, entries in keys:
                    entries.append((pn, slot, tuple(values[i] for i in positions)))
        require(not expected and not chunks, "missing records or orphan chunks")
        for spec, positions, entries in keys:
            tree = trees.get((tid, spec.index))
            require(
                tree is not None and all(pages[p] == r for p, r in tree.pages.items()),
                "missing or inconsistent index pages",
            )
            result = ix.validate_index(
                {p: pages[p] for p in tree.pages},
                tid,
                spec.index,
                tree.root,
                tree.depth,
                [domains[i] for i in positions],
                entries,
                unique=spec.unique,
                collations=spec.collations,
                descending=spec.descending,
            )
            require(
                all(
                    result[k] == getattr(tree, k)
                    for k in ("row_count", "key_value_count", "leaf_page_count")
                ),
                "index statistics mismatch",
            )
            key = (spec.table, spec.index)
            if spec.foreign or key in parents:
                if spec.foreign:
                    key = (spec.foreign.table, spec.foreign.index)
                for _, _, values in entries:
                    if None in values:
                        require(spec.foreign is not None, "null referenced parent key")
                        continue
                    normalized = tuple(
                        (
                            bytes(spec.collations[i][ch] for ch in v)
                            if i in spec.collations
                            else v
                        )
                        for i, v in enumerate(values)
                    )
                    if spec.foreign:
                        children[key].add(normalized)
                        stats["logical_foreign_values_checked"] += 1
                    else:
                        parents[key].add(normalized)
            stats["logical_indexes_checked"] += 1
            stats["logical_index_entries_checked"] += result["row_count"]
    require(
        all(values <= parents[k] for k, values in children.items()),
        "unresolved logical foreign key",
    )
    catalog.validate_records(
        system, schemas, specs, counts, main, extra, trees, len(pages) + 1, created_at
    )
    return stats
