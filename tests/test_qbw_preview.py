"""The fork-only preview has no server-side file handling."""

from tests.test_backup_download_admin import _as
from tests.test_rbac_users import FIXTURE_PW, _login_as, _mk_user


def test_inspection_needs_flag_and_admin_session(client, db_session, monkeypatch):
    flag = "SLOWBOOKS_QBW_PREVIEW"
    url = "/api/auth/status"
    monkeypatch.delenv(flag, raising=False)
    assert "qbw_preview" not in client.get(url).json()
    monkeypatch.setenv(flag, "1")
    assert client.get(url).json()["qbw_preview"] is True
    assert "qbw_preview" not in _as(client, "readonly").get(url).json()
    _mk_user(db_session, "research_viewer", FIXTURE_PW, "readonly")
    _login_as(client, "research_viewer", FIXTURE_PW)
    assert "qbw_preview" not in client.get(url).json()
    assert client.post("/api/auth/logout").status_code in (200, 204)
    assert "qbw_preview" not in client.get(url).json()


def test_sidecar_aggregate_only_and_exclusive(tmp_path, monkeypatch):
    import json
    from pathlib import Path
    import pytest

    monkeypatch.syspath_prepend(
        str(Path(__file__).resolve().parents[1] / "tools" / "qbw_research")
    )
    from slowbooks_preview import summarize, publish

    verified = {
        "record_multiset_match": True,
        "native_compatible": False,
        "tables": 7,
        "records": 10,
    }
    staged = {
        "accounts": [{"name": "sensitive"}, {}],
        "journals": [{"lines": [{"memo": "sensitive"}, {}]}],
        "posting_lines": 2,
        "application_links_requiring_mapping": 1,
        "unmapped_tables": {
            "abmc_transaction_link": 1,
            "sensitive": 2,
            "_export_report": 7,
        },
        "postable": False,
        "native_compatible": False,
    }
    # Each case still adds up to the declared record total.
    for change in (
        {"accounts": [], "posting_lines": 6, "journals": [{"lines": [{}] * 6}]},
        {"journals": [{"lines": []}, {"lines": [{}]}], "posting_lines": 1},
        {"application_links_requiring_mapping": True},
    ):
        with pytest.raises(ValueError, match="counts differ"):
            summarize("7" * 64, verified, {**staged, **change})
    report = summarize("7" * 64, verified, staged)
    assert report["unmapped_records"] == 3
    target = tmp_path / "preview.json"
    publish(target, report)
    with pytest.raises(FileExistsError):
        publish(target, {})
    assert json.loads(target.read_text()) == report
    assert "sensitive" not in target.read_text()
    with pytest.raises(ValueError):
        summarize("7" * 64, {**verified, "records": 9}, staged)
    with pytest.raises(ValueError):
        summarize("7" * 64, verified, {**staged, "postable": True})


def test_offline_refusal_is_redacted(tmp_path, monkeypatch, capsys):
    from pathlib import Path
    import sys
    import pytest

    monkeypatch.syspath_prepend(
        str(Path(__file__).resolve().parents[1] / "tools" / "qbw_research")
    )
    import slowbooks_preview

    def refuse(*args):
        print("sensitive checker output")
        raise ValueError("sensitive error")

    target = tmp_path / "preview.json"
    monkeypatch.setattr(slowbooks_preview, "preview", refuse)
    monkeypatch.setattr(
        sys, "argv", ["preview", "test.sqlite", "generated.qbw", str(target)]
    )
    with pytest.raises(SystemExit) as exc:
        slowbooks_preview.main()
    assert exc.value.code == 1
    output = capsys.readouterr()
    assert not output.out and "sensitive" not in output.err
    assert not target.exists()
