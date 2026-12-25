"""Synthetic compound containers, no vendor files. Uses only public MS-CFB layout."""

from pathlib import Path
import random
import sqlite3
from contextlib import closing
import hashlib
import struct
import tempfile
import unittest
from unittest.mock import patch
import zlib

import qbb_import as qbb


def image(pages=2):
    raw = bytearray(random.Random(7412).randbytes(pages * 4096))
    struct.pack_into("<IIHHI", raw, 16, 3, 0xDA7ABA5E, 201, 12, pages)
    return bytes(raw)


def wrap(
    data,
    *,
    sector=512,
    compression=b"Compression_Format=Deflate_ZLIB;Version=1;",
    compressed=None,
    nested=None,
):
    """Make an in-memory test vector with mini streams, ordinary FAT and optional DIFAT."""
    company = zlib.compress(data) if compressed is None else compressed
    end, free = 0xFFFFFFFE, 0xFFFFFFFF
    data_sectors = []
    fat = []
    minis = bytearray()
    minifat = []

    def allocate(blob, small=False):
        width = 64 if small else sector
        links = minifat if small else fat
        first = len(links)
        for pos in range(0, len(blob), width):
            block = blob[pos : pos + width].ljust(width, b"\0")
            if small:
                minis.extend(block)
            else:
                data_sectors.append(block)
            links.append(len(links) + 1 if pos + width < len(blob) else end)
        return first if blob else end

    def entry(label, kind, start, size, *, left=free, right=free, child=free, color=1):
        b = bytearray(128)
        name = label.encode("utf-16-le") + b"\0\0"
        b[: len(name)] = name
        struct.pack_into("<HBBIII", b, 64, len(name), kind, color, left, right, child)
        struct.pack_into("<IQ", b, 116, start, size)
        return b

    def stream(label, content, **kwargs):
        return entry(
            label, 2, allocate(content, len(content) < 4096), len(content), **kwargs
        )

    header = stream("Compression_Header", compression, left=2, right=3)
    body = stream("file_COMPANY_FILE", company)
    if nested is not None:
        note = entry("uninterpreted_stream", 1, 0, 0, child=4)
        note += stream("nested.bin", nested, left=5)
        note += stream("empty", b"", color=0)
        note += bytes(256)
    else:
        note = stream("uninterpreted_stream", b"omitted")
    root = entry("Root Entry", 5, allocate(minis), len(minis), child=1)
    per = sector // 4

    def pack(numbers):
        return struct.pack(f"<{len(numbers)}I", *numbers)

    mf = pack(minifat + [free] * (-len(minifat) % per))
    mfstart = allocate(mf)
    directory = allocate(root + header + body + note)
    count = 1
    while True:
        extra = (max(0, count - 109) + per - 2) // (per - 1)
        needed = (len(fat) + count + extra + per - 1) // per
        if needed == count:
            break
        count = needed
    ids = list(range(len(fat), len(fat) + count))
    first = ids[-1] + 1
    fat.extend([0xFFFFFFFD] * count + [0xFFFFFFFC] * extra)
    fat.extend([free] * (count * per - len(fat)))
    data_sectors.append(pack(fat))
    for i in range(extra):
        group = ids[109 + i * (per - 1) : 109 + (i + 1) * (per - 1)]
        data_sectors.append(
            pack(
                group
                + [free] * (per - 1 - len(group))
                + [first + i + 1 if i + 1 < extra else end]
            )
        )
    h = bytearray(sector)
    h[:8] = bytes.fromhex("d0cf11e0a1b11ae1")
    struct.pack_into(
        "<5H", h, 24, 62, 3 if sector == 512 else 4, 65534, sector.bit_length() - 1, 6
    )
    struct.pack_into(
        "<9I",
        h,
        40,
        int(sector == 4096),
        count,
        directory,
        0,
        4096,
        mfstart,
        len(mf) // sector,
        first if extra else end,
        extra,
    )
    h[76:512] = pack(ids[:109] + [free] * max(0, 109 - count))
    return bytes(h) + b"".join(data_sectors)


class Containers(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.source = Path(tmp.name) / "a.qbb"
        self.out = self.source.with_suffix(".qbw")

    def test_exact_extraction_and_exclusive_publication(self):
        for sector in (512, 4096):
            for data in (image(), image()[:32] + bytes(4096 - 32)):
                with self.subTest(sector=sector, size=len(data)):
                    raw = wrap(data, sector=sector)
                    self.source.write_bytes(raw)
                    report = qbb.inspect(self.source, destination=self.out)
                    self.assertEqual(self.out.read_bytes(), data)
                    self.assertFalse(report["restored"] or report["native_compatible"])
                    self.assertEqual(report["auxiliary_streams_omitted"], 1)
                    self.assertEqual(self.source.read_bytes(), raw)
                    self.out.write_bytes(b"other")
                    with self.assertRaises(FileExistsError):
                        qbb.inspect(self.source, destination=self.out)
                    self.assertEqual(self.out.read_bytes(), b"other")
                    self.out.unlink()

    def test_auxiliary_bundle(self):
        private = self.source.with_suffix(".qbb.sqlite")
        for sector in (512, 4096):
            for nested in (b"private", image(34)):
                raw = wrap(image(50), sector=sector, nested=nested)
                self.source.write_bytes(raw)
                report = qbb.inspect(self.source, bundle=private)
                self.assertEqual(report["auxiliary_streams_preserved"], 2)
                self.assertEqual(report["auxiliary_streams_omitted"], 0)
                self.assertEqual(report["auxiliary_bytes"], len(nested))
                self.assertNotIn("nested", str(report))
                with closing(sqlite3.connect(private)) as db:
                    self.assertEqual(
                        db.execute("SELECT * FROM manifest").fetchone(),
                        (1, hashlib.sha256(raw).hexdigest()),
                    )
                    self.assertEqual(
                        db.execute(
                            "SELECT parent,name,raw FROM entries WHERE id=4"
                        ).fetchone(),
                        (3, "nested.bin", nested),
                    )
                    self.assertEqual(
                        db.execute("SELECT raw FROM entries WHERE id=5").fetchone(),
                        (b"",),
                    )
                    self.assertEqual(
                        zlib.decompress(
                            db.execute("SELECT raw FROM entries WHERE id=2").fetchone()[
                                0
                            ]
                        ),
                        image(50),
                    )
                with self.assertRaises(FileExistsError):
                    qbb.inspect(self.source, bundle=private)
                private.unlink()
        self.source.write_bytes(wrap(image(), compressed=b"broken"))
        with self.assertRaises(qbb.BackupError):
            qbb.inspect(self.source, bundle=private)
        self.assertFalse(private.exists())

    def test_bundle_rechecked_after_reader_returns(self):
        self.source.write_bytes(wrap(image(), nested=b"original"))
        bundle = self.source.with_suffix(".qbb.sqlite")
        with self.assertRaises(qbb.BackupError):
            with qbb.company(self.source, bundle=bundle) as (path, _):
                staged = path.with_name("backup.sqlite")
                with closing(sqlite3.connect(staged)) as db, db:
                    db.execute("UPDATE entries SET raw=? WHERE id=4", (b"altered!",))
        self.assertFalse(bundle.exists())
        self.assertFalse(staged.exists())

    def test_bundle_inventory_counts_logical_bytes_without_padding(self):
        for sector in (512, 4096):
            for size in (0, 4095, 4096, qbb.BLOCK + 1):
                with self.subTest(sector=sector, size=size):
                    company = zlib.compress(image())
                    header = qbb.PREFIX + b"Version=1;"
                    self.source.write_bytes(
                        wrap(
                            image(),
                            sector=sector,
                            compressed=company,
                            compression=header,
                            nested=bytes(size),
                        )
                    )
                    bundle = self.source.with_name(f"{sector}-{size}.qbb.sqlite")
                    self.assertNotIn("bundle", qbb.inspect(self.source))
                    report = qbb.inspect(self.source, bundle=bundle)
                    self.assertEqual(
                        report["bundle"],
                        {
                            "directory_entries": 6,
                            "streams": 4,
                            "empty_streams": 1 + int(size == 0),
                            "logical_bytes": len(header) + len(company) + size,
                        },
                    )
                    bundle.unlink()

    def test_split_zlib_boundary_and_cap(self):
        import io

        data = image(32)
        stream = zlib.compress(data)
        for pieces in ([stream[:1], stream[1:-1], stream[-1:]], [stream]):
            out = io.BytesIO()
            self.assertEqual(qbb._unpack(pieces, out, len(data))[0], len(data))
            self.assertEqual(out.getvalue(), data)
        for parts in ([stream, b"x"], [stream[:-1]], [stream, stream]):
            with self.assertRaises(qbb.BackupError):
                qbb._unpack(parts, io.BytesIO(), len(data))
        with self.assertRaises(qbb.BackupError):
            qbb._unpack([stream], io.BytesIO(), len(data) - 1)

    def test_large_expansion_is_opt_in(self):
        prefix = image()[:32]
        encoder = zlib.compressobj()
        chunks = [encoder.compress(prefix)]
        for _ in range(64):
            chunks.append(encoder.compress(bytes(1024 * 1024)))
        chunks.extend((encoder.compress(bytes(4096 - len(prefix))), encoder.flush()))
        self.source.write_bytes(wrap(b"", compressed=b"".join(chunks)))
        for limit in (qbb.LIMIT, qbb.MAX_BACKUP + 1):
            with self.assertRaises(qbb.BackupError):
                qbb.inspect(self.source, destination=self.out, limit=limit)
            self.assertFalse(self.out.exists())
        report = qbb.inspect(self.source, destination=self.out, limit=qbb.LIMIT * 2)
        self.assertEqual(self.out.stat().st_size, qbb.LIMIT + 4096)
        self.assertEqual(report["company_bytes"], qbb.LIMIT + 4096)

    def test_difat(self):
        data = image(1810)
        raw = wrap(data)
        self.assertGreater(qbb.u32(raw, 72), 0)
        self.assertEqual(qbb.inflate(qbb.Container(raw).streams[qbb.COMPANY]), data)

    def test_malformed_streams(self):
        data = image()
        good = zlib.compress(data)
        for raw in (
            wrap(data, compression=b"unknown"),
            wrap(b"x"),
            wrap(bytes(4096)),
            wrap(data[:-1]),
            wrap(data, compressed=good + good),
            wrap(data, compressed=good[:-1]),
            wrap(data, compressed=good[:-1] + bytes([good[-1] ^ 1])),
            wrap(data)[:-1],
        ):
            self.source.write_bytes(raw)
            with self.assertRaises(qbb.BackupError):
                qbb.inspect(self.source, destination=self.out)
            self.assertFalse(self.out.exists())
        with patch.object(qbb, "LIMIT", 4096), self.assertRaises(qbb.BackupError):
            qbb.inflate(good)

    def test_metadata_alias_cycle_and_unreachable_stream(self):
        raw = wrap(image())
        directory = 512 * (1 + qbb.u32(raw, 48))
        fat = 512 * (1 + qbb.u32(raw, 76))
        body = directory + 256
        for offset, value in (
            (fat, 0),
            (body + 116, qbb.u32(raw, 48)),
            (body + 68, 1),
            (directory + 128 + 68, 0xFFFFFFFF),
            (body + 120, 0x7FFFFFFF),
            (directory + 384 + 116, 0),
            (76, 0xFFFFFFFF),
        ):
            bad = bytearray(raw)
            struct.pack_into("<I", bad, offset, value)
            with self.subTest(offset=offset), self.assertRaises(qbb.BackupError):
                qbb.Container(bad)
        with self.assertRaises(qbb.BackupError):
            qbb.Container(
                raw.replace(
                    "file_COMPANY_FILE".encode("utf-16le"),
                    "file_COMPANY_FiLE".encode("utf-16le"),
                )
            )

    def test_cleanup_and_reader_mutation(self):
        self.source.write_bytes(wrap(image()))
        with self.assertRaises(qbb.BackupError):
            with qbb.company(self.source) as (path, _):
                path.write_bytes(b"unexpected edit")
        self.assertFalse(path.exists())

    def test_no_publication_after_failed_check_or_race(self):
        self.source.write_bytes(wrap(image()))
        with self.assertRaises(qbb.BackupError):
            with qbb.company(self.source, destination=self.out) as (p, _):
                p.write_bytes(b"changed")
        self.assertFalse(self.out.exists())
        with self.assertRaises(FileExistsError):
            with qbb.company(self.source, destination=self.out):
                self.out.write_bytes(b"racing writer")
        self.assertEqual(self.out.read_bytes(), b"racing writer")

    def test_source_is_regular(self):
        self.source.symlink_to(self.out)
        self.out.write_bytes(wrap(image()))
        with self.assertRaises(ValueError):
            qbb.inspect(self.source)
