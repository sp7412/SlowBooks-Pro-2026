"""Prepare trusted external packages in a new private lab, never in-place.

Run from outside the external source trees. No downloads or archive extraction.
The public repository carries only patches, not privately supplied packages.
"""

import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
from time import perf_counter

ROOT = Path(__file__).resolve().parent
PATCHES = ROOT / "patches"
GEN = ("qbsynth-1.1.0", "qbsynth-native-discovery-writer")
TOOLS = tuple(
    "qbw-native-decoder-" + name
    for name in (
        "performance",
        "integrity",
        "compressed-header",
        "system-rows",
        "bootstrap-allocation",
        "discovery",
        "exclusive-output",
    )
)
LEGACY_EIGHT_CATALOG = {
    "small": (11245, 121536, 249, 72, 12069, 1, 3),
    "large": (298190, 3253212, 4283, 854, 299014, 2, 2),
}
LEGACY_LARGE_SHA = "1495b82131085a49f5baf80bfbc90af1e8bb51737021e4b67726936128bfaff2"


EXPECTED = {
    "small": dict(rows=11245, cells=121536, pages=250, index_pages=73, regional_maps=1),
    "large": dict(
        rows=298190,
        cells=3253212,
        pages=4284,
        index_pages=855,
        index_entries=299035,
        regional_maps=2,
    ),
}
LARGE_SHA = "ab941bd9c44959753f64f9b59feecab59d14f15ea2016706b216e1f25d111996"
REBUILT_SHA = "0633db17a90a1542c9552241c402d04509444eb20e349df555d1ff278f712111"


class LabError(ValueError):
    pass


def apply(root, patch, reverse=False):
    args = ["git", "apply", *(["--reverse"] if reverse else [])]
    for flags in (["--check"], []):
        result = subprocess.run(
            [*args, *flags, str(patch)],
            cwd=root,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        if result.returncode:
            return False
    return True


def prepare(source, destination, patches):
    """Identify the unique reversible prefix, then patch only a disposable copy."""
    if destination.resolve().is_relative_to(source.resolve()):
        raise LabError("source contains private lab")
    if any(p.is_symlink() for p in source.rglob("*")):
        raise LabError("use extracted sources without symbolic links")
    ignore = shutil.ignore_patterns(
        ".git",
        ".venv",
        "__pycache__",
        ".pytest_cache",
        "*.qbw",
        "*.QBW",
        "*.sqlite",
        "*.pyc",
    )
    # Later patches can overlap earlier ones. Prove the prefix by undoing it
    # in reverse order on a scratch tree, then checking the entire chain.
    matches = []
    for length in range(len(patches) + 1):
        with tempfile.TemporaryDirectory(dir=destination.parent) as tmp:
            probe = Path(tmp) / "probe"
            shutil.copytree(source, probe, ignore=ignore)
            if all(apply(probe, p, True) for p in reversed(patches[:length])) and all(
                apply(probe, p) for p in patches
            ):
                matches.append(length)
    if len(matches) != 1:
        raise LabError("ambiguous or incompatible source and patch sequence")
    shutil.copytree(source, destination, ignore=ignore)
    for patch in patches[matches[0] :]:
        if not apply(destination, patch):
            raise LabError(f"failed patch {patch.name}")
    return matches[0]


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def check_result(size, summary, comparison, candidate, *, rebuilt=False):
    expected = dict(
        EXPECTED[size],
        tables=30,
        system_tables=9,
        indexes=38,
        data_indexes=29,
        long_pages=2,
        free_pages=12,
        max_depth=2,
    )
    if (
        any(summary.get(k) != v for k, v in expected.items())
        or comparison.get("records") != expected["rows"]
        or comparison.get("cells") != expected["cells"]
        or comparison.get("tables") != 30
        or comparison.get("record_multiset_match") is not True
        or comparison.get("allocation_report", {}).get("complete_catalog_map_pairs")
        != 39
        or summary.get("record_multiset_match") is not True
        or summary.get("engine_verified") is not False
        or candidate.stat().st_size != expected["pages"] * 4096
        or digest(candidate) != summary["sha256"]
        or (
            size == "large"
            and summary["sha256"] != (REBUILT_SHA if rebuilt else LARGE_SHA)
        )
    ):
        raise LabError(f"{size} baseline mismatch")


def check_legacy(size, summary, comparison, candidate):
    expected = dict(
        zip(
            (
                "rows",
                "cells",
                "pages",
                "index_pages",
                "index_entries",
                "regional_maps",
                "catalog_passes",
            ),
            LEGACY_EIGHT_CATALOG[size],
            strict=True,
        ),
        tables=30,
        system_tables=8,
        indexes=37,
        data_indexes=29,
        long_pages=2,
        free_pages=12,
        max_depth=2,
    )
    if (
        any(summary.get(k) != v for k, v in expected.items())
        or comparison.get("records") != expected["rows"]
        or comparison.get("cells") != expected["cells"]
        or comparison.get("record_multiset_match") is not True
        or comparison.get("allocation_report", {}).get("complete_catalog_map_pairs")
        != 38
        or candidate.stat().st_size != expected["pages"] * 4096
        or digest(candidate) != summary["sha256"]
        or (size == "large" and summary["sha256"] != LEGACY_LARGE_SHA)
    ):
        raise LabError(f"{size} eight-catalog baseline mismatch")


def run_lab(lab, bridge=None, benchmark=False, legacy=None):
    gen, tools = lab / "generator", lab / "tools"
    decoder = tools / "decoder"
    env = dict(
        os.environ,
        QBW_DECODER_DIR=str(decoder),
        PYTHONPATH=os.pathsep.join(map(str, (gen, decoder, ROOT))),
    )

    def run(name, cwd, *args):
        start = perf_counter()
        with (lab / (name + ".log")).open("xb") as log:
            result = subprocess.run(
                [sys.executable, *args],
                cwd=cwd,
                env=env,
                stdout=log,
                stderr=subprocess.STDOUT,
            )
        if result.returncode:
            raise LabError(f"{name} failed, review private log")
        seconds = perf_counter() - start
        print(json.dumps(dict(step=name, seconds=seconds)), flush=True)
        return seconds

    options = ["--bridge", bridge] if bridge else ["--without-bridge"]
    run(
        "suites",
        lab,
        ROOT / "run_qbw_tests.py",
        "--generator",
        gen,
        "--tools",
        tools,
        *options,
    )
    if not bridge:
        print("INCOMPLETE: integration bridge not supplied", file=sys.stderr)
    if benchmark:
        for size in EXPECTED:
            run(size + "-generate", lab, tools / "bench/generate.py", lab, size)
            source = lab / (size + ".sqlite")
            candidate = lab / (size + "-fresh.qbw")
            out = lab / (size + "-read.sqlite")
            before = digest(source)
            if legacy:
                old = lab / (size + "-legacy.qbw")
                old_db = lab / (size + "-legacy.sqlite")
                run(
                    size + "-legacy",
                    lab,
                    legacy / "native_company_writer.py",
                    source,
                    old,
                    "--id-indexes",
                    "--seed",
                    "1",
                    "--created-at",
                    "2026-01-01T00:00",
                )
                run(
                    size + "-legacy-reader",
                    lab,
                    decoder / "qbw2012.py",
                    old,
                    old_db,
                    "--research-fixture",
                )
                run(
                    size + "-legacy-verify",
                    lab,
                    ROOT / "verify_discovery.py",
                    source,
                    old_db,
                )
                check_legacy(
                    size,
                    json.loads((lab / (size + "-legacy.log")).read_text()),
                    json.loads((lab / (size + "-legacy-verify.log")).read_text()),
                    old,
                )
                run(
                    size + "-legacy-accounting",
                    lab,
                    ROOT / "benchmark_accounting.py",
                    old_db,
                    size,
                )
                run(
                    size + "-legacy-trees", lab, ROOT / "verify_company_indexes.py", old
                )
            seconds = run(
                size + "-writer",
                lab,
                ROOT / "native_company_writer.py",
                source,
                candidate,
                "--id-indexes",
                "--seed",
                "1",
                "--created-at",
                "2026-01-01T00:00",
            )
            run(
                size + "-reader",
                lab,
                decoder / "qbw2012.py",
                candidate,
                out,
                "--research-fixture",
            )
            run(size + "-verify", lab, ROOT / "verify_discovery.py", source, out)
            run(
                size + "-writer-accounting",
                lab,
                ROOT / "benchmark_accounting.py",
                out,
                size,
            )
            summary = json.loads((lab / (size + "-writer.log")).read_text())
            comparison = json.loads((lab / (size + "-verify.log")).read_text())
            check_result(size, summary, comparison, candidate)
            run(
                size + "-preview",
                lab,
                ROOT / "slowbooks_preview.py",
                source,
                candidate,
                lab / (size + "-preview.json"),
            )
            run(size + "-trees", lab, ROOT / "verify_company_indexes.py", candidate)
            rebuilt = lab / (size + "-rebuilt.qbw")
            again = lab / (size + "-again.sqlite")
            run(
                size + "-rebuild",
                lab,
                ROOT / "rebuild_company.py",
                candidate,
                rebuilt,
                "--seed",
                "173",
                "--created-at",
                "2026-01-02T00:00",
            )
            run(
                size + "-again",
                lab,
                decoder / "qbw2012.py",
                rebuilt,
                again,
                "--research-fixture",
            )
            run(size + "-recheck", lab, ROOT / "verify_discovery.py", source, again)
            run(
                size + "-rebuilt-accounting",
                lab,
                ROOT / "benchmark_accounting.py",
                again,
                size,
            )
            rebuilt_summary = json.loads((lab / (size + "-rebuild.log")).read_text())
            check_result(
                size,
                rebuilt_summary,
                json.loads((lab / (size + "-recheck.log")).read_text()),
                rebuilt,
                rebuilt=True,
            )
            if (
                rebuilt_summary.get("source_sha256") != digest(candidate)
                or rebuilt_summary.get("physical_bytes_changed") is not True
                or rebuilt_summary.get("logical_schema_match") is not True
                or rebuilt_summary.get("indexes_verified") is not True
            ):
                raise LabError("fresh reconstruction evidence failed")
            if size == "large":
                run("links", lab, ROOT / "benchmark_company_links.py", source)
                links = json.loads((lab / "links.log").read_text())
                if (
                    links["rows"],
                    links["foreign_values_checked"],
                    links["indexes"],
                    links["index_pages"],
                ) != (108440, 81535, 17, 683):
                    raise LabError("link coverage changed")
            if size == "small":
                run("matrix", lab, ROOT / "verify_discovery_matrix.py", source)
            if digest(source) != before:
                raise LabError("source changed")
            print(
                json.dumps(
                    dict(
                        size=size,
                        bytes=candidate.stat().st_size,
                        writer_pages_per_second=summary["pages"] / seconds,
                        writer_records_per_second=summary["rows"] / seconds,
                        **{k: v for k, v in summary.items() if k.endswith("_seconds")},
                        catalog_passes=summary["catalog_passes"],
                        source_unchanged=True,
                    )
                )
            )
    print("Review suites.log for counts before reporting results.")
    return 0 if bridge else 2


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("generator", type=Path)
    parser.add_argument("tools", type=Path)
    parser.add_argument("--bridge", type=Path)
    parser.add_argument(
        "--legacy-research",
        type=Path,
        help="optional trusted eight-catalog tools/qbw_research at a9f33393 for --benchmark",
    )
    parser.add_argument("--test", action="store_true")
    parser.add_argument("--benchmark", action="store_true")
    args = parser.parse_args()
    if (
        not (args.generator / "qbsynth").is_dir()
        or not (args.tools / "decoder").is_dir()
    ):
        parser.error("provide extracted qbw_synth and qbw_tools roots")
    if args.legacy_research and (
        not args.benchmark
        or not (args.legacy_research / "native_company_writer.py").is_file()
    ):
        parser.error(
            "legacy benchmark needs --benchmark and eight-catalog research root"
        )
    if args.bridge and not args.bridge.is_dir():
        parser.error("missing integration root")
    lab = Path(tempfile.mkdtemp(prefix="qbw-lab-")).resolve()
    print("Private lab", lab, flush=True)
    if (lab / ".git").exists() or any((p / ".git").exists() for p in lab.parents):
        parser.error("use a temporary directory outside Git")
    for label, source, stems in (
        ("generator", args.generator, GEN),
        ("tools", args.tools, TOOLS),
    ):
        prefix = prepare(source, lab / label, [PATCHES / (s + ".patch") for s in stems])
        print(label, "already patched", prefix, "of", len(stems))
    if args.test or args.benchmark:
        return run_lab(
            lab,
            args.bridge.resolve() if args.bridge else None,
            args.benchmark,
            args.legacy_research.resolve() if args.legacy_research else None,
        )
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (LabError, OSError, json.JSONDecodeError) as exc:
        sys.exit(str(exc) if isinstance(exc, LabError) else "Lab setup or report error")
