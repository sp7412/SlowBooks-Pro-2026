"""Extract the observed Deflate_ZLIB company stream from a disposable QBB.

Reads a restricted subset of MS-CFB. Never uses archive names as paths.
See QBB_IMPORT.md for evidence, limits and the distinction from restoration.
"""

import argparse
from array import array
from contextlib import ExitStack, closing
import io
import mmap
import sqlite3
from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import struct
import tempfile
import zlib

from qbw_research import LIMIT, PAGE, snapshot

MAX_BACKUP = 512 * 1024 * 1024
BLOCK = 65536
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

    def __init__(self, raw, *, limit=LIMIT, eager=True):
        require(LIMIT <= limit <= MAX_BACKUP)
        require(512 <= len(raw) <= limit and raw[:8] == SIGNATURE)
        major, order, shift, mini = struct.unpack_from("<4H", raw, 26)
        require((major, shift) in ((3, 9), (4, 12)) and order == 65534 and mini == 6)
        self.width = 1 << shift
        self.data = raw
        n = len(self.data) // self.width - 1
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
        self.fat = array("I")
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
            require(size <= limit)
            self.entries[i // 128] = (name, kind, links, u32(slot, 116), size)
        require(0 in self.entries)
        name, _, (left, right, child), start, size = self.entries[0]
        require(name == "Root Entry" and left == right == FREE and not size % 64)
        self.mini = self.chain(start, size, cap=32 * 1024 * 1024)
        self.minifat = words(self.chain(mf, nmf * self.width, cap=4 * 1024 * 1024))
        self.streams = {}
        self.chains = {}
        self.parents = {}
        self.auxiliary_bytes = 0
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
            self.parents[i] = parent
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
                self.auxiliary_bytes += size
            if name == HEADER:
                require(size <= 65536)
            self.chains[i] = self.claim_chain(start, size, small=size < 4096, cap=limit)
            if target:
                self.streams[name] = (
                    b"".join(self.blocks(i)) if eager or name == HEADER else i
                )
        require(seen == self.entries.keys() and set(self.streams) == {HEADER, COMPANY})
        require(all(i in self.claimed or v == FREE for i, v in enumerate(self.fat[:n])))
        require(all(i in self.small or v == FREE for i, v in enumerate(self.minifat)))

    def take(self, num, small=False):
        data, used, width = (
            (self.mini, self.small, 64)
            if small
            else (self.data, self.claimed, self.width)
        )
        require(0 <= num < len(data) // width - int(not small) and num not in used)
        used.add(num)
        num += int(not small)
        return data[num * width : (num + 1) * width]

    def claim_chain(self, num, size, *, small=False, cap=LIMIT):
        link = self.minifat if small else self.fat
        width = 64 if small else self.width
        require(size is None or size <= cap)
        ids = array("I")
        while num != END:
            count = len(ids) * width
            require(num < len(link) and count < cap and (size is None or count < size))
            self.take(num, small)
            ids.append(num)
            num = link[num]
        require(size is None or len(ids) * width >= size)
        return ids

    def chain(self, num, size, *, cap=LIMIT):
        ids = self.claim_chain(num, size, cap=cap)
        return b"".join(
            self.data[(i + 1) * self.width : (i + 2) * self.width] for i in ids
        )[:size]

    def blocks(self, index):
        remaining = self.entries[index][-1]
        small = remaining < 4096
        data, width = (self.mini, 64) if small else (self.data, self.width)
        buf = bytearray()
        for num in self.chains[index]:
            start = (num + int(not small)) * width
            count = min(width, remaining)
            buf.extend(data[start : start + count])
            remaining -= count
            if len(buf) == BLOCK:
                yield bytes(buf)
                buf.clear()
        require(remaining == 0)
        if buf:
            yield bytes(buf)


def _unpack(chunks, out, limit):
    decoder = zlib.decompressobj()
    h = hashlib.sha256()
    size = 0
    prefix = bytearray()
    try:
        for chunk in chunks:
            require(not decoder.eof)
            while chunk:
                decoded = decoder.decompress(chunk, min(BLOCK, limit - size + 1))
                require(not decoder.unused_data and size + len(decoded) <= limit)
                chunk = decoder.unconsumed_tail
                if len(prefix) < 24:
                    prefix.extend(decoded[: 24 - len(prefix)])
                h.update(decoded)
                require(out.write(decoded) == len(decoded))
                size += len(decoded)
    except zlib.error as exc:
        raise BackupError("invalid company stream") from exc
    require(decoder.eof and not decoder.unused_data and not decoder.unconsumed_tail)
    require(PAGE <= size <= limit and size % PAGE == 0)
    require(struct.unpack_from("<II", prefix, 16) == (3, 0xDA7ABA5E))
    return size, h.digest()


def inflate(stream):
    # Small in-memory test helper. File imports always use the streaming path.
    out = io.BytesIO()
    _unpack([stream], out, LIMIT)
    return out.getvalue()


def _bundle(archive, path, source_digest):
    """Store logical streams as private blobs, never as archive-supplied paths."""
    with closing(sqlite3.connect(path)) as db, db:
        os.chmod(path, 0o600)
        db.execute("CREATE TABLE manifest(version INTEGER, source_sha256 TEXT)")
        db.execute("INSERT INTO manifest VALUES (1,?)", (source_digest,))
        db.execute(
            "CREATE TABLE entries(id INTEGER PRIMARY KEY,parent INTEGER,kind INTEGER,name TEXT,raw BLOB)"
        )
        for i, (name, kind, _, _, size) in archive.entries.items():
            db.execute(
                "INSERT INTO entries VALUES (?,?,?,?,zeroblob(?))",
                (i, archive.parents.get(i), kind, name, size if kind == 2 else 0),
            )
            if kind == 2 and size:
                with db.blobopen("entries", "raw", i) as blob:
                    for part in archive.blocks(i):
                        blob.write(part)


def _verify_bundle(archive, path, source_digest):
    """Reopen the candidate after review and compare it to the source streams."""
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        require(db.execute("PRAGMA integrity_check").fetchall() == [("ok",)])
        require(db.execute("SELECT * FROM manifest").fetchall() == [(1, source_digest)])
        require(
            db.execute("SELECT count(*) FROM entries").fetchone()
            == (len(archive.entries),)
        )
        for i, (name, kind, _, _, size) in archive.entries.items():
            require(
                db.execute(
                    "SELECT parent,kind,name,length(raw) FROM entries WHERE id=?", (i,)
                ).fetchone()
                == (archive.parents.get(i), kind, name, size if kind == 2 else 0)
            )
            if kind == 2 and size:
                with db.blobopen("entries", "raw", i, readonly=True) as blob:
                    for part in archive.blocks(i):
                        require(blob.read(len(part)) == part)
                    require(not blob.read(1))


@contextmanager
def company(source, *, destination=None, bundle=None, limit=LIMIT):
    """Yield a private temporary QBW and aggregate wrapper evidence only."""
    require(type(limit) is int and LIMIT <= limit <= MAX_BACKUP)
    parent = None
    if bundle is not None:
        require(destination is None and bundle.name.lower().endswith(".qbb.sqlite"))
        parent = bundle.parent
    if destination is not None:
        require(destination.suffix.lower() == ".qbw")
        parent = destination.parent
    with tempfile.TemporaryDirectory(dir=parent, prefix="qbb-") as d:
        copy = Path(d) / "source.bin"
        source_digest, size = snapshot(source, copy, limit=limit)
        require(size >= 512)
        staged = Path(d) / "company.qbw"
        private = Path(d) / "backup.sqlite"
        with ExitStack() as snapshot_files:
            src = snapshot_files.enter_context(copy.open("rb"))
            raw = snapshot_files.enter_context(
                mmap.mmap(src.fileno(), 0, access=mmap.ACCESS_READ)
            )
            archive = Container(raw, limit=limit, eager=False)
            require(archive.streams[HEADER].startswith(PREFIX))
            with os.fdopen(
                os.open(staged, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600), "wb"
            ) as out:
                total, digest = _unpack(
                    archive.blocks(archive.streams[COMPANY]), out, limit
                )
            if bundle is not None:
                _bundle(archive, private, source_digest)
            report = dict(
                format="qbb-zlib-preview-v1",
                backup_bytes=size,
                company_bytes=total,
                company_pages=total // PAGE,
                sector_bytes=archive.width,
                auxiliary_bytes=archive.auxiliary_bytes,
                auxiliary_streams_omitted=archive.auxiliary if bundle is None else 0,
                auxiliary_streams_preserved=(
                    archive.auxiliary if bundle is not None else 0
                ),
                restored=False,
                native_compatible=False,
                postable=False,
            )
            if bundle is None:
                del archive
                snapshot_files.close()
            else:
                sizes = [archive.entries[i][-1] for i in archive.chains]
                report["bundle"] = dict(
                    directory_entries=len(archive.entries),
                    streams=len(sizes),
                    empty_streams=sizes.count(0),
                    logical_bytes=sum(sizes),
                )
            with staged.open("rb") as f:
                require(hashlib.file_digest(f, "sha256").digest() == digest)
            yield staged, report
            with staged.open("rb") as f:
                require(hashlib.file_digest(f, "sha256").digest() == digest)
            if bundle is not None:
                _verify_bundle(archive, private, source_digest)

        if destination is not None:
            os.link(staged, destination)
        elif bundle is not None:
            os.link(private, bundle)


def inspect(source, *, destination=None, sa17=False, bundle=None, limit=LIMIT):
    dest = Path(destination) if destination is not None else None
    if dest is not None:
        require(dest.suffix.lower() == ".qbw" and not sa17)
    if sa17:
        require(limit == LIMIT and bundle is None)
        from sa17_preview import preview
    with company(
        source,
        destination=dest,
        bundle=Path(bundle) if bundle is not None else None,
        limit=limit,
    ) as (path, report):
        if sa17:
            report["reader"] = {k: v for k, v in preview(path).items() if k != "sha256"}
        return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("backup", type=Path)
    parser.add_argument(
        "--max-mib",
        type=int,
        default=64,
        help="64 to 512 MiB each for container and extracted company",
    )
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument(
        "--bundle",
        type=Path,
        help="new private .qbb.sqlite file retaining every raw stream",
    )
    modes.add_argument(
        "--extract", type=Path, help="new private .qbw file, wrapper validation only"
    )
    modes.add_argument(
        "--sa17", action="store_true", help="also run the optional SA17 preview"
    )
    args = parser.parse_args()
    try:
        result = inspect(
            args.backup,
            destination=args.extract,
            sa17=args.sa17,
            bundle=args.bundle,
            limit=args.max_mib * 1024 * 1024,
        )
    except (OSError, ValueError, ImportError, RuntimeError, sqlite3.Error):
        parser.exit(
            1,
            "Backup inspection refused. Check format, limits, dependencies and destination.\n",
        )
    print(json.dumps(result, sort_keys=True))
    if args.sa17 and result["reader"]["reconciled"] is not True:
        parser.exit(1)


if __name__ == "__main__":
    main()
