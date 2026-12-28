"""Run SQL Anywhere 11 utilities on a disposable control or synthetic candidate.

Uses an isolated licensed lab installation. No recovery, forced starts,
interactive SQL, custom connection strings, production companies or upgrades.
Utility exit codes alone cannot establish Desktop compatibility.
"""
import argparse
import getpass
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import struct
import subprocess
import tempfile


class LabError(ValueError):
    """Fixed, non-sensitive error messages only."""


def _digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def _stamp(path):
    st = path.stat()
    if path.is_symlink() or not path.is_file() or st.st_nlink != 1:
        raise LabError("expected private single-link database")
    return st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns, _digest(path)


def _geometry(path):
    """Independent comparisons with the research profile, never a parser gate."""
    size = path.stat().st_size
    if not size or size % 4096:
        raise LabError("expected whole 4096-byte pages")
    with path.open("rb") as stream:
        header = stream.read(4096)
    return {
        "pages_4k": size // 4096,
        "primary_magic_matches": struct.unpack_from("<II", header, 0x10) == (3, 0xDA7ABA5E),
        "version_words_match": struct.unpack_from("<HH", header, 0x18) == (201, 12),
        "page_count_matches": struct.unpack_from("<I", header, 0x1C)[0] == size // 4096,
        "secondary_magic_matches": struct.unpack_from("<I", header, 0x2B8)[0] == 0xDA7ABA5E,
        "signature_at_0x2c4": header.startswith(b"Sybase Inc., Copyright (c)20", 0x2C4),
    }


def _run(tool, directory, options, label):
    # SQL Anywhere's @environment-variable option keeps passwords off argv.
    env = os.environ.copy()
    env.pop("SQLCONNECT", None)
    env["PATH"] = str(tool.parent) + os.pathsep + env.get("PATH", "")
    env["QBW_LAB_OPTIONS"] = options
    try:
        result = subprocess.run(
            [str(tool), "@QBW_LAB_OPTIONS"], cwd=directory, env=env,
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL, timeout=600, check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        raise LabError(label + " unavailable or timed out") from None
    if result.returncode:
        raise LabError(label + " returned a failure status")


def probe(bin_dir, candidate=None, *, uid=None, password=None, sha256=None):
    """Create a fresh engine control, or validate a copy with supplied lab access."""
    root = Path(bin_dir)
    if not root.is_absolute() or not root.is_dir():
        raise LabError("expected an absolute SQL Anywhere 11 utility directory")
    tools = {}
    for name in ("dbeng11", "dbvalid", "dbinit"):
        tool = root / (name + (".exe" if os.name == "nt" else ""))
        if not tool.is_file() or not os.access(tool, os.X_OK):
            raise LabError("missing executable " + name)
        tools[name] = tool
    if candidate is not None:
        source = Path(candidate)
        if source.suffix.lower() != ".qbw" or source.is_symlink() or not source.is_file():
            raise LabError("expected a regular synthetic candidate")
        if not all(isinstance(s, str) and re.fullmatch(r"[A-Za-z0-9_.-]+", s)
                   for s in (uid, password)):
            raise LabError("missing or unsupported lab credentials")
        original = _stamp(source)
        if sha256 is not None and sha256 != original[-1]:
            raise LabError("candidate digest mismatch")
    elif sha256 is not None:
        raise LabError("digest requires a candidate")
    elif uid is not None or password is not None:
        raise LabError("control credentials are generated locally")
    else:
        uid, password = "LabOwner", secrets.token_hex(16)

    with tempfile.TemporaryDirectory(prefix="sa11-") as temp:
        directory = Path(temp).resolve()
        if directory.drive.startswith(chr(92) * 2) or not re.fullmatch(
                r"[A-Za-z0-9_.: /\\-]+", str(directory)):
            raise LabError("use a simple local temporary directory")
        if candidate is None:
            work = directory / "control.db"
            _run(tools["dbinit"], directory,
                 f"-dba {uid},{password} -p 4096 -s -t control.log "
                 "-z 1252LATIN1 -zn UCA control.db", "control initialization")
        else:
            work = directory / "candidate.qbw"
            shutil.copyfile(source, work)
            if work.samefile(source) or _digest(work) != original[-1]:
                raise LabError("staging failed")
        if work.is_symlink() or not work.is_file():
            raise LabError("missing database")
        geometry = _geometry(work)
        before = _stamp(work)
        # DBF alone could attach to the default local server. Give every
        # invocation its own unpredictable local personal server and database.
        for label, flag in (("table and index validation", ""), ("page ownership", "-d")):
            name = "lab" + secrets.token_hex(12)
            connection = (f"START=dbeng11 -r -xd;ENG={name};DBN={name};DBF={work};"
                          f"UID={uid};PWD={password};ASTOP=YES")
            _run(tools["dbvalid"], directory, f'-c "{connection}" {flag}', label)
            if _stamp(work) != before:
                raise LabError("database changed during validation")
        if candidate is not None and _stamp(source) != original:
            raise LabError("candidate changed during validation")
    return {
        "mode": "engine-created-control" if candidate is None else "synthetic-candidate-copy",
        "geometry": geometry,
        "candidate_sha256": original[-1] if candidate is not None else None,
        "expected_digest_checked": sha256 is not None,
        "dbvalid_default_exit": 0, "dbvalid_d_exit": 0,
        "utility_warnings_reviewed": False, "desktop_compatibility_verified": False,
        "postable": False,
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bin-dir", required=True, type=Path)
    parser.add_argument("--candidate", type=Path, help="authorized disposable synthetic QBW only")
    parser.add_argument("--sha256", help="pin candidate to the writer's lowercase SHA-256")
    args = parser.parse_args(argv)
    try:
        if args.candidate:
            if input("Enter SYNTHETIC to confirm this is a disposable lab candidate: ") != "SYNTHETIC":
                raise LabError("candidate authorization missing")
            report = probe(args.bin_dir, args.candidate, uid=input("Authorized lab user: "),
                           password=getpass.getpass("Lab password: "), sha256=args.sha256)
        else:
            report = probe(args.bin_dir, sha256=args.sha256)
    except (LabError, OSError, EOFError) as exc:
        report = {"failure": str(exc) if isinstance(exc, LabError) else "lab IO failure",
                  "desktop_compatibility_verified": False, "postable": False}
        print(json.dumps(report, sort_keys=True))
        return 1
    print(json.dumps(report, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
