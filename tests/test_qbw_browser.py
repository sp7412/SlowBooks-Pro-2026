"""Local inspection in Chromium with the actual signed-in app and Books Check."""

import hashlib
import json
import struct

import pytest

sync = pytest.importorskip("playwright.sync_api")
from tests import test_theme_contrast as ui  # noqa: E402
from tests.splash import NO_SPLASH  # noqa: E402

browser_fixture = ui.browser_fixture


def file(name, data):
    return {"name": name, "mimeType": "application/octet-stream", "buffer": data}


def test_preview_never_uploads_or_enables_posting(browser, client, monkeypatch):
    monkeypatch.setenv("SLOWBOOKS_QBW_PREVIEW", "1")
    monkeypatch.setattr(ui, "ORIGIN", "https://slowbooks.test")  # Web Crypto
    page, handled = ui._open(browser, client, served={})
    try:
        page.evaluate(NO_SPLASH)
        ui._visit(page, handled, "#/iif")
        page.wait_for_selector("#qbw-file", timeout=5000)
        writes = []
        page.on(
            "request", lambda r: writes.append(r.url) if r.method != "GET" else None
        )
        probe = bytearray(8192)
        struct.pack_into("<IIHHI", probe, 16, 3, 0xDA7ABA5E, 201, 12, 2)
        signature = b"Sybase Inc., Copyright (c)2000 11.0"
        probe[800 : 800 + len(signature)] = signature
        page.set_input_files("#qbw-file", file("private.qbw", bytes(probe)))
        sync.expect(page.locator("#qbw-header")).to_contain_text("2 pages")
        claims = {
            "format": "slowbooks-synthetic-preview-v1",
            "sha256": hashlib.sha256(probe).hexdigest(),
            "postable": False,
            "native_compatible": False,
            "record_multiset_match": True,
            "tables": 5,
            "records": 10,
            "accounts": 2,
            "journals": 1,
            "posting_lines": 2,
            "application_links": 1,
            "unmapped_records": 3,
            "company": "private",
        }

        def attach():
            page.set_input_files(
                "#qbw-report", file("lab.json", json.dumps(claims).encode())
            )

        attach()
        stage = page.locator("#qbw-stage")
        sync.expect(stage).to_contain_text("Unverified local report")
        sync.expect(stage).to_contain_text("cannot verify journal balances")
        claims.update(journals=0, posting_lines=3)
        attach()
        sync.expect(stage).to_contain_text("No records checked")
        claims.update(journals=1, posting_lines=2)
        attach()
        sync.expect(stage).to_contain_text("Unverified local report")
        page.get_by_role("button", name="Run Books Check").click()
        sync.expect(page.locator("#qbw-books")).to_contain_text("Accrual through")
        with page.expect_download() as download:
            page.click("#qbw-save")
        raw = download.value.path().read_text()
        data = json.loads(raw)
        assert not data["postable"] and not data["native_export"]
        assert data["unverified_local_staging"]["journals"] == 1
        assert "private" not in raw and claims["sha256"] not in raw
        claims["postable"] = True
        attach()
        sync.expect(stage).to_contain_text("mismatched")
        claims["postable"] = False
        claims["sha256"] = "0" * 64
        attach()
        sync.expect(stage).to_contain_text("mismatched")
        struct.pack_into("<HH", probe, 24, 299, 23)
        page.set_input_files("#qbw-file", file("other.qbw", bytes(probe)))
        sync.expect(page.locator("#qbw-header")).to_contain_text("299, 23")
        probe[28] = 8
        page.set_input_files("#qbw-file", file("next.qbw", bytes(probe)))
        sync.expect(page.locator("#qbw-header")).to_contain_text("Page count mismatch")
        sync.expect(page.locator("#qbw-report")).to_be_disabled()
        sync.expect(stage).to_contain_text("No records checked")
        probe[28] = 2
        probe[800 : 800 + len(signature)] = signature.replace(b"11.0", b"17.0")
        page.set_input_files("#qbw-file", file("other.qbw", bytes(probe)))
        sync.expect(page.locator("#qbw-header")).to_contain_text("Unsupported")
        page.set_input_files("#qbw-file", file("short.qbw", b"short"))
        sync.expect(page.locator("#qbw-header")).to_contain_text("complete 4 KiB")
        assert not writes
    finally:
        page.close()
