"""SA11-style page-zero fields and special allocation pages for research.

The 4 KB format, secondary magic, engine signature, creation time and collation
labels follow the measured SA11 profile in SmithJesko/qbw2012-re NOTES.md
(F1, F5 and F11). The page count at 0x1c and the two sparse map envelopes
follow QBW_FORMAT.md, "Native SA11 bootstrap and database allocation".
These observations concern a particular database family. The public SQL
Anywhere 11 SYSTAB view documents table and extension page membership, but
does not define the binary bootstrap page or its addressing protocol.

This module has no QuickBooks or engine template. Unknown header fields
remain zero. Packing the four collation labels consecutively with NUL
separators is a research convention. No log state, checkpoint, catalog
roots, flags, page checksum, user data or engine acceptance is inferred.
The purpose of marker 21 remains unknown. The caller must explicitly select
and independently verify its target index pages.
"""
from __future__ import annotations

from datetime import datetime, timedelta
import re
import struct

from native_bitmap import Bitmap, BitmapError, MAX_BITS, decode_bitmap_prefix, encode_bitmap


PAGE = 4096
MAGIC = 0xDA7ABA5E
VERSION = (201, 12)
FINGERPRINT = b"Sybase Inc., Copyright (c)2000 11.0.1.2250 "
FINGERPRINT_AT = 0x2C4
COLLATION_AT = 0x16C
COLLATION_LABELS = (b"1252LATIN1", b"windows-1252", b"UCA", b"UTF-8")
SECOND_MAGIC_AT = 0x2B8
CREATION_AT = 0x2A
EPOCH = datetime(1600, 2, 29)
BOOTSTRAP = (8, 20)
INDEX_REFERENCES = (5, 21)
MAP_OFFSET = 24
# Existing independent audit reads these pages from sectors 0 through 6.
# Refuse overflow instead of assuming sector-seven continuation semantics.
MAP_END = 7 * 512
_SIGNATURE = re.compile(rb"Sybase Inc\., Copyright \(c\)20[0-9]{2} 11\.[0-9]+\.[0-9]+(?:\.[0-9]+)? ")


class MetadataError(ValueError):
    pass


def _count(n):
    if type(n) is not int or not 2 <= n <= MAX_BITS:
        raise MetadataError("unsupported page count")
    return n


def _pn(pn, count):
    if type(pn) is not int or not 0 < pn < count:
        raise MetadataError("page reference outside file")
    return pn


def _references(pages, count):
    result = set()
    for pn in pages:
        if _pn(pn, count) in result:
            raise MetadataError("duplicate page reference")
        result.add(pn)
    return frozenset(result)


def _minutes(created_at):
    if created_at is None:
        return 0
    if (not isinstance(created_at, datetime) or created_at.tzinfo is not None or
            created_at.second or created_at.microsecond):
        raise MetadataError("expected a wall-clock datetime with minute precision")
    delta = created_at - EPOCH
    minutes = delta.days * 1440 + delta.seconds // 60
    if not 0 <= minutes <= 0xFFFFFFFF:
        raise MetadataError("database creation time exceeds SA11 minute field")
    return minutes


def build_header(page_count, *, format_version=VERSION, fingerprint=FINGERPRINT,
                 fingerprint_at=FINGERPRINT_AT, created_at=None):
    """Construct an observed field profile. Unset time emits zero minutes.

    A matching profile alone does not establish compatibility with the engine.
    """
    _count(page_count)
    if (not isinstance(format_version, tuple) or len(format_version) != 2 or
            any(type(v) is not int or not 0 <= v <= 0xFFFF for v in format_version)):
        raise MetadataError("invalid version words")
    if not isinstance(fingerprint, bytes) or not _SIGNATURE.fullmatch(fingerprint):
        raise MetadataError("unsupported engine signature")
    if (type(fingerprint_at) is not int or fingerprint_at < SECOND_MAGIC_AT + 4 or
            fingerprint_at > PAGE - 2 * len(fingerprint)):
        raise MetadataError("engine signature would overlap reserved fields or not repeat")
    page = bytearray(PAGE)
    struct.pack_into("<IIHHI", page, 0x10, 3, MAGIC, *format_version, page_count)
    struct.pack_into("<I", page, CREATION_AT, _minutes(created_at))
    labels = b"\0".join(COLLATION_LABELS) + b"\0"
    page[COLLATION_AT:COLLATION_AT + len(labels)] = labels
    struct.pack_into("<I", page, SECOND_MAGIC_AT, MAGIC)
    remaining = PAGE - fingerprint_at
    page[fingerprint_at:] = (fingerprint * (1 + remaining // len(fingerprint)))[:remaining]
    return bytes(page)


def inspect_header(header, *, page_count):
    """Check the writer's page-zero profile using independently located fields."""
    _count(page_count)
    if len(header) != PAGE:
        raise MetadataError("invalid superblock length")
    if struct.unpack_from("<II", header, 0x10) != (3, MAGIC):
        raise MetadataError("invalid superblock")
    if struct.unpack_from("<I", header, SECOND_MAGIC_AT)[0] != MAGIC:
        raise MetadataError("missing second file magic")
    if struct.unpack_from("<I", header, 0x1C)[0] != page_count:
        raise MetadataError("declared page count differs from inventory")
    stamp = struct.unpack_from("<I", header, CREATION_AT)[0]
    minutes = EPOCH + timedelta(minutes=stamp)
    labels = header[COLLATION_AT:SECOND_MAGIC_AT].split(b"\0")
    if tuple(labels[:4]) != COLLATION_LABELS or len(labels) < 5 or any(labels[4:]):
        raise MetadataError("unexpected collation label block")
    match = _SIGNATURE.search(header, SECOND_MAGIC_AT + 4)
    if match is None or match.start() + 2 * len(match.group()) > PAGE:
        raise MetadataError("no repeated SA11 engine signature")
    period = len(match.group())
    if header[match.start() + period:] != header[match.start():-period]:
        raise MetadataError("truncated or inconsistent rolling engine signature")
    # Strict only for our fresh images. This is not a general native-file
    # validator, since genuine unknown engine fields need not be zero.
    if any(any(header[start:end]) for start, end in (
            (0, 0x10), (0x20, CREATION_AT), (CREATION_AT+4, COLLATION_AT),
            (SECOND_MAGIC_AT+4, match.start()))):
        raise MetadataError("unexpected unmodeled fields in generated superblock")
    return {"page_count": page_count,
            "format_version": struct.unpack_from("<HH", header, 0x18),
            "created_minutes": stamp,
            "created_at": minutes.isoformat(" ", timespec="minutes") if stamp else None,
            "fingerprint_at": match.start(),
            "signature_period": period,
            "collation_labels": [x.decode("ascii") for x in labels[:4]],
            "collation_packing_verified_in_engine": False,
            "engine_compatibility_verified": False}


def _build_map(pn, count, targets, kind):
    _pn(pn, _count(count))
    targets = _references(targets, count)
    if pn in targets:
        raise MetadataError("self-referential allocation map")
    if kind == BOOTSTRAP and not targets:
        raise MetadataError("empty table-catalog map")
    raw = encode_bitmap(Bitmap(count, targets))
    if len(raw) > MAP_END - MAP_OFFSET:
        raise MetadataError("map exceeds seven-sector prefix, split the reference set")
    buf = bytearray(PAGE)
    struct.pack_into("<I", buf, 0, pn)
    buf[0xFF2], buf[16] = kind
    buf[MAP_OFFSET:MAP_OFFSET+len(raw)] = raw
    return bytes(buf)


def build_bootstrap_map(pn, page_count, catalog_pages):
    """One type-8, marker-20 sparse map of live table-catalog page numbers."""
    return _build_map(pn, page_count, catalog_pages, BOOTSTRAP)


def build_index_reference_map(pn, page_count, index_pages):
    """Type-5, marker-21 research map. No implicit coverage or root semantics."""
    return _build_map(pn, page_count, index_pages, INDEX_REFERENCES)


def parse_metadata_map(page, pn, *, page_count):
    _pn(pn, _count(page_count))
    if len(page) != PAGE or int.from_bytes(page[:4], "little") != pn:
        raise MetadataError("incorrect special-map page identity")
    kind = (page[0xFF2] & 0xBF, page[16])
    if kind not in (BOOTSTRAP, INDEX_REFERENCES):
        raise MetadataError("unknown special-map header")
    try:
        bitmap, length = decode_bitmap_prefix(page[MAP_OFFSET:MAP_END], max_bits=page_count)
    except BitmapError as exc:
        raise MetadataError("invalid sparse map payload") from exc
    if bitmap.capacity != page_count or pn in bitmap.pages or 0 in bitmap.pages:
        raise MetadataError("invalid map capacity or reserved-page claim")
    if kind == BOOTSTRAP and not bitmap.pages:
        raise MetadataError("no catalog pages claimed")
    if (any(page[4:16]) or any(page[17:MAP_OFFSET]) or
            any(page[MAP_OFFSET+length:0xFF2]) or any(page[0xFF3:])):
        raise MetadataError("unexpected bytes after map or in reserved fields")
    return kind, bitmap.pages


def validate_metadata(header, maps, *, page_count, catalog_pages, index_pages=(),
                      free_pages=(), reserved_pages=()):
    """Validate fresh metadata against independently identified physical pages.

    catalog_pages means the ISYSTAB owner's live pages. index_pages means
    exactly the subset specified for marker 21, which can be empty.
    """
    result = inspect_header(header, page_count=page_count)
    catalog = _references(catalog_pages, page_count)
    indexes = _references(index_pages, page_count)
    free = _references(free_pages, page_count)
    reserved = _references(reserved_pages, page_count)
    metadata = _references(maps.keys(), page_count)
    if not catalog:
        raise MetadataError("missing catalog inventory")
    if sum(map(len, (catalog, indexes, free, reserved, metadata))) != len(
            catalog | indexes | free | reserved | metadata):
        raise MetadataError("overlap between metadata, live, reserved or free pages")
    found = {BOOTSTRAP: set(), INDEX_REFERENCES: set()}
    counts = {k: 0 for k in found}
    for pn, page in maps.items():
        kind, refs = parse_metadata_map(page, pn, page_count=page_count)
        if found[kind] & refs:
            raise MetadataError("duplicate membership across special map pages")
        found[kind].update(refs)
        counts[kind] += 1
    if found[BOOTSTRAP] != catalog:
        raise MetadataError("catalog-page coverage differs from physical inventory")
    if found[INDEX_REFERENCES] != indexes:
        raise MetadataError("marker-21 targets differ from designated index pages")
    result.update(bootstrap_maps=counts[BOOTSTRAP], bootstrap_mapped_pages=len(catalog),
                  marker21_maps=counts[INDEX_REFERENCES], marker21_references=len(indexes),
                  marker21_purpose_verified=False, metadata_pages=len(maps))
    return result


def _marker(page):
    if len(page) != PAGE:
        raise MetadataError("special page length mismatch")
    typ = page[0xFF2] & 0xBF
    if typ == BOOTSTRAP[0]:
        return BOOTSTRAP[1]
    if typ == INDEX_REFERENCES[0]:
        return INDEX_REFERENCES[1]
    raise MetadataError("unsupported special page type")


def encode_metadata_page(logical, params, pn):
    """Apply an explicit qbsynth fixture profile and verify physical readback."""
    from qbsynth.qbw import layers as l
    _pn(pn, MAX_BITS)
    marker = _marker(logical)
    if int.from_bytes(logical[:4], "little") != pn or logical[16] != marker:
        raise MetadataError("special map identity mismatch")
    for attempt in range(128):
        r0 = params.r0(pn, attempt)
        rotations = [params.profile.rotation(r0, i, pn) for i in range(8)]
        r7 = rotations[-1]
        if (l.N7 - r7) % l.SECTOR > l.N7 - l.TRAILER:
            continue
        body = bytearray()
        for i, rotation in enumerate(rotations[:-1]):
            sector = logical[i*l.SECTOR:(i+1)*l.SECTOR]
            body.extend(l._rot_right(sector, rotation))
        trailer = logical[-l.TRAILER:]
        last = l._unplace7(logical[7*l.SECTOR:-l.TRAILER], trailer, r7)
        d = params.d(pn)
        body.extend((v+d*c) & 255 for v,c in zip(last, params.c7(r7), strict=True))
        body.extend(trailer)
        stored = l._fill(bytes(body), pn, params, +1)
        if decode_metadata_page(stored, pn, params) == logical:
            return stored
    raise MetadataError("special page has no usable fixture rotation")


def decode_metadata_page(raw, pn, params):
    """Inverse for a known generated physical profile. No row-header guesses."""
    from qbsynth.qbw import layers as l
    _pn(pn, MAX_BITS)
    marker = _marker(raw)
    decoded = l._fill(raw, pn, params, -1)
    sec = decoded[:l.SECTOR]
    ring = sec + sec[:3]
    key = pn.to_bytes(4, "little")
    anchors = [i for i in range(l.SECTOR)
               if ring[i:i+4] == key and sec[(i+16) % l.SECTOR] == marker]
    if len(anchors) != 1:
        raise MetadataError("ambiguous or missing special map anchor")
    rotations = [params.profile.rotation(anchors[0], i, pn) for i in range(8)]
    r7 = rotations[-1]
    if (l.N7 - r7) % l.SECTOR > l.N7 - l.TRAILER:
        raise MetadataError("invalid displacement in generated physical page")
    d = params.d(pn)
    payload = decoded[7*l.SECTOR:-l.TRAILER]
    plain = bytes((v-d*c) & 255 for v,c in zip(payload, params.c7(r7), strict=True))
    head = b"".join(l._rot_left(decoded[i*l.SECTOR:(i+1)*l.SECTOR], rot)
                    for i, rot in enumerate(rotations[:-1]))
    trailer = decoded[-l.TRAILER:]
    return head + l._place7(plain, trailer, r7) + trailer
