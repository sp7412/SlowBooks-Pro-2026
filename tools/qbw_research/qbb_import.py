"""Extract the observed Deflate_ZLIB company stream from a disposable QBB.

Reads a restricted subset of MS-CFB. Never uses archive names as paths.
See QBB_IMPORT.md for evidence, limits and the distinction from restoration.
"""

import argparse
from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import struct
import tempfile
import zlib

from qbw_research import LIMIT, PAGE, snapshot

FREE, END, FAT, DIF = 0xFFFFFFFF, 0xFFFFFFFE, 0xFFFFFFFD, 0xFFFFFFFC
SIGNATURE = bytes.fromhex("d0 cf 11 e0 a1 b1 1a e1")
PREFIX = b"Compression_Format=Deflate_ZLIB;"
HEADER = "Compression_Header"
COMPANY = "file_COMPANY_FILE"


class BackupError(ValueError):
    pass


def require(ok):
    if not ok:
        raise BackupError("unsupported or inconsistent backup")


def u32(data, pos):
    return struct.unpack_from("<I", data, pos)[0]


def words(data):
    return struct.unpack(f"<{len(data)//4}I", data)


class Container:
    """Follow bounded FAT, directory and miniFAT chains with unique ownership."""

    def __init__(self, raw):
        require(512 <= len(raw) <= LIMIT and raw[:8] == SIGNATURE)
        major, order, shift, mini = struct.unpack_from("<4H", raw, 26)
        require((major, shift) in ((3, 9), (4, 12)) and order == 65534 and mini == 6)
        self.width = 1 << shift
        self.data = memoryview(raw)[self.width :]
        n = len(self.data) // self.width
        require(n and not len(raw) % self.width and u32(raw, 56) == 4096)
        ndir, nfat, directory = struct.unpack_from("<III", raw, 40)
        mf, nmf, dif, ndif = struct.unpack_from("<IIII", raw, 60)
        per = self.width // 4
        require(0 < nfat <= n and nfat * per >= n and nfat <= n // per + 2)
        require(ndif == (max(0, nfat - 109) + per - 2) // (per - 1))
        self.claimed = set()
        self.small = set()
        ids = list(words(raw[76:512]))
        for _ in range(ndif):
            block = words(self.take(dif))
            ids.extend(block[:-1])
            dif = block[-1]
        require(dif == END and all(x == FREE for x in ids[nfat:]))
        difids = self.claimed.copy()
        self.fat = []
        for num in ids[:nfat]:
            self.fat.extend(words(self.take(num)))
        require(all(self.fat[i] == FAT for i in ids[:nfat]))
        require(all(self.fat[i] == DIF for i in difids))
        require(not any(v != FREE for v in self.fat[n:]))
        require(ndir == 0 if major == 3 else 0 < ndir <= n)
        directory_data = self.chain(
            directory, None if major == 3 else ndir * self.width, cap=1024 * 1024
        )
        require(directory_data)
        self.entries = {}
        for i in range(0, len(directory_data), 128):
            slot = directory_data[i : i + 128]
            kind = slot[66]
            if not kind:
                continue
            length = struct.unpack_from("<H", slot, 64)[0]
            require(kind in (1, 2, 5) and (kind == 5) == (i == 0))
            require(
                4 <= length <= 64
                and not length % 2
                and slot[length - 2 : length] == b"\0\0"
            )
            name = slot[: length - 2].decode("utf-16-le")
            require("\0" not in name)
            links = struct.unpack_from("<3I", slot, 68)
            size = struct.unpack_from("<Q", slot, 120)[0]
            require(size <= LIMIT)
            self.entries[i // 128] = (name, kind, links, u32(slot, 116), size)
        require(0 in self.entries)
        name, _, (left, right, child), start, size = self.entries[0]
        require(name == "Root Entry" and left == right == FREE and not size % 64)
        self.mini = self.chain(start, size)
        self.minifat = words(self.chain(mf, nmf * self.width, cap=4 * 1024 * 1024))
        self.streams = {}
        self.auxiliary = 0
        seen = {0}
        pending = [(child, 0)]
        names = set()
        while pending:
            i, parent = pending.pop()
            if i == FREE:
                continue
            require(i in self.entries and i not in seen)
            seen.add(i)
            name, kind, (left, right, child), start, size = self.entries[i]
            key = (parent, name.casefold())
            require(key not in names)
            names.add(key)
            pending.extend(((left, parent), (right, parent)))
            target = name.casefold() in (HEADER.casefold(), COMPANY.casefold())
            if target:
                require(parent == 0 and kind == 2 and name in (HEADER, COMPANY))
            if kind == 1:
                require(size == 0)
                pending.append((child, i))
                continue
            require(child == FREE)
            if not target:
                self.auxiliary += 1
            if name == HEADER:
                require(size <= 65536)
            payload = self.chain(start, size, small=size < 4096)
            if target:
                self.streams[name] = payload
        require(seen == self.entries.keys() and set(self.streams) == {HEADER, COMPANY})
        require(all(i in self.claimed or v == FREE for i, v in enumerate(self.fat[:n])))
        require(all(i in self.small or v == FREE for i, v in enumerate(self.minifat)))

    def take(self, num, small=False):
        data, used, width = (
            (self.mini, self.small, 64)
            if small
            else (self.data, self.claimed, self.width)
        )
        require(0 <= num < len(data) // width and num not in used)
        used.add(num)
        return data[num * width : (num + 1) * width]

    def chain(self, num, size, *, small=False, cap=LIMIT):
        link = self.minifat if small else self.fat
        require(size is None or size <= cap)
        buf = bytearray()
        while num != END:
            require(
                num < len(link) and len(buf) < cap and (size is None or len(buf) < size)
            )
            buf.extend(self.take(num, small))
            num = link[num]
        if size is not None:
            require(len(buf) >= size)
            del buf[size:]
        return bytes(buf)


def inflate(stream):
    decoder = zlib.decompressobj()
    try:
        payload = decoder.decompress(stream, LIMIT + 1)
    except zlib.error as exc:
        raise BackupError("invalid company stream") from exc
    require(decoder.eof and not decoder.unused_data and not decoder.unconsumed_tail)
    require(PAGE <= len(payload) <= LIMIT and len(payload) % PAGE == 0)
    require(struct.unpack_from("<II", payload, 16) == (3, 0xDA7ABA5E))
    return payload


@contextmanager
def company(source, *, destination=None):
    """Yield a private temporary QBW and aggregate wrapper evidence only."""
    parent = None
    if destination is not None:
        require(destination.suffix.lower() == ".qbw")
        parent = destination.parent
    with tempfile.TemporaryDirectory(dir=parent, prefix="qbb-") as d:
        copy = Path(d) / "source.bin"
        _, size = snapshot(source, copy)
        archive = Container(copy.read_bytes())
        require(archive.streams[HEADER].startswith(PREFIX))
        payload = inflate(archive.streams[COMPANY])
        staged = Path(d) / "company.qbw"
        with os.fdopen(
            os.open(staged, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600), "wb"
        ) as out:
            out.write(payload)
        digest = hashlib.sha256(payload).digest()
        report = dict(
            format="qbb-zlib-preview-v1",
            backup_bytes=size,
            company_bytes=len(payload),
            company_pages=len(payload) // PAGE,
            auxiliary_streams_omitted=archive.auxiliary,
            restored=False,
            native_compatible=False,
            postable=False,
        )
        del archive, payload
        with staged.open("rb") as f:
            require(hashlib.file_digest(f, "sha256").digest() == digest)
        yield staged, report
        with staged.open("rb") as f:
            require(hashlib.file_digest(f, "sha256").digest() == digest)

        if destination is not None:
            os.link(staged, destination)


def inspect(source, *, destination=None, sa17=False):
    dest = Path(destination) if destination is not None else None
    if dest is not None:
        require(dest.suffix.lower() == ".qbw" and not sa17)
    if sa17:
        from sa17_preview import preview
    with company(source, destination=dest) as (path, report):
        if sa17:
            report["reader"] = {k: v for k, v in preview(path).items() if k != "sha256"}
        return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("backup", type=Path)
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument(
        "--extract", type=Path, help="new private .qbw file, wrapper validation only"
    )
    modes.add_argument(
        "--sa17", action="store_true", help="also run the optional SA17 preview"
    )
    args = parser.parse_args()
    try:
        result = inspect(args.backup, destination=args.extract, sa17=args.sa17)
    except (OSError, ValueError, ImportError, RuntimeError):
        parser.exit(
            1,
            "Backup inspection refused. Check format, limits, dependencies and destination.\n",
        )
    print(json.dumps(result, sort_keys=True))
    if args.sa17 and result["reader"]["reconciled"] is not True:
        parser.exit(1)


if __name__ == "__main__":
    main()
