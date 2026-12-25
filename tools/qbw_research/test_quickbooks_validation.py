"""Offline tests for the Desktop adapter. No QuickBooks or company files needed."""
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from xml.etree import ElementTree as ET

import quickbooks_validation as q


def response():
    tree = ET.Element("QBXML")
    msgs = ET.SubElement(tree, "QBXMLMsgsRs")
    for index, name in enumerate(("Host",) + q.REPORTS, 1):
        tag = "HostQueryRs" if index == 1 else "GeneralSummaryReportQueryRs"
        item = ET.SubElement(msgs, tag, requestID=str(index), statusCode="0", statusSeverity="Info")
        if index == 1:
            host = ET.SubElement(item, "HostRet")
            for field, value in zip(q.HOST_FIELDS, ("Desktop test host", "22", "0", "US")):
                ET.SubElement(host, field).text = value
            ET.SubElement(host, "IsAutomaticLogin").text = "false"
            continue
        report = ET.SubElement(item, "ReportRet")
        ET.SubElement(report, "ReportTitle").text = name
        ET.SubElement(report, "ReportBasis").text = "Accrual"
        ET.SubElement(report, "NumRows").text = "1"
        ET.SubElement(report, "NumColumns").text = "2"
        for col, typ in (("1", "STRTYPE"), ("2", "AMTTYPE")):
            ET.SubElement(report, "ColDesc", colID=col, dataType=typ)
        row = ET.SubElement(ET.SubElement(report, "ReportData"), "DataRow", rowNumber="1")
        ET.SubElement(row, "RowData", rowType="account", value="Private example name")
        ET.SubElement(row, "ColData", colID="1", value="Private example name")
        ET.SubElement(row, "ColData", colID="2", value="531.62")
    return ET.tostring(tree, encoding="unicode")


class FakeProcessor:
    def __init__(self, path):
        self.path = path
        self.replies = [response(), response()]
        self.events = []

    def OpenConnection2(self, app_id, name, local):
        self.events.append(("open", local))

    def BeginSession(self, filename, mode):
        self.events.append(("begin", filename, mode))
        return "local-session"

    def GetCurrentCompanyFileName(self, ticket):
        return str(self.path)

    def ProcessRequest(self, ticket, xml):
        self.events.append(("query", xml))
        reply = self.replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return reply

    def EndSession(self, ticket):
        self.events.append(("end", ticket))

    def CloseConnection(self):
        self.events.append(("close",))


class DesktopTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.a, self.b = self.root / "a.qbw", self.root / "b.qbw"
        self.a.write_bytes(b"reference case")
        self.b.write_bytes(b"candidate case")
        self.scope = q._scope("2023-01-01", "2023-12-31", "Accrual")

    def run_capture(self, source, role, replies=None, answers=("CLEAN", "CLEAN", "CLOSED")):
        fake = FakeProcessor(None)
        if replies is not None:
            fake.replies = replies
        def confirm(text):
            if "copy in QuickBooks Desktop: " in text:
                fake.path = Path(text.split("Desktop: ")[1].splitlines()[0])
                self.assertNotEqual(fake.path, source)
                self.assertEqual(fake.path.read_bytes(), source.read_bytes())
            return next(confirm.answers)
        confirm.answers = iter(answers)
        with patch.object(q, "_processor", return_value=(fake, 43, 97)):
            result = q.capture(source, role, **self.scope, confirm=confirm)
        self.assertFalse(fake.path.exists())
        self.assertEqual([e[0] for e in fake.events], ["open", "begin", "query", "end", "close"] * 2)
        return result

    def test_fixed_query_only(self):
        root = ET.fromstring(q._request(self.scope))
        messages = root.find("QBXMLMsgsRq")
        self.assertEqual(messages.get("onError"), "stopOnError")
        self.assertEqual([e.tag for e in messages], ["HostQueryRq"] + ["GeneralSummaryReportQueryRq"] * 3)
        self.assertEqual([e.get("requestID") for e in messages], ["1", "2", "3", "4"])
        for name, req in zip(q.REPORTS, messages[1:]):
            self.assertEqual(req.findtext("GeneralSummaryReportType"), name)
            self.assertEqual(req.findtext("ReportPeriod/FromReportDate"), self.scope["start"])
            self.assertEqual(req.findtext("ReportPeriod/ToReportDate"), self.scope["end"])
            self.assertEqual(req.findtext("ReportBasis"), self.scope["basis"])

    def test_wrong_open_file_never_queried(self):
        fake = FakeProcessor(self.a)
        with patch.object(q, "_processor", return_value=(fake, 43, 97)):
            with self.assertRaises(q.ValidationError):
                q._query(self.b, self.scope)
        self.assertEqual(fake.events, [("open", 43), ("begin", "", 97),
                                       ("end", "local-session"), ("close",)])

    def test_cleanup_after_failure(self):
        fake = FakeProcessor(self.a)
        fake.replies = [RuntimeError("simulated SDK failure")]
        with patch.object(q, "_processor", return_value=(fake, 43, 97)):
            with self.assertRaises(RuntimeError):
                q._query(self.a, self.scope)
        self.assertEqual(fake.events[-2:], [("end", "local-session"), ("close",)])

    def test_bad_xml_and_incomplete_status_refused(self):
        body = response()
        for bad in ("<", "<!DOCTYPE test>" + body, body.replace('requestID="3"', 'requestID="2"'),
                    body.replace('statusSeverity="Info"', 'statusSeverity="Warn"'),
                    body.replace('statusCode="0"', 'statusCode="1"'),
                    body.replace("Accrual", "Cash"), body.replace("false", "true"),
                    body.replace("<NumRows>1", "<NumRows>2"),
                    body.replace("<NumColumns>2", "<NumColumns>1"),
                    body.replace('colID="1"', 'colID="2"'), body.replace("531.62", "531.621"),
                    body.replace("531.62", ""), body.replace("AMTTYPE", "STRTYPE")):
            with self.assertRaises(ValueError):
                q._parse(bad, self.scope)

    def test_digest_and_counts_without_values(self):
        result = q._parse(response(), self.scope)
        self.assertEqual(set(result["reports"]), set(q.REPORTS))
        view = json.dumps(result)
        self.assertNotIn("531.62", view)
        self.assertNotIn("Private example name", view)
        tree = ET.fromstring(response())
        ET.indent(tree)
        self.assertEqual(result, q._parse(ET.tostring(tree, encoding="unicode"), self.scope))

    def test_verify_data_or_reopen_missing(self):
        for answers in (("STOP",), ("CLEAN", "STOP"), ("CLEAN", "CLEAN", "STOP")):
            with self.assertRaises(q.ValidationError):
                self.run_capture(self.b, "candidate", answers=answers)

    def test_reopen_changed_cell_refused(self):
        with self.assertRaises(q.ValidationError):
            self.run_capture(self.b, "candidate", replies=[response(), response().replace("531.62", "531.61")])

    def test_end_to_end_offline_no_promotion(self):
        ref = self.run_capture(self.a, "reference")
        candidate = self.run_capture(self.b, "candidate")
        result = q.compare(self.a, self.b, ref, candidate)
        self.assertEqual(result["matching_cells"], 6)
        self.assertFalse(result["production_compatibility_certified"])
        self.assertFalse(result["edit_save_tested"])
        self.assertFalse(result["postable"])
        self.assertFalse(result["evidence_origin_authenticated"])
        self.assertEqual(self.b.read_bytes(), b"candidate case")
        paths = [self.root / "a.json", self.root / "b.json"]
        for path, item in zip(paths, (ref, candidate)):
            path.write_text(json.dumps(item))
        out = StringIO()
        with redirect_stdout(out):
            q.main(["compare", str(self.a), str(self.b), *map(str, paths)])
        self.assertEqual(json.loads(out.getvalue()), result)

    def test_evidence_substitution_refused(self):
        ref = self.run_capture(self.a, "reference")
        other = self.run_capture(self.b, "candidate")
        for key, value in (("role", "reference"), ("scope", dict(self.scope, basis="Cash")),
                           ("host", dict(ref["host"], MinorVersion="1")),
                           ("source_sha256", ref["source_sha256"]), ("reports", {}),
                           ("reports_match_after_reopen", False), ("verify_data_operator_confirmed_twice", 1)):
            with self.assertRaises(q.ValidationError):
                q.compare(self.a, self.b, ref, dict(other, **{key: value}))
        other["reports"]["TrialBalance"]["sha256"] = "0" * 64
        with self.assertRaises(q.ValidationError):
            q.compare(self.a, self.b, ref, other)

    def test_changed_input_or_identical_pair_refused(self):
        ref = self.run_capture(self.a, "reference")
        candidate = self.run_capture(self.b, "candidate")
        self.b.write_bytes(b"unrelated")
        with self.assertRaises(q.ValidationError):
            q.compare(self.a, self.b, ref, candidate)
        with self.assertRaises(q.ValidationError):
            q.compare(self.a, self.a, ref, dict(ref, role="candidate"))

    def test_duplicate_json_and_invalid_dates(self):
        f = self.root / "duplicate.json"
        f.write_text('{"role":"reference","role":"candidate"}')
        with self.assertRaises(q.ValidationError):
            q._read(f)
        for start, end, basis in (("2022-02-29", "2024-01-01", "Accrual"),
                                  ("2024-03-01", "2024-01-01", "Cash"),
                                  ("2023-03-01", "2024-01-01", "Other")):
            with self.assertRaises(ValueError):
                q._scope(start, end, basis)

    def test_cli_does_not_leak_file_path(self):
        output = StringIO()
        with redirect_stderr(output), self.assertRaises(SystemExit) as error:
            q.main(["compare", "private", "sensitive", "confidential", "no"])
        self.assertEqual(error.exception.code, 1)
        self.assertNotIn("confidential", output.getvalue())


    def detailed_response(self):
        tree = ET.fromstring(response())
        for index, name in enumerate(q.SUPPLEMENTAL, 5):
            item = ET.fromstring(ET.tostring(tree[0][1]))
            item.set("requestID", str(index))
            report = item.find("ReportRet")
            report.find("ReportBasis").text = "None"
            report.find("ReportTitle").text = name
            if name == "InventoryValuationSummary":
                report.find("ColDesc").set("dataType", "QUANTYPE")
                report.find(".//ColData").set("value", "21.112")
            tree[0].append(item)
        return ET.tostring(tree, encoding="unicode")

    def detailed_capture(self, source, role, *, saved=True, replies=None, reconciled=True):
        fake = FakeProcessor(None)
        initial = self.detailed_response()
        edited = initial.replace("531.62", "123.45", 1)
        fake.replies = replies or [initial, edited, edited]

        def confirm(text):
            if "copy in QuickBooks Desktop: " in text:
                fake.path = Path(text.split("Desktop: ")[1].splitlines()[0])
            if "SAVED" in text and saved:
                fake.path.write_bytes(b"test operator edit")
            if "RECONCILED" in text and not reconciled:
                return "STOP"
            return text.split()[-1].strip(":")

        with patch.object(q, "_processor", return_value=(fake, 43, 97)):
            return q.capture(source, role, **self.scope, confirm=confirm, acceptance=True)

    def test_supplemental_report_basis_and_quantities(self):
        scope = dict(self.scope, acceptance=True)
        queries = ET.fromstring(q._request(scope))[0]
        self.assertEqual(len(queries), 7)
        for name, request in zip(q.SUPPLEMENTAL, queries[4:]):
            self.assertEqual(request.findtext("GeneralSummaryReportType"), name)
            self.assertIsNone(request.find("ReportBasis"))
        data = self.detailed_response()
        for bad in (response(), data.replace(">None<", ">Cash<"),
                    data.replace("21.112", "NaN"), data.replace("QUANTYPE", "STRTYPE")):
            with self.assertRaises(q.ValidationError):
                q._parse(bad, scope)

    def test_controlled_edit_reconciliation(self):
        ref = self.detailed_capture(self.a, "reference")
        candidate = self.detailed_capture(self.b, "candidate")
        result = q.compare(self.a, self.b, ref, candidate)
        self.assertEqual(result["matching_reports_after_edit"], 6)
        self.assertEqual(result["native_reconciliation"], "operator-confirmed")
        self.assertTrue(result["edit_save_tested"])
        self.assertFalse(result["postable"])
        self.assertNotIn("123.45", json.dumps(candidate))
        self.assertEqual(self.b.read_bytes(), b"candidate case")
        with self.assertRaises(q.ValidationError):
            q.compare(self.a, self.b, ref, dict(candidate, saved_transaction_operator_confirmed=1))
        candidate["after_edit_reports"]["VendorBalanceSummary"]["sha256"] = "a" * 64
        with self.assertRaises(q.ValidationError):
            q.compare(self.a, self.b, ref, candidate)

    def test_failed_persistence_or_readback(self):
        data = self.detailed_response()
        label_only = data.replace("TrialBalance", "changed label")
        for opts in (dict(replies=[data, data]), dict(saved=False), dict(reconciled=False),
                     dict(replies=[data, label_only, label_only]),
                     dict(replies=[data, data.replace("531.62", "9.99"), data])):
            with self.assertRaises(q.ValidationError):
                self.detailed_capture(self.b, "candidate", **opts)


if __name__ == "__main__":
    unittest.main()
