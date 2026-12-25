"""Exercise the offline comparison on an isolated company with real posting services."""

from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from app.models.accounts import Account
from app.models.transactions import Transaction
from app.services import accounting, qb_ledger_import
from app.services.settings_service import set_setting
from tests import test_postgres_races_501

postgres_lab = test_postgres_races_501.pg


@pytest.fixture
def review(monkeypatch):
    monkeypatch.syspath_prepend(
        str(Path(__file__).resolve().parents[1] / "tools" / "qbw_research")
    )
    from slowbooks_destination import compare_destination

    monkeypatch.setenv("SLOWBOOKS_QBW_PREVIEW", "1")
    return compare_destination


@pytest.fixture
def staged(db_session, seed_accounts):
    return _fixture(db_session, seed_accounts)


def _fixture(db_session, seed_accounts):
    bank, income = (seed_accounts[n] for n in ("1000", "4000"))
    accounting.create_journal_entry(
        db_session,
        date(2025, 12, 31),
        "Synthetic review",
        [
            {"account_id": bank.id, "debit": Decimal("12.32")},
            {"account_id": income.id, "credit": Decimal("6.16")},
            {"account_id": income.id, "credit": Decimal("6.16")},
        ],
        source_type=qb_ledger_import.SOURCE_TYPE,
        source_ref="fixture",
        reference="42",
        source_kind="General Journal",
    )
    set_setting(db_session, "closing_date", "2025-12-31")
    # Complete the seed journal's audit writes before observing the preview.
    db_session.commit()
    accounts = [
        dict(
            source_account_id=source,
            parent_source_id=None,
            inactive=False,
            name=target.name,
            account_number=target.account_number,
            account_type=target.account_type.value,
            detail_type=target.detail_type,
        )
        for source, target in ((901, bank), (902, income))
    ]
    journal = dict(
        source_kind="entry",
        reference="42",
        date="2025-12-31",
        lines=[
            dict(source_account_id=901, debit="12.32", credit="0"),
            dict(source_account_id=902, debit="0", credit="6.16"),
            dict(source_account_id=902, debit="0", credit="6.16"),
        ],
    )
    return dict(
        format="qbw-ledger-stage-v1",
        postable=False,
        native_compatible=False,
        accounts=accounts,
        journals=[dict(journal, source_transaction_id=i) for i in (5, 6)],
    )


KINDS = {"entry": "General Journal"}


def test_comparison_preserves_multiplicity_and_does_not_post(
    db_session, staged, review
):
    before = db_session.query(Transaction).count()
    result = review(db_session, staged, KINDS)
    assert result["possible_duplicates"] == 1
    assert result["journals_compared"] == result["closed_period_journals"] == 2
    assert result["matched_accounts"] == 2 and not result["postable"]
    lines = staged["journals"][0]["lines"]
    lines[1]["credit"], lines[2]["credit"] = "6.15", "6.17"
    assert review(db_session, staged, KINDS)["possible_duplicates"] == 0
    assert db_session.query(Transaction).count() == before
    assert not db_session.new and not db_session.dirty and not db_session.deleted


def test_preview_refuses_ambiguous_mapping_and_unknown_kinds(
    db_session, staged, review
):
    assert review(db_session, staged, {})["journals_not_compared"] == 2
    staged["accounts"][0]["parent_source_id"] = 901
    result = review(db_session, staged, KINDS)
    assert result["unmapped_accounts"] == 1
    assert result["journals_not_compared"] == 2
    assert result["possible_duplicates"] == 0


def test_nonpostable_contract_and_subcents(db_session, staged, review, monkeypatch):
    with pytest.raises(ValueError):
        review(db_session, {**staged, "postable": True}, KINDS)
    staged["journals"][0]["lines"][0]["debit"] = "12.321"
    with pytest.raises(ValueError, match="invalid journal"):
        review(db_session, staged, KINDS)
    monkeypatch.delenv("SLOWBOOKS_QBW_PREVIEW")
    with pytest.raises(PermissionError):
        review(db_session, staged, KINDS)


def test_postgres_destination_preview(postgres_lab, review):
    _, Session, _ = postgres_lab
    with Session() as db:
        plan = _fixture(db, {a.account_number: a for a in db.query(Account)})
    with Session() as db:
        result = review(db, plan, KINDS)
        assert result["possible_duplicates"] == 1
        assert result["journals_compared"] == result["closed_period_journals"] == 2
        assert not db.new and not db.dirty and not db.deleted


def _check_source(db, plan):
    from slowbooks_source import review_source

    before = db.query(Transaction).count()
    result = review_source(db, date(2026, 1, 1))
    assert result["logical_only"] and not result["engine_verified"]
    assert result["journals"] == 1 and result["trial_accounts"] == 2
    assert result["logical_foreign_values_checked"] == 6
    assert result["logical_rows_checked"] == db.query(Account).count() + 4
    assert (
        result["trial_balance_match"]
        and result["net_income_match"]
        and result["balance_sheet_totals_match"]
    )
    assert plan["accounts"][0]["name"] not in str(result)
    assert not db.new and not db.dirty and not db.deleted
    assert db.query(Transaction).count() == before


def test_ledger_projection(db_session, staged, review, monkeypatch):
    from slowbooks_source import review_source
    from app.routes.reports import financial

    _check_source(db_session, staged)
    with pytest.raises(ValueError, match="empty"):
        review_source(db_session, date(2024, 1, 1))
    monkeypatch.setattr(
        financial, "profit_loss", lambda *a, **kw: {"net_income": 12.31}
    )
    with pytest.raises(ValueError, match="profit and loss"):
        review_source(db_session, date(2026, 1, 1))
    monkeypatch.delenv("SLOWBOOKS_QBW_PREVIEW")
    with pytest.raises(PermissionError):
        review_source(db_session, date(2026, 1, 1))


def test_postgres_source(postgres_lab, review):
    _, Session, _ = postgres_lab
    with Session() as db:
        plan = _fixture(db, {a.account_number: a for a in db.query(Account)})
    with Session() as db:
        _check_source(db, plan)


def _compare_stage(db, plan, path):
    """Exercise the durable stage against the same real report-import entry."""
    from copy import deepcopy
    from migration_stage import create, review_destination, rollback, review

    exact = deepcopy(plan)
    exact.update(
        posting_lines=6,
        application_links_requiring_mapping=0,
        unmapped_tables={"abmc_transaction_link": 0},
    )
    for i, journal in enumerate(exact["journals"]):
        journal["lines"] = deepcopy(journal["lines"])
        for j, line in enumerate(journal["lines"]):
            line["source_target_id"] = i * 3 + j
    before = db.query(Transaction).count()
    initial = create(path, exact, "a" * 64, {901: -2464, 902: 2464})
    assert initial["possible_duplicate_journals"] == 1
    checked = review_destination(path, db, KINDS)
    assert checked["destination"]["possible_duplicates"] == 1
    assert checked["destination"]["closed_period_journals"] == 2
    assert checked["destination"]["journals_compared"] == 2
    assert checked["postable"] is False
    assert review(path) == initial
    rollback(path)
    assert review(path)["state"] == "discarded"
    assert db.query(Transaction).count() == before
    assert not db.new and not db.dirty and not db.deleted


def test_durable_sqlite_review(db_session, staged, review, tmp_path):
    _compare_stage(db_session, staged, tmp_path / "review.stage")


def test_durable_postgres_review(postgres_lab, review, tmp_path):
    _, Session, _ = postgres_lab
    with Session() as db:
        plan = _fixture(db, {a.account_number: a for a in db.query(Account)})
    with Session() as db:
        _compare_stage(db, plan, tmp_path / "review.stage")
