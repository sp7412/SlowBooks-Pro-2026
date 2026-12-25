"""Offline tests only. Neither a live company nor COM are used."""

from dataclasses import replace
from datetime import date
from decimal import localcontext
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch
import xml.etree.ElementTree as ET

import sdk_export as sdk
from test_quickbooks_validation import response

SAMPLE = sdk.Journal(
    date(2025, 12, 31),
    "SB0001",
    (
        ("Debit", "100-ABC", 1232),
        ("Credit", "200-ABC", 616),
        ("Credit", "200-ABC", 616),
    ),
    (("100-ABC", "Bank"), ("200-ABC", "Income")),
)

ROW = """<JournalEntryRet><TxnID>TX-1</TxnID><TxnDate>2025-12-31</TxnDate>
<RefNumber>SB0001</RefNumber><JournalCreditLine><AccountRef><ListID>200-ABC</ListID></AccountRef>
<Amount>6.16</Amount></JournalCreditLine><JournalDebitLine><AccountRef><ListID>100-ABC</ListID></AccountRef>
<Amount>12.32</Amount></JournalDebitLine><JournalCreditLine><AccountRef><ListID>200-ABC</ListID></AccountRef>
<Amount>6.16</Amount></JournalCreditLine></JournalEntryRet>"""


SECOND = replace(SAMPLE, reference="SB0002")
BATCH = (SAMPLE, SECOND)


class Fake:
    def __init__(self):
        self.added = []
        self.reads = 0
        self.row = ROW
        self.status = "Info"
        self.match = ""
        self.second_match = ""
        self.second_id = "TX-2"
        self.second_reopened = None
        self.late_match = False
        self.active = "true"
        self.automatic = "false"
        self.calls = []
        self.reports = [
            response(),
            response().replace("531.62", "543.94"),
            response().replace("531.62", "543.94"),
        ]

    def call(self, xml):
        request = ET.fromstring(xml)[0][0]
        self.calls.append(request.tag)
        status = 0
        if request.tag == "HostQueryRq" and "GeneralSummaryReportQueryRq" in xml:
            return self.reports.pop(0)
        if request.tag == "HostQueryRq":
            body = f"<HostRet><Country>US</Country><SupportedQBXMLVersion>7.0</SupportedQBXMLVersion><IsAutomaticLogin>{self.automatic}</IsAutomaticLogin></HostRet>"
        elif request.tag == "AccountQueryRq":
            account = request.findtext("ListID")
            kind = {"100-ABC": "Bank", "200-ABC": "Income"}[account]
            body = f"<AccountRet><ListID>{account}</ListID><AccountType>{kind}</AccountType><IsActive>{self.active}</IsActive></AccountRet>"
        elif request.tag == "JournalEntryAddRq":
            self.added.append(request)
            body = ROW
            if request.findtext("./JournalEntryAdd/RefNumber") == SECOND.reference:
                body = ROW.replace("TX-1", self.second_id).replace(
                    SAMPLE.reference, SECOND.reference
                )
        elif (
            request.tag == "JournalEntryQueryRq"
            and request.findtext("TxnID") in ("TX-1", "TX-2")
            and request.findtext("IncludeLineItems") == "true"
        ):
            self.reads += 1
            body = self.row
            if request.findtext("TxnID") == "TX-2":
                body = ROW.replace("TX-1", "TX-2").replace(
                    SAMPLE.reference, SECOND.reference
                )
                if self.reads == 4 and self.second_reopened is not None:
                    body = self.second_reopened
        elif request.tag == "JournalEntryQueryRq" and request.findtext("RefNumber") in (
            SAMPLE.reference,
            SECOND.reference,
        ):
            body = self.match
            if request.findtext("RefNumber") == SECOND.reference:
                body = ROW if self.added and self.late_match else self.second_match
            status = 0 if body else 1
        else:
            raise AssertionError("unexpected request")
        tag = request.tag[:-2] + "Rs"
        return f'<QBXML><QBXMLMsgsRs><{tag} requestID="1" statusCode="{status}" statusSeverity="{self.status}">{body}</{tag}></QBXMLMsgsRs></QBXML>'

    def OpenConnection2(self, *args):
        self.closed = False

    def BeginSession(self, path, mode):
        if path != "" or mode != "single":
            raise AssertionError("must attach in single-user mode")
        return "session"

    def GetCurrentCompanyFileName(self, ticket):
        return str(self.path)

    def ProcessRequest(self, ticket, request):
        if "JournalEntryAddRq" in request:
            self.path.write_bytes(b"changed disposable data")
        return self.call(request)

    def EndSession(self, ticket):
        self.ended = True

    def CloseConnection(self):
        self.closed = True


class ExportTests(unittest.TestCase):
    def setUp(self):
        self.fake = Fake()

    def test_exact_journal(self):
        self.assertEqual(
            sdk._transfer(self.fake.call, SAMPLE, lambda _: "POST"), "TX-1"
        )
        self.assertEqual(len(self.fake.added), 1)
        add = self.fake.added[0][0]
        self.assertEqual(
            [x.tag for x in add],
            [
                "TxnDate",
                "RefNumber",
                "JournalDebitLine",
                "JournalCreditLine",
                "JournalCreditLine",
            ],
        )
        self.assertEqual(
            [x.text for x in add.findall("./*/Amount")], ["12.32", "6.16", "6.16"]
        )
        self.assertEqual(self.fake.reads, 1)

    def test_no_dispatch_on_conflict(self):
        for key, value in (
            ("status", "Warn"),
            ("match", ROW),
            ("active", "false"),
            ("match", "<Extra/>"),
        ):
            with self.subTest(key=key), patch.object(
                self.fake, key, value
            ), self.assertRaises(sdk.ValidationError):
                sdk._transfer(self.fake.call, SAMPLE, lambda _: "POST")
        with self.assertRaises(sdk.ValidationError):
            sdk._transfer(self.fake.call, SAMPLE, lambda _: "")
        self.assertFalse(self.fake.added)

    def test_readback_must_be_exact_never_retry(self):
        for bad in (
            ROW.replace("TX-1", "TX-2"),
            ROW.replace("6.16", "6.160"),
            ROW.replace("200-ABC", "300-ABC", 1),
            ROW + ROW,
            ROW.replace("2025", "2024"),
            ROW.replace("6.16", "6.17", 1).replace("6.16", "6.15"),
            ROW.replace("JournalCreditLine", "JournalDebitLine"),
            ROW.replace("<Amount>", "<EntityRef/><Amount>"),
        ):
            fake = Fake()
            fake.row = bad
            with self.assertRaises(sdk.ValidationError):
                sdk._transfer(fake.call, SAMPLE, lambda _: "POST")
            self.assertEqual(len(fake.added), 1)

    def test_readback_is_exact_under_low_decimal_precision(self):
        # The debit must stay 12.32, even if 12.32 * 100 would round to 1230.
        with localcontext() as ctx:
            ctx.prec = 3
            self.assertEqual(
                sdk._transfer(self.fake.call, SAMPLE, lambda _: "POST"), "TX-1"
            )

        journal = replace(
            SAMPLE,
            lines=(
                ("Debit", "100-ABC", 1230),
                ("Credit", "200-ABC", 615),
                ("Credit", "200-ABC", 615),
            ),
        )
        changed = ROW.replace("12.32", "12.31").replace("6.16", "6.15")
        msg = ET.fromstring(f"<JournalEntryQueryRs>{changed}</JournalEntryQueryRs>")
        with localcontext() as ctx:
            ctx.prec = 3
            with self.assertRaisesRegex(sdk.ValidationError, "split mismatch"):
                sdk._verify(msg, journal, "TX-1")

    def test_readback_allows_whole_units_and_tenths(self):
        journal = replace(
            SAMPLE,
            lines=(
                ("Debit", "100-ABC", 1230),
                ("Credit", "200-ABC", 600),
                ("Credit", "200-ABC", 630),
            ),
        )
        row = (
            ROW.replace("12.32", "12.3").replace("6.16", "6", 1).replace("6.16", "6.30")
        )
        msg = ET.fromstring(f"<JournalEntryQueryRs>{row}</JournalEntryQueryRs>")
        self.assertEqual(sdk._verify(msg, journal), "TX-1")

    def test_recheck_accounts_after_operator_review(self):
        def confirm(prompt):
            self.fake.active = "false"
            return "POST 2"

        with self.assertRaisesRegex(sdk.ValidationError, "inactive target"):
            sdk._transfer_batch(self.fake.call, BATCH, confirm)
        self.assertEqual(self.fake.added, [])

    def test_response_envelope(self):
        for bad in (
            "<!DOCTYPE QBXML><QBXML/>",
            "<QBXML/>",
            "malformed",
            "<QBXML><QBXMLMsgsRs><JournalEntryQueryRs requestID='2' statusCode='1' statusSeverity='Info'/></QBXMLMsgsRs></QBXML>",
        ):
            with self.assertRaises(sdk.ValidationError):
                sdk._send(lambda _: bad, "JournalEntryQuery", absent=True)

    def _publish(self, scenario, journals=SAMPLE):
        f = self.fake
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        source = Path(temp.name) / "base.qbw"
        dest = Path(temp.name) / "out.qbw"
        source.write_bytes(b"original")

        def confirm(prompt):
            if "LAB:" in prompt:
                return "LAB"
            if "CLEAN:" in prompt:
                f.path = (
                    source
                    if scenario == "wrong"
                    else next(Path(temp.name).glob("sdk-lab-*/Trial.qbw"))
                )
                return "CLEAN"
            if "POST 2:" in prompt:
                return "POST 2"
            if "POST:" in prompt:
                return "POST"
            if scenario == "race":
                dest.write_bytes(b"other")
            return "CLOSED"

        client = SimpleNamespace(
            constants=SimpleNamespace(qbFileOpenSingleUser="single")
        )
        with patch.object(sdk, "_closed"), patch.dict(
            "sys.modules", {"win32com.client": client}
        ), patch.object(sdk.desktop, "_processor", return_value=(f, 1, 2)), patch(
            "builtins.input", confirm
        ):
            try:
                result = sdk._publish(journals, source, dest)
            finally:
                self.assertEqual(source.read_bytes(), b"original")
                self.assertTrue(f.closed and f.ended)
                if scenario == "race":
                    self.assertEqual(dest.read_bytes(), b"other")
                elif scenario != "ok":
                    self.assertFalse(dest.exists())
        self.assertEqual(dest.read_bytes(), b"changed disposable data")
        return result

    def test_reopen_and_publication(self):
        result = self._publish("ok")
        self.assertFalse(result["native_writer_verified"])
        self.assertEqual(len(self.fake.added), 1)
        self.assertEqual(self.fake.reads, 2)

    def test_wrong_company(self):
        with self.assertRaises(sdk.ValidationError):
            self._publish("wrong")
        self.assertFalse(self.fake.added)

    def test_unattended(self):
        self.fake.automatic = "true"
        with self.assertRaises(sdk.ValidationError):
            self._publish("unattended")
        self.assertFalse(self.fake.added)

    def test_heading_change_only(self):
        self.fake.reports[1] = response().replace("TrialBalance", "new title")
        with self.assertRaises(sdk.ValidationError):
            self._publish("heading")

    def test_persistence(self):
        self.fake.reports[2] = response()
        with self.assertRaises(sdk.ValidationError):
            self._publish("reverted")

    def test_publication_race(self):
        with self.assertRaises(FileExistsError):
            self._publish("race")

    def test_batch_publication_and_reopen(self):
        result = self._publish("ok", BATCH)
        self.assertEqual((result["journals"], result["splits"]), (2, 6))
        self.assertEqual(self.fake.reads, 4)
        self.assertEqual(self.fake.calls.count("AccountQueryRq"), 4)
        self.assertEqual(len(self.fake.added), 2)

    def test_batch_preflight_all_refs_before_any_write(self):
        self.fake.second_match = ROW
        with self.assertRaises(sdk.ValidationError):
            self._publish("conflict", BATCH)
        self.assertEqual(self.fake.added, [])

    def test_batch_requires_count_and_unique_refs(self):
        for journals in (BATCH, (SAMPLE, SAMPLE), ()):
            with self.assertRaises(sdk.ValidationError):
                sdk._transfer_batch(self.fake.call, journals, lambda _: "POST")
        self.assertEqual(self.fake.added, [])

    def test_batch_late_conflict_never_retries_or_publishes(self):
        self.fake.late_match = True
        with self.assertRaises(sdk.ValidationError):
            self._publish("late", BATCH)
        self.assertEqual(len(self.fake.added), 1)

    def test_batch_reused_transaction_id(self):
        self.fake.second_id = "TX-1"
        with self.assertRaises(sdk.ValidationError):
            self._publish("reused", BATCH)
        self.assertEqual(len(self.fake.added), 2)
        self.assertEqual(self.fake.reads, 1)

    def test_batch_reopen_detects_changed_last_journal(self):
        self.fake.second_reopened = (
            ROW.replace("TX-1", "TX-2")
            .replace(SAMPLE.reference, SECOND.reference)
            .replace("6.16", "6.17", 1)
        )
        with self.assertRaises(sdk.ValidationError):
            self._publish("changed", BATCH)
        self.assertEqual(len(self.fake.added), 2)
        self.assertEqual(self.fake.reads, 4)
