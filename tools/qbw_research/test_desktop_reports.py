"""Offline only. Supply one_currency.qbw as script argument for the public lab."""

from contextlib import nullcontext
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

import sdk_export as sdk
import sys
import unittest
from xml.etree import ElementTree as ET

import desktop_reports as dr
import quickbooks_validation as qb

# Independent expectations for 2xf's small one_currency example, in cents.
EXPECTED = {
    "TrialBalance": (
        {
            "Checking": (50500, 0),
            "Accounts Receivable": (7000, 0),
            "Accounts Payable": (0, 1500),
            "Opening Balance Equity": (0, 50000),
            "Sales": (0, 12000),
            "Office": (6000, 0),
            "TOTAL": (63500, 63500),
        },
        {},
    ),
    "BalanceSheetStandard": (
        {
            "Checking": (50500,),
            "Accounts Receivable": (7000,),
            "Accounts Payable": (1500,),
            "Opening Balance Equity": (50000,),
            "Net Income": (6000,),
            "TOTAL ASSETS": (57500,),
            "TOTAL LIABILITIES & EQUITY": (57500,),
        },
        {"Total Equity": (56000,)},
    ),
    "ProfitAndLossStandard": (
        {"Sales": (12000,), "Office": (6000,), "Net Income": (6000,)},
        {},
    ),
    "CustomerBalanceSummary": ({"Ada Stores": (7000,), "TOTAL": (7000,)}, {}),
    "VendorBalanceSummary": ({"Cobalt Parts": (1500,), "TOTAL": (1500,)}, {}),
}
SCOPE = dict(start="2024-01-01", end="2024-02-20", basis="Accrual", parties=True)


def response():
    root = ET.Element("QBXML")
    messages = ET.SubElement(root, "QBXMLMsgsRs")
    attrs = dict(statusCode="0", statusSeverity="Info")
    host = ET.SubElement(
        ET.SubElement(messages, "HostQueryRs", requestID="1", **attrs), "HostRet"
    )
    for field in qb.HOST_FIELDS:
        ET.SubElement(host, field).text = "US" if field == "Country" else "Test"
    ET.SubElement(host, "IsAutomaticLogin").text = "false"
    for i, (name, (expected, optional)) in enumerate(EXPECTED.items(), 2):
        msg = ET.SubElement(
            messages, "GeneralSummaryReportQueryRs", requestID=str(i), **attrs
        )
        report = ET.SubElement(msg, "ReportRet")
        cols = ["Label", "Credit", "Debit"] if i == 2 else ["Label", "Amount"]
        rows = expected | optional
        for tag, value in (
            ("ReportTitle", name),
            ("ReportBasis", "Accrual" if i < 5 else "None"),
            ("NumRows", str(len(rows))),
            ("NumColumns", str(len(cols))),
        ):
            ET.SubElement(report, tag).text = value
        for j, col in enumerate(cols, 1):
            descriptor = ET.SubElement(
                report,
                "ColDesc",
                colID=str(j),
                dataType="STRTYPE" if j == 1 else "AMTTYPE",
            )
            ET.SubElement(descriptor, "ColType").text = col
        data = ET.SubElement(report, "ReportData")
        for n, (label, values) in enumerate(rows.items(), 1):
            total = label.startswith(("TOTAL", "Total ")) or label == "Net Income"
            row = ET.SubElement(
                data, "TotalRow" if total else "DataRow", rowNumber=str(n)
            )
            if not total:
                ET.SubElement(
                    row, "RowData", rowType="account" if i < 5 else "name", value=label
                )
            ET.SubElement(row, "ColData", colID="1", value=label)
            for j, cents in enumerate(reversed(values), 2):
                if cents:
                    ET.SubElement(
                        row,
                        "ColData",
                        colID=str(j),
                        value=f"{cents//100}.{cents%100:02d}",
                    )
    return ET.tostring(root, encoding="unicode")


class ReportTests(unittest.TestCase):
    def test_disposable_capture(self):
        with TemporaryDirectory() as directory:
            source = Path(directory, "source.qbw")
            source.write_bytes(b"test source")
            call = Mock(return_value=response())
            with (
                patch.object(dr, "os", name="nt") as platform,
                patch.object(sdk, "_local"),
                patch.object(sdk, "_closed") as closed,
                patch.object(
                    sdk, "_session", return_value=nullcontext(call)
                ) as session,
                patch.object(
                    dr.sa,
                    "open_verified",
                    return_value=nullcontext(
                        (object(), {"sha256": qb._digest(source)})
                    ),
                ),
                patch.object(dr, "_project", return_value=(SCOPE, EXPECTED)),
            ):
                platform.name = "nt"
                with self.assertRaises(qb.ValidationError):
                    dr.capture(source, parties=True, confirm=lambda _: "REFUSE")
                session.assert_not_called()
                result = dr.capture(source, parties=True, confirm=lambda _: "CLEAN")
                self.assertTrue(result["matched"])
                work = session.call_args.args[0]
                self.assertNotEqual(work, source)
                closed.assert_called_with(work)
                self.assertFalse(work.exists())
                self.assertEqual(source.read_bytes(), b"test source")
                call.assert_called_once_with(qb._request(SCOPE))
                request = ET.fromstring(call.call_args.args[0])
                self.assertEqual(
                    [r.text for r in request.iter("GeneralSummaryReportType")],
                    list(EXPECTED),
                )

    def test_all(self):
        result = dr._compare(response(), SCOPE, EXPECTED)
        self.assertTrue(result["matched"])
        self.assertEqual(sum(r["matched"] for r in result["reports"].values()), 22)
        self.assertFalse(result["postable"])
        for private in ("Cobalt", "505.00", "Office", "Ada Stores"):
            self.assertNotIn(private, json.dumps(result))

    def test_mismatch(self):
        for old, new, name in [
            ("560.00", "560.01", "BalanceSheetStandard"),
            ("120.00", "119.99", "ProfitAndLossStandard"),
            ("15.00", "-15.00", "VendorBalanceSummary"),
        ]:
            before, sep, tail = response().rpartition(old)
            self.assertTrue(sep)
            result = dr._compare(before + new + tail, SCOPE, EXPECTED)
            self.assertFalse(result["matched"])
            self.assertEqual(result["reports"][name]["different"], 1)

    def test_missing_extra(self):
        result = dr._compare(response().replace("Ada Stores", "Other"), SCOPE, EXPECTED)
        self.assertEqual(
            result["reports"]["CustomerBalanceSummary"],
            dict(matched=1, missing=1, extra=1, different=0),
        )

    def test_rejected(self):
        for old, new in [
            ("635.00", "635.01"),
            ("505.00", "505.001"),
            ("Credit", "Debit"),
            ("Checking", "Sales"),
            ('rowType="account"', 'rowType="name"'),
            ("Accrual", "Cash"),
            ("TOTAL", "Total"),
            ("Info", "Warn"),
        ]:
            with self.subTest(old=old), self.assertRaises(qb.ValidationError):
                dr._compare(response().replace(old, new), SCOPE, EXPECTED)

    def test_account_identity(self):
        xml = response().replace(
            'rowType="account" value="Checking"',
            'rowType="account" value="Bank:Checking"',
            1,
        )
        self.assertFalse(dr._compare(xml, SCOPE, EXPECTED)["matched"])
        with self.assertRaises(qb.ValidationError):
            dr._compare(xml.replace("Bank:Checking", "Bank:Other"), SCOPE, EXPECTED)


if __name__ == "__main__":
    with dr.sa.open_verified(sys.argv[1]) as (company, _):
        scope, expected = dr._project(company, True)
    result = dr._compare(response(), scope, expected)
    if scope != SCOPE or not result["matched"]:
        raise SystemExit("Public projection and simulated SDK reports disagree")
    print(json.dumps(result, sort_keys=True))
