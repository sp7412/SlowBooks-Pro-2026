"""Run the patched QBW research suites without applying patches or installing packages."""
import argparse
import importlib.util
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
from xml.etree import ElementTree


# Check the patch endpoints and the cross-suite imports before test collection.
REQUIRED = {
    "generator": (
        "qbsynth/__init__.py", "qbsynth/fileio.py", "qbsynth/qbw/discovery_writer.py",
        "tests/test_generator_regressions.py", "tests/test_discovery_writer.py",
    ),
    "tools": (
        "decoder/bitmap11.py", "decoder/check11.py", "decoder/dbspace11.py",
        "decoder/discovery11.py", "decoder/export11.py", "decoder/fill11.py",
        "decoder/forward11.py", "decoder/ledger11.py", "decoder/page11.py",
        "decoder/reports11.py", "decoder/rowpage11.py", "decoder/schema11.py",
        "decoder/sector7.py", "tests/test_decoder_performance.py",
        "tests/test_decoder_integrity.py", "tests/test_bootstrap_allocation.py",
        "tests/test_discovery_variants.py",
    ),
    "research": (
        "qbw_research.py", "verified_export.py", "verify_discovery.py", "native_company_writer.py",
        "test_qbw_research.py", "test_verified_export.py", "test_verify_discovery.py",
        "test_native_company_writer.py",
    ),
    "bridge": ("qbw_bridge.py", "test_bridge.py"),
}


def preflight(paths):
    issues = []
    if importlib.util.find_spec("pytest") is None:
        issues.append(f"install pytest for {sys.executable} to run the generator and bridge")
    for name, directory in paths.items():
        missing = [f for f in REQUIRED[name] if not (directory/f).is_file()]
        if missing:
            issues.append(f"--{name} {directory} is missing {', '.join(missing)}")
    return issues


def counts(report, stderr):
    """Read pytest's machine report or the unittest result stream."""
    if report is not None:
        cases = list(ElementTree.parse(report).iter("testcase"))
        return len(cases), sum(c.find("skipped") is not None for c in cases)
    total = re.findall(r"^Ran (\d+) tests? in ", stderr, re.MULTILINE)
    if len(total) != 1:
        raise ValueError("missing or ambiguous unittest summary")
    skipped = re.findall(r"^(?:OK|FAILED) \(.*?skipped=(\d+)", stderr, re.MULTILINE)
    return int(total[0]), sum(map(int, skipped))


def run_suite(name, cwd, env, tmp):
    report = None
    if name in ("generator", "bridge"):
        report = tmp / (name + ".xml")
        args = ["pytest", "-q", "-ra", "--color=no", "-p", "no:cacheprovider",
                f"--junitxml={report}", "tests" if name == "generator" else "."]
    else:
        args = ["unittest", "discover", "-v", "-s", "tests" if name == "decoder" else "."]
    print(f"Running {name} in {cwd}", flush=True)
    try:
        result = subprocess.run([sys.executable, "-m", *args], cwd=cwd, env=env,
                                capture_output=True, text=True, errors="replace")
        try:
            total, skipped = counts(report, result.stderr)
        except (OSError, ElementTree.ParseError, ValueError) as exc:
            print(f"{name} could not read test counts ({exc})", file=sys.stderr)
            total, skipped = 0, 0
        print(f"{name} ran {total} tests, {skipped} skipped, exit {result.returncode}", flush=True)
        if result.returncode or skipped or not total:
            print(result.stdout, result.stderr, file=sys.stderr)
            return 0
        return total
    except OSError as exc:
        print(f"{name} could not start ({exc})", file=sys.stderr)
        return 0


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--generator", required=True, type=Path, help="patched parent of qbsynth/")
    parser.add_argument("--tools", required=True, type=Path, help="patched parent of decoder/")
    parser.add_argument("--research", type=Path, default=Path(__file__).resolve().parent,
                        help="directory containing the research tests (defaults to this script's parent)")
    bridge = parser.add_mutually_exclusive_group(required=True)
    bridge.add_argument("--bridge", type=Path, help="directory containing qbw_bridge.py")
    bridge.add_argument("--without-bridge", action="store_true", help="explicitly omit the bridge suite")
    args = parser.parse_args(argv)
    paths = {k: getattr(args, k).resolve() for k in REQUIRED if getattr(args, k) is not None}
    issues = preflight(paths)
    if issues:
        print("QBW test prerequisites missing", *issues,
              "Check the supplied roots and apply the generator and decoder patches in README order.",
              sep="\n  ", file=sys.stderr)
        return 2

    decoder = paths["tools"] / "decoder"
    env = dict(os.environ, PYTHONPATH=os.pathsep.join(map(str, (paths["research"], paths["generator"], decoder))),
               QBW_DECODER_DIR=str(decoder), PYTHONHASHSEED="0", PYTHONDONTWRITEBYTECODE="1",
               PYTEST_DISABLE_PLUGIN_AUTOLOAD="1", PYTEST_ADDOPTS="", PYTEST_PLUGINS="", PYTHONUTF8="1")
    suites = {"generator": paths["generator"], "decoder": paths["tools"], "research": paths["research"]}
    if args.bridge:
        suites["bridge"] = paths["bridge"]
    else:
        print("Bridge omitted by --without-bridge")
    with tempfile.TemporaryDirectory(prefix="qbw-tests-") as tmp:
        results = {name: run_suite(name, cwd, env, Path(tmp)) for name, cwd in suites.items()}
    failed = [name for name, total in results.items() if not total]
    if failed:
        print("Failed, skipped or empty suites: " + ", ".join(failed), file=sys.stderr)
        return 1
    print(f"Passed {sum(results.values())} tests across {len(suites)} suites with no skips")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
