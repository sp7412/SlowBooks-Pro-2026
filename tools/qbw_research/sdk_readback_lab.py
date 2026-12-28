"""Build two variants of the pinned public generator in a private temporary tree."""

import argparse
from datetime import date
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import tempfile

import desktop_readback
from quickbooks_validation import require
from sdk_export import Journal
import sdk_readback

SCENARIO = Path("rust/qbw-synthetic/src/company/books/one_currency.rs")
ORIGINAL = "fec23d1d5aefce3479fd0fd528d4f1a110e6110fde9680927e4199d69782c65b"


def _journal(source):
    # Extend only the public one_currency scenario. Reuse its line helper so
    # normalization, derived tables and the binary come from the Rust generator.
    start = source.index("fn journals()")
    end = source.index("fn ", source.index("sharing(&shared, lines)", start))
    existing = source[start:end]
    new = (
        existing.replace("=> 100,", "=> 600,")
        .replace("=> 101,", "=> 601,")
        .replace("=> 102,", "=> 602,")
        .replace("=> 10,", "=> 12,")
    )
    new = (
        new.replace('"1"', '"SB0001"')
        .replace("500.00", "12.32")
        .replace('"memo" => "Opening balance",', "")
        .replace('"trans_num" => 1', '"trans_num" => 6')
    )
    variants = existing.replace("fn journal", "fn old_journal") + new.replace(
        "fn journal", "fn new_journal"
    )
    for name in ("journals", "journal_lines"):
        variants += (
            f"fn {name}() -> Vec<Values> {{ [old_{name}(),new_{name}()].concat() }}\n"
        )
    result = source[:start] + variants + source[end:]
    return result.replace('"505.00"', '"517.32"').replace(
        '"-120.00", "ending_balance_home_amt" => "-120.00"',
        '"-132.32", "ending_balance_home_amt" => "-132.32"',
    )


def run(checkout, fixtures):
    data = (checkout / SCENARIO).read_bytes()
    require(hashlib.sha256(data).hexdigest() == ORIGINAL, "wrong public scenario")
    source = data.decode()
    original = fixtures / "one_currency.qbw"
    with tempfile.TemporaryDirectory() as root:
        work = Path(root) / "src"
        shutil.copytree(checkout, work, ignore=shutil.ignore_patterns("target", ".git"))

        def build(name, variant):
            (work / SCENARIO).write_text(variant, encoding="utf8")
            out = work.parent / name
            subprocess.run(
                [
                    "cargo",
                    "+1.94.0",
                    "run",
                    "--locked",
                    "--offline",
                    "-p",
                    "qbw-synthetic",
                    "--example",
                    "fixtures",
                    "--",
                    str(out),
                ],
                cwd=work,
                check=True,
            )
            return out / "one_currency.qbw"

        renamed = build("renamed", source.replace("Ada Stores", "Ada Market"))
        posted = build("posted", _journal(source))
        result = desktop_readback.compare(original, renamed)
        delta = result["differences"]
        require(
            not result["matching"]
            and delta["row"] == dict(affected_tables=1, missing=1, additional=1)
            and delta["party"] == dict(missing=1, additional=1)
            and not any(
                d["missing"] or d["additional"]
                for k, d in delta.items()
                if k not in ("row", "party")
            ),
            "missed rename",
        )
        before = sdk_readback.project(original)
        after = sdk_readback.project(posted)
        batch = (
            Journal(
                date(2024, 1, 2),
                "SB0001",
                (("Debit", "A", 1232), ("Credit", "B", 1232)),
                (("A", "Bank"), ("B", "Income")),
            ),
        )
        plan = sdk_readback.expected(before, batch, dict(A="Checking", B="Sales"))
        sdk_readback.check(before, after, plan)
    return dict(
        native_journal_additions=1,
        changed_customer_rows=1,
        simulated=True,
        desktop_verified=False,
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("checkout", type=Path)
    parser.add_argument("fixtures", type=Path)
    args = parser.parse_args()
    print(json.dumps(run(args.checkout, args.fixtures), sort_keys=True))
