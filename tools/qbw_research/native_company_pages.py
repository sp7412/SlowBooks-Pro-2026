"""Physical assembly and independent readback of newly generated research images.

The writer supplies no calibration data in the image. Its local, exact
inverse check and the ordinary reader's discovery are separate checks.
Neither establishes acceptance by SQL Anywhere or QuickBooks Desktop.
"""
from __future__ import annotations

import native_engine_metadata as metadata
import native_index_writer as indexes

PAGE = metadata.PAGE
TAIL = PAGE - 512
TRAILER = PAGE - 16
PREFIX = 80


class CompanyPageError(ValueError):
    pass


class _ObservedRows(dict):
    """Ordinary reader mapping plus the file-wide observation for other page types."""

    def __init__(self, exact, counts):
        if not exact or len(counts) != 1:
            raise CompanyPageError("missing or conflicting sector-seven observations")
        super().__init__(exact)
        self.multiplier, = counts


def _parameters(seed):
    from qbsynth.qbw import discovery_writer as dw

    class CompanyParams(dw.FixtureParams):
        def __init__(self):
            # Only the rotation policy is used. Logical map geometry belongs
            # to the allocator, independent of the discovery fixture format.
            super().__init__(dw.DiscoveryProfile(seed, 128, 20, 0, True, 0, 42))
            # Half-sector aliases are ambiguous when there are too few
            # ordinary rows to establish the flip boundary.
            self.rotations = []
            for r in self._rand("rotations").sample(range(110, 461), 351):
                if all(abs(r - prior) != 256 for prior in self.rotations):
                    self.rotations.append(r)
                    if len(self.rotations) == 5:
                        break
            # Spread odd values across the four dense banks so each logical
            # position has at least one bank with an odd contribution there.
            self.coverage = list(self.rotations[:-1]) * (dw.l.N7 // 4)
            self._rand("coverage").shuffle(self.coverage)
            self.preferred = {}
            self.multiplier = super().d(0)

        def select_row_bank(self, pn, logical):
            count = int.from_bytes(logical[22:24], "little")
            if not count:
                return
            if not any(logical[TAIL:TAIL+PREFIX]):
                self.preferred[pn] = self.rotations[-1]
                return
            # A row length with an odd low-byte coefficient gives the
            # stock reader an unambiguous chain even for high-bit text.
            self.preferred[pn] = self.rotations[pn % 4]
            for i in range(28, 28 + 2 * count, 2):
                start = 28 + int.from_bytes(logical[i:i+2], "little")
                if TAIL <= start <= TRAILER - 2:
                    self.preferred[pn] = self.coverage[start - TAIL]
                    break

        def r0(self, pn, attempt):
            # Each bank recurs on empty pages even when a map interrupts
            # the final group of free pages. Stay clear of the flip boundary.
            default = self.rotations[(pn + attempt) % len(self.rotations)]
            r7 = self.preferred.get(pn, default)
            return r7 + 6 + 2 * self.profile.phase(pn)

        def d(self, pn):
            return self.multiplier

        def c7(self, r7):
            if r7 not in self._c7:
                rng = self._rand("bank", r7)
                if r7 == self.rotations[-1]:
                    # Incompressible data can mislead the generic reader's
                    # text score even with valid row lengths. Restrict this
                    # bank to the unused leading bytes of short chunk pages.
                    prefix = list(range(1, 17)) + [rng.randint(1, 16) for _ in range(24)] + [0]*(PREFIX-40)
                    rng.shuffle(prefix)
                    bank = bytes(prefix).ljust(dw.l.N7, b"\0")
                else:
                    # One quarter guaranteed odd plus another tenth random.
                    bank = bytes(rng.randrange(1, 16, 2) if chosen == r7 else
                                 rng.randint(1, 16) if rng.random() < 2/15 else 0
                                 for chosen in self.coverage)
                self._c7[r7] = dw.l._unplace7(bank, bytes(16), r7)
            return self._c7[r7]

    return CompanyParams()


def encode(header, pages, seed):
    """Assemble contiguous logical pages numbered from one, preserving page zero."""
    from qbsynth.qbw import discovery_writer as dw

    count = len(pages) + 1
    metadata.inspect_header(header, page_count=count)
    if any(type(pn) is not int or not 1 <= pn < count for pn in pages):
        raise CompanyPageError("expected contiguous page numbers starting at one")
    params = _parameters(seed)
    image = bytearray(header)
    for pn in range(1, count):
        logical = pages[pn]
        if (not isinstance(logical, (bytes, bytearray)) or len(logical) != PAGE
                or int.from_bytes(logical[:4], "little") != pn):
            raise CompanyPageError(f"invalid logical page at {pn}")
        logical = bytes(logical)
        marker = logical[16]
        if marker in (2, 4):
            if marker == 4:
                params.select_row_bank(pn, logical)
            physical = dw._encode(logical, pn, params)
            inverse = dw._decode
        elif marker == 5:
            physical = indexes.encode_page(logical, params, pn)
            inverse = indexes.decode_page
        elif marker in (20, 21):
            physical = metadata.encode_metadata_page(logical, params, pn)
            inverse = metadata.decode_metadata_page
        else:
            raise CompanyPageError(f"unsupported logical page marker at {pn}")
        if len(physical) != PAGE or inverse(physical, pn, params) != logical:
            raise CompanyPageError(f"physical round trip failed at page {pn}")
        image.extend(physical)
    return bytes(image)


def decode(raw):
    """Read an assembled image without access to writer settings or source pages.

    As with the reader CLI, retain its discovered file profile for subsequent
    page11/export11 calls. Complete work on this image before reading another.
    """
    import fill11
    import page11
    import rowpage11
    import sector7

    if len(raw) % PAGE:
        raise CompanyPageError("truncated physical page")
    metadata.inspect_header(raw[:PAGE], page_count=len(raw) // PAGE)
    key, _ = fill11.discover_key(raw)
    report = {}
    steps = fill11.find_steps(raw, key, report=report)
    fill11.repair_steps(raw, key, steps, report=report)
    if report["tied_slots"]:
        raise CompanyPageError("ambiguous physical fill steps")
    data = fill11.decode(raw, key, steps)
    rowpage11.D_HINT.clear()
    rowpage11.discover_rotation(data)
    exact, _, counts = sector7.learn([data])
    c7 = _ObservedRows(exact, counts)
    rowpage11.learn_d_hints(data, c7)
    issues = {}
    pages = {p.pn: p for p in page11.iter_pages(data, c7=c7, report=issues)}
    if issues.get("invalid_directory") or issues.get("unconfirmed_variant_row"):
        raise CompanyPageError("invalid row page directory or variant")
    if not pages or any(p.safe_end != page11.ROW_END or
                        not all(ok for _, _, ok in p.rows()) for p in pages.values()):
        raise CompanyPageError("incomplete or untrusted row readback")
    return data, c7, pages


def _physical(data, c7, pn):
    if (type(pn) is not int or not 0 < pn < len(data) // PAGE or len(data) % PAGE
            or not isinstance(c7, _ObservedRows)):
        raise CompanyPageError("invalid page number or missing observations")
    return data[pn * PAGE:(pn + 1) * PAGE]


def _tail(page, pn, r0, c7):
    import rowpage11

    r7 = rowpage11.sector7_rotation(r0, rowpage11.page_phase(pn))
    if r7 not in c7 or (496 - r7) % 512 > 480:
        raise CompanyPageError("missing sector-seven observations")
    plain = bytes((v - c7.multiplier * c) & 255
                  for v, c in zip(page[TAIL:TRAILER], c7[r7], strict=True))
    return rowpage11._place7(plain, page, r7) + page[TRAILER:]


def read_index(data, c7, pn):
    """Read a generated index from the same discoveries as the ordinary row reader."""
    import rowpage11

    page = _physical(data, c7, pn)
    r0 = indexes._anchor(page[:512], pn)
    head = rowpage11.unrotate_head(page, pn, r0, rowpage11.page_phase(pn))
    logical = head + _tail(page, pn, r0, c7)
    indexes._header(logical, pn)
    return logical


def read_map(data, c7, pn):
    """Read all eight sectors of a regional, bootstrap or index-reference map."""
    from dbspace11 import head_sectors

    page = _physical(data, c7, pn)
    marker = dict(((9, 2), metadata.BOOTSTRAP, metadata.INDEX_REFERENCES)).get(page[0xFF2] & 0xBF)
    if marker is None:
        raise CompanyPageError("unrecognized map trailer")
    ring = page[:512] + page[:3]
    key = pn.to_bytes(4, "little")
    hits = [i for i in range(512) if ring[i:i+4] == key and page[(i+16) % 512] == marker]
    if len(hits) != 1:
        raise CompanyPageError("missing or ambiguous map anchor")
    head = head_sectors(data, pn)
    if head[:4] != key or head[16] != marker:
        raise CompanyPageError("map marker disagrees with page header")
    return head + _tail(page, pn, hits[0], c7)
