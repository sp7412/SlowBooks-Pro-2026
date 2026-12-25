"""Verify the pinned 2xf-org/qbw fixtures. See SA17.md. No production input."""

import argparse
from collections import Counter
from hashlib import sha256
from importlib.metadata import version
import json
from pathlib import Path
import warnings

from sa17_preview import PreviewError, _cents, open_verified, preview, require

# Independent expectations from the public synthetic scenario in
# rust/qbw-synthetic/src/company/books/one_currency.rs at 6d2b35fd.
# Transaction ID, first account, second account, first signed amount in cents.
SCENARIO = [
    (100, 1, 10, 50000),
    (200, 7, 15, -6000),
    (300, 1, 7, -4500),
    (400, 3, 12, 12000),
    (500, 1, 3, 5000),
]


def _expected(company):
    expected = Counter()
    for txn, first, second, amount in SCENARIO:
        expected[txn, txn + 1, first, amount] += 1
        expected[txn, txn + 2, second, -amount] += 1
    with company.ledger_arrow() as batches:
        observed = Counter(
            (
                row["transaction_id"],
                row["line_id"],
                row["account_id"],
                _cents(row["home_amount"]),
            )
            for batch in batches
            for row in batch.to_pylist()
        )
    require(observed == expected, "fixture_ledger")
    links = Counter(
        (txn, link.transaction_id, _cents_from_money(link.amount))
        for txn, *_ in SCENARIO
        for link in company.links(txn).links
        if link.relation == "applied to"
    )
    require(links == Counter([(300, 200, 4500), (500, 400, 5000)]), "fixture_links")


def _cents_from_money(money):
    from decimal import Decimal

    return _cents(Decimal(money.amount))


def _second(path, report, primary):
    require(version("openqbw") == "0.2.0", "second_reader_version")
    import openqbw

    with warnings.catch_warnings(record=True) as records:
        warnings.simplefilter("always")
        reader = openqbw.open(str(path))
        tables = reader.tables()
        secondary = {table.name.casefold() for table in tables}
    invoice = {"abmc_invoice_header", "abmc_invoice_lineitem"}
    return dict(
        pages_match=reader.page_count == report["pages"],
        table_count=len(tables),
        only_in_qbw=len(primary - secondary),
        only_in_openqbw=len(secondary - primary),
        shared_tables=len(primary & secondary),
        duplicate_names=len(tables) - len(secondary),
        invoice_tables_agree=invoice <= (primary & secondary),
        table_counts_match=len(tables) == report["tables"],
        warnings=len(records),
        complete_agreement_proven=False,
    )


def run(root, second_reader=False):
    paths = [
        root / name
        for name in (
            "one_currency.qbw",
            "books.qbw",
            "damaged_books.qbw",
            "not_a_company.db",
        )
    ]
    clean, disputed, damaged, unrelated = paths
    before = [sha256(path.read_bytes()).digest() for path in paths]
    with open_verified(clean) as (company, report):
        require(
            (
                report["pages"],
                report["tables"],
                report["accounts"],
                report["transactions"],
                report["posting_lines"],
                report["applications"],
                report["comparisons"],
            )
            == (79, 101, 7, 5, 10, 2, 13),
            "fixture_counts",
        )
        _expected(company)
        primary = {name.casefold() for name in company.table_names()}
    status = preview(disputed)
    require(
        not status["reconciled"]
        and status["unexplained"] == 1
        and status["multicurrency"],
        "fixture_dispute",
    )
    for path, expected in [
        (disputed, "projection_unverified"),
        (damaged, "partial_read"),
        (unrelated, "read_failed"),
    ]:
        try:
            with open_verified(path):
                raise PreviewError("unexpected_acceptance")
        except PreviewError as exc:
            require(str(exc) == expected, "unexpected_refusal")
    result = {k: v for k, v in report.items() if k != "sha256"}
    if second_reader:
        result["openqbw"] = _second(clean, report, primary)
    require(
        before == [sha256(path.read_bytes()).digest() for path in paths],
        "source_changed",
    )
    result.update(
        refusals=3,
        expected_postings_match=True,
        expected_links_match=True,
        inputs_unchanged=True,
    )
    return result


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("fixtures", type=Path)
    cli.add_argument("--second-reader", action="store_true")
    args = cli.parse_args()
    try:
        report = run(args.fixtures, args.second_reader)
    except PreviewError as exc:
        cli.exit(1, f"SA17 verification refused ({exc}).\n")
    except Exception:
        cli.exit(
            1, "SA17 fixture or reader unavailable or check failed. See SA17.md.\n"
        )
    print(json.dumps(report, sort_keys=True))
