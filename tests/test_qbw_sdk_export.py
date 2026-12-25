"""Use the actual SlowBooks posting service on disposable SQLite and PostgreSQL fixtures."""

from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from app.models.accounts import Account
from app.services import accounting
from tests import test_postgres_races_501

postgres_lab = test_postgres_races_501.pg

DAY = date(2025, 12, 31)


@pytest.fixture
def sdk_module(monkeypatch):
    monkeypatch.syspath_prepend(
        str(Path(__file__).resolve().parents[1] / "tools" / "qbw_research")
    )
    monkeypatch.setenv("SLOWBOOKS_QBW_PREVIEW", "1")
    monkeypatch.setenv("SLOWBOOKS_QBW_SDK_LAB", "1")
    import sdk_export as sdk

    return sdk


@pytest.fixture
def source(sdk_module, db_session, seed_accounts):
    return _create(sdk_module, db_session, seed_accounts)


def _create(sdk, db_session, seed_accounts):
    bank, income = seed_accounts["1000"], seed_accounts["4000"]
    txn = accounting.create_journal_entry(
        db_session,
        DAY,
        "Synthetic",
        [
            {"account_id": bank.id, "debit": Decimal("12.32")},
            {"account_id": income.id, "credit": Decimal("6.16")},
            {"account_id": income.id, "credit": Decimal("6.16")},
        ],
        source_type="manual",
        reference="SB0001",
    )
    db_session.commit()
    return sdk, txn, {bank.id: "100-ABC", income.id: "200-ABC"}


def test_sdk_prepare_exact(source, db_session, monkeypatch):
    sdk, txn, crosswalk = source
    j = sdk.prepare(db_session, DAY, crosswalk)
    assert j.lines == (
        ("Debit", "100-ABC", 1232),
        ("Credit", "200-ABC", 616),
        ("Credit", "200-ABC", 616),
    )
    assert j.reference == txn.reference
    assert not db_session.new and not db_session.dirty and not db_session.deleted
    for bad in (
        {},
        {key: "100-ABC" for key in crosswalk},
        {key: "<xml>" for key in crosswalk},
    ):
        with pytest.raises(sdk.ValidationError):
            sdk.prepare(db_session, DAY, bad)
    monkeypatch.delenv("SLOWBOOKS_QBW_SDK_LAB")
    with pytest.raises(sdk.ValidationError):
        sdk.prepare(db_session, DAY, crosswalk)


@pytest.mark.parametrize(
    ("attribute", "value"),
    [("source_type", "invoice"), ("is_adjusting", True), ("reference", "1234")],
)
def test_sdk_refuse_other_entries(db_session, source, attribute, value):
    sdk, txn, crosswalk = source
    setattr(txn, attribute, value)
    with pytest.raises(sdk.ValidationError, match="clean"):
        sdk.prepare(db_session, DAY, crosswalk)
    db_session.commit()
    with pytest.raises(sdk.ValidationError):
        sdk.prepare(db_session, DAY, crosswalk)


def test_sdk_prepare_postgres(postgres_lab, sdk_module):
    _, Session, _ = postgres_lab
    with Session() as db:
        _, _, accounts = _create(
            sdk_module, db, {a.account_number: a for a in db.query(Account)}
        )
    with Session() as db:
        journal = sdk_module.prepare(db, DAY, accounts)
        assert journal.reference == "SB0001"
        assert journal.lines == (
            ("Debit", "100-ABC", 1232),
            ("Credit", "200-ABC", 616),
            ("Credit", "200-ABC", 616),
        )
        assert not db.new and not db.dirty and not db.deleted
