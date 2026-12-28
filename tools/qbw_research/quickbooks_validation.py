"""Local QuickBooks Desktop report comparison for isolated QBW test copies.

The live path requires Windows, pywin32, the registered Intuit SDK and a
licensed QuickBooks Desktop. Only HostQuery and fixed report queries
are sent. Verify Data and closing/reopening are separate operator observations.
No live ledger updates or automated repairs. See QUICKBOOKS_VALIDATION.md.
"""
import argparse
from datetime import date
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import tempfile
from xml.etree import ElementTree as ET


REPORTS = ("TrialBalance", "BalanceSheetStandard", "ProfitAndLossStandard")
SUPPLEMENTAL = ("CustomerBalanceSummary", "VendorBalanceSummary", "InventoryValuationSummary")
ACCEPTANCE_FORMAT = "qbw-desktop-edit-evidence-v1"
HOST_FIELDS = ("ProductName", "MajorVersion", "MinorVersion", "Country")
FORMAT = "qbw-desktop-report-evidence-v1"
MAX_XML = 32 * 1024 * 1024
MAX_EVIDENCE = 64 * 1024


class ValidationError(ValueError):
    pass


def require(condition, message):
    if not condition:
        raise ValidationError(message)


def _digest(path):
    with Path(path).open("rb") as f:
        h = hashlib.sha256()
        for part in iter(lambda: f.read(1024 * 1024), b""):
            h.update(part)
        return h.hexdigest()


def _scope(start, end, basis):
    require(all(isinstance(v, str) and re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", v)
                for v in (start, end)), "date must be YYYY-MM-DD")
    require(date.fromisoformat(start) <= date.fromisoformat(end), "reversed dates")
    require(basis in ("Accrual", "Cash"), "unsupported accounting basis")
    return {"start": start, "end": end, "basis": basis}


def _names(scope):
    if scope.get("acceptance"):
        return REPORTS + SUPPLEMENTAL
    return REPORTS + SUPPLEMENTAL[:2] if scope.get("parties") else REPORTS


def _request(scope):
    root = ET.Element("QBXML")
    msgs = ET.SubElement(root, "QBXMLMsgsRq", onError="stopOnError")
    ET.SubElement(msgs, "HostQueryRq", requestID="1")
    for i, name in enumerate(_names(scope), 2):
        query = ET.SubElement(msgs, "GeneralSummaryReportQueryRq", requestID=str(i))
        ET.SubElement(query, "GeneralSummaryReportType").text = name
        period = ET.SubElement(query, "ReportPeriod")
        ET.SubElement(period, "FromReportDate").text = scope["start"]
        ET.SubElement(period, "ToReportDate").text = scope["end"]
        # SDK Programmer's Guide table 9-18 forbids a basis on the other three.
        if name in REPORTS:
            ET.SubElement(query, "ReportBasis").text = scope["basis"]
    return '<?xml version="1.0"?><?qbxml version="6.0"?>' + ET.tostring(root, encoding="unicode")


def _one(node, tag):
    matches = node.findall(tag)
    require(len(matches) == 1, "missing or duplicate response element")
    return matches[0]


def _text(node, tag):
    value = _one(node, tag).text
    require(value and value.strip(), "missing response value")
    return value


def _positive(value):
    require(isinstance(value, str) and re.fullmatch(r"[1-9][0-9]{0,7}", value),
            "invalid count or identifier")
    return int(value)


def _report(report, basis, name, acceptance):
    """Validate the qbXML structure and compare every reported cell exactly.

    QuickBooks may omit empty cells. Column numbers name the populated cells.
    Hash the complete canonical report element to keep reports off disk.
    """
    _text(report, "ReportTitle")
    require(_text(report, "ReportBasis") == basis, "report basis differs")
    row_count = _positive(_text(report, "NumRows"))
    col_count = _positive(_text(report, "NumColumns"))
    descriptors = report.findall("ColDesc")
    require(len(descriptors) == col_count, "report column count differs")
    types = {}
    for desc in descriptors:
        col = _positive(desc.get("colID"))
        require(col <= col_count and col not in types and desc.get("dataType"),
                "duplicate or invalid column")
        types[col] = desc.get("dataType")
    rows = _one(report, "ReportData")
    require(len(rows) == row_count, "report row count differs")
    cells = amounts = quantities = 0
    amounts_digest = hashlib.sha256()
    seen_rows = set()
    for row in rows:
        require(row.tag in {"TextRow", "DataRow", "SubtotalRow", "TotalRow"},
                "unexpected report row")
        n = _positive(row.get("rowNumber"))
        require(n <= row_count and n not in seen_rows, "duplicate or invalid row")
        seen_rows.add(n)
        seen_cols = set()
        for cell in row.findall("ColData"):
            col = _positive(cell.get("colID"))
            require(col in types and col not in seen_cols and "value" in cell.attrib,
                    "duplicate or invalid cell")
            seen_cols.add(col)
            kind = cell.get("dataType", types[col])
            if kind == "QUANTYPE" and cell.get("value"):
                require(re.fullmatch(r"-?[0-9]+(?:\.[0-9]+)?", cell.get("value")),
                        "invalid quantity")
                quantities += 1
            if kind == "AMTTYPE" and cell.get("value"):
                # No rounding, binary floating point or silent format conversion.
                require(re.fullmatch(r"-?[0-9]+(?:\.[0-9]{1,2})?", cell.get("value")),
                        "unsupported monetary precision")
                amounts_digest.update(cell.get('value').encode('ascii') + b'\0')
                amounts += 1
            cells += 1
    require(amounts, "report contains no monetary values")
    if name == "InventoryValuationSummary":
        require(quantities, "inventory report contains no quantities")
    # Ignore only indentation between elements. Preserve meaningful whitespace,
    # column descriptors, account hierarchy, dates, totals and row order.
    for child in report.iter():
        if len(child) and child.text and not child.text.strip():
            child.text = None
        if child.tail and not child.tail.strip():
            child.tail = None
    normal = ET.canonicalize(ET.tostring(report, encoding="unicode"))
    extra = ({"monetary_sha256": amounts_digest.hexdigest()}
             if acceptance and name == "TrialBalance" else {})
    return {**extra, "rows": row_count, "columns": col_count, "cells": cells, "amounts": amounts,
            "sha256": hashlib.sha256(normal.encode("utf-8")).hexdigest()}


def _parse(xml, scope):
    require(isinstance(xml, str) and 0 < len(xml) <= MAX_XML and
            not re.search(r"<!\s*(DOCTYPE|ENTITY)", xml, re.I), "unsafe or oversized XML")
    try:
        root = ET.fromstring(xml)
    except ET.ParseError:
        raise ValidationError("unreadable qbXML") from None
    require(root.tag == "QBXML" and len(root) == 1, "bad qbXML envelope")
    messages = _one(root, "QBXMLMsgsRs")
    require(len(messages) == len(_names(scope)) + 1, "partial response")
    items = {}
    for msg in messages:
        ident = _positive(msg.get("requestID"))
        require(ident not in items and ident <= len(_names(scope)) + 1, "wrong request ID")
        expected = "HostQueryRs" if ident == 1 else "GeneralSummaryReportQueryRs"
        require(msg.tag == expected and msg.get("statusCode") == "0" and
                msg.get("statusSeverity") == "Info", "SDK response failed or has warnings")
        items[ident] = msg
    host = _one(items[1], "HostRet")
    require(_text(host, "IsAutomaticLogin").lower() in ("false", "0"),
            "interactive Desktop session required")
    details = {name: _text(host, name) for name in HOST_FIELDS}
    reports = {name: _report(_one(items[i], "ReportRet"),
                             scope["basis"] if name in REPORTS else "None", name,
                             scope.get("acceptance", False))
               for i, name in enumerate(_names(scope), 2)}
    return {"host": details, "reports": reports}


def _processor():
    require(os.name == "nt", "interactive Windows Desktop is required")
    from win32com.client import constants, gencache
    rp = gencache.EnsureDispatch("QBXMLRP2.RequestProcessor")
    return rp, constants.localQBD, constants.qbFileOpenDoNotCare


def _query(path, scope):
    processor, local, mode = _processor()
    processor.OpenConnection2("", "SlowBooks QBW validation", local)
    try:
        # Attach only to the company already open interactively.
        ticket = processor.BeginSession("", mode)
        try:
            for attempt in range(2):
                current = processor.GetCurrentCompanyFileName(ticket)
                require(current and Path(current).samefile(path), "unexpected active company")
                if attempt == 0:
                    body = processor.ProcessRequest(ticket, _request(scope))
        finally:
            processor.EndSession(ticket)
    finally:
        processor.CloseConnection()
    return _parse(body, scope)


def _source(path):
    path = Path(path)
    require(path.suffix.lower() == ".qbw" and path.is_file() and
            not path.is_symlink() and path.stat().st_size > 0, "expected a regular QBW copy")
    return path


def capture(source, role, start, end, basis, *, confirm=input, acceptance=False, native_reopen=False):
    """Capture before/after reports on a disposable copy only.

    The original remains closed and is checked before and after. Opening a
    company in Desktop may update the disposable working file and its sidecars.
    """
    source = _source(source)
    require(role in ("reference", "candidate"), "unsupported evidence role")
    scope = _scope(start, end, basis)
    if acceptance:
        scope["acceptance"] = True
    if native_reopen:
        import desktop_readback
        from sdk_export import _local, _closed
        require(not acceptance, "read-only Desktop trial required")
        desktop_readback.stage._enabled()
        _local(source)
        _closed(source)
    original = _digest(source)
    with tempfile.TemporaryDirectory(prefix="qbw-validation-") as temp:
        work = Path(temp) / "Validation.qbw"
        if native_reopen:
            _local(work)
        shutil.copyfile(source, work)
        require(_digest(work) == original and not work.samefile(source), "copy verification failed")
        identity = work.stat()
        first = after_edit = None
        for phase in ("open", "reopen"):
            instruction = ("Open" if phase == "open" else "Close the company and reopen")
            require(confirm(f"{instruction} this disposable copy in QuickBooks Desktop: {work}\n"
                            "Run File > Utilities > Verify Data now. If there were no errors, "
                            "repairs or upgrades, enter CLEAN: ") == "CLEAN",
                    "operator did not confirm a clean Verify Data result")
            require(not work.is_symlink() and os.path.samestat(identity, work.stat()),
                    "staged company was replaced")
            result = _query(work, scope)
            if first is None:
                first = result
                if acceptance:
                    require(confirm("On this disposable copy only, enter the authorized "
                                    "in-period test transaction, save and check its details. "
                                    "Enter SAVED: ") == "SAVED", "edit was not confirmed")
                    require(not work.is_symlink() and os.path.samestat(identity, work.stat()),
                            "staged company was replaced")
                    after_edit = _query(work, scope)
                    require(first["host"] == after_edit["host"], "host changed during edit")
                    require(first["reports"]["TrialBalance"]["monetary_sha256"] !=
                            after_edit["reports"]["TrialBalance"]["monetary_sha256"],
                            "expected a trial balance change")
            else:
                require((after_edit or first) == result, "host or report changed after reopen")
                if acceptance:
                    require(confirm("Check the saved transaction details and links against "
                                    "the test plan. Enter PERSISTED: ") == "PERSISTED",
                            "transaction persistence was not confirmed")
        require(confirm("Close the disposable company in QuickBooks. Enter CLOSED: ") == "CLOSED",
                "closing the disposable company was not confirmed")
        if native_reopen:
            require(not work.is_symlink() and os.path.samestat(identity, work.stat()),
                    "staged company was replaced")
            _closed(work)
            _closed(source)
            readback = desktop_readback.compare(source, work)
            require(readback["matching"], "closed file readback differs")
        if acceptance:
            require(not work.is_symlink() and os.path.samestat(identity, work.stat()),
                    "staged company was replaced")
            saved = _digest(work)
            require(saved != original, "unchanged candidate after transaction")
            require(confirm(f"Independently re-read this closed test file: {work}\n"
                            "Check the edited records and reconcile all linked balances. "
                            "Only on exact agreement enter RECONCILED: ") == "RECONCILED",
                    "native readback not confirmed")
            require(_digest(work) == saved, "closed copy changed during native readback")
    require(_digest(source) == original, "source changed during capture")
    extra = ({"after_edit_reports": after_edit["reports"],
              "saved_transaction_operator_confirmed": True,
              "native_reconciliation_operator_confirmed": True} if acceptance else {})
    if native_reopen:
        extra["closed_readback"] = readback
    return {"format": ACCEPTANCE_FORMAT if acceptance else FORMAT, **extra,
            "role": role, "source_sha256": original, "scope": scope,
            "verify_data_operator_confirmed_twice": True, "reopen_operator_confirmed": True,
            "reports_match_after_reopen": True, **first}


def _validate_evidence(item, source, role):
    require(isinstance(item, dict) and item.get("format") in (FORMAT, ACCEPTANCE_FORMAT) and item.get("role") == role,
            "unrecognized evidence")
    require(item.get("source_sha256") == _digest(_source(source)), "QBW digest differs")
    for field in ("verify_data_operator_confirmed_twice", "reopen_operator_confirmed",
                  "reports_match_after_reopen"):
        require(item.get(field) is True, "missing Verify Data or reopen evidence")
    scope = item.get("scope")
    acceptance = item["format"] == ACCEPTANCE_FORMAT
    expected_keys = {"start", "end", "basis"} | ({"acceptance"} if acceptance else set())
    require(isinstance(scope, dict) and set(scope) == expected_keys and
            scope.get("acceptance", False) is acceptance, "invalid evidence scope")
    _scope(scope["start"], scope["end"], scope["basis"])
    host = item.get("host")
    require(isinstance(host, dict) and set(host) == set(HOST_FIELDS)
            and all(isinstance(v, str) and v.strip() for v in host.values()),
            "incomplete QuickBooks version evidence")
    _validate_reports(item.get("reports"), scope)
    if "closed_readback" in item:
        from desktop_readback import KINDS
        check = item["closed_readback"]
        require(not acceptance and isinstance(check, dict) and
                check.get("format") == "sa17-closed-readback-v1" and
                check.get("matching") is True and check.get("engine_verified") is False and
                check.get("desktop_verified") is False and check.get("postable") is False and
                check.get("reference") == check.get("candidate") and
                isinstance(check.get("reference"), dict) and
                all(type(check["reference"].get(k)) is int and check["reference"][k] > 0
                    for k in ("tables", "rows", "cells", "posting_lines")) and
                check.get("differences") == {
                    k: dict(missing=0, additional=0, **({"affected_tables": 0}
                            if k in ("schema", "row") else {}))
                    for k in ("schema", "row", *KINDS)}, "invalid native reopen evidence")
    if acceptance:
        require(item.get("saved_transaction_operator_confirmed") is True and
                item.get("native_reconciliation_operator_confirmed") is True,
                "missing edit or reconciliation confirmation")
        _validate_reports(item.get("after_edit_reports"), scope)
        for field in ("sha256", "monetary_sha256"):
            require(item["reports"]["TrialBalance"][field] !=
                    item["after_edit_reports"]["TrialBalance"][field], "unchanged trial balance")


def _validate_reports(reports, scope):
    require(isinstance(reports, dict) and set(reports) == set(_names(scope)), "missing reports")
    if scope.get("acceptance"):
        trial = reports["TrialBalance"]
        require(isinstance(trial, dict) and isinstance(trial.get("monetary_sha256"), str)
                and re.fullmatch(r"[0-9a-f]{64}", trial["monetary_sha256"]),
                "missing monetary digest")
    for report in reports.values():
        require(isinstance(report, dict) and isinstance(report.get("sha256"), str) and
                re.fullmatch(r"[0-9a-f]{64}", report["sha256"]), "invalid report digest")
        require(all(type(report.get(k)) is int and report[k] > 0
                    for k in ("rows", "columns", "cells", "amounts")) and
                report["amounts"] <= report["cells"] <= report["rows"] * report["columns"],
                "invalid report counts")


def compare(reference, candidate, reference_evidence, candidate_evidence):
    """Check local consistency, never treat an unsigned JSON file as proof of origin."""
    _validate_evidence(reference_evidence, reference, "reference")
    _validate_evidence(candidate_evidence, candidate, "candidate")
    require(reference_evidence["source_sha256"] != candidate_evidence["source_sha256"],
            "reference and candidate have identical bytes")
    for key in ("scope", "host", "reports"):
        require(reference_evidence[key] == candidate_evidence[key], key + " differ")
    native = "closed_readback" in candidate_evidence
    require(native == ("closed_readback" in reference_evidence), "different reopen checks")
    edited = candidate_evidence["format"] == ACCEPTANCE_FORMAT
    if edited:
        require(reference_evidence["after_edit_reports"] == candidate_evidence["after_edit_reports"],
                "reports differ after edit")
    return {"closed_readback_checked": native, "matching_reports": len(candidate_evidence["reports"]),
            "matching_cells": sum(v["cells"] for v in candidate_evidence["reports"].values()),
            "verify_data": "operator-confirmed", "reopen": "operator-confirmed",
            "evidence_origin_authenticated": False, "edit_save_tested": edited,
            "matching_reports_after_edit": len(candidate_evidence["reports"]) if edited else 0,
            "native_reconciliation": "operator-confirmed" if edited else "untested",
            "production_compatibility_certified": False, "postable": False}


def _read(path):
    def unique(pairs):
        result = dict(pairs)
        require(len(result) == len(pairs), "duplicate evidence key")
        return result
    with open(path, "rb") as f:
        raw = f.read(MAX_EVIDENCE + 1)
    require(len(raw) <= MAX_EVIDENCE, "evidence too large")
    return json.loads(raw, object_pairs_hook=unique)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    live = commands.add_parser("capture")
    live.add_argument("role", choices=("reference", "candidate"))
    live.add_argument("source")
    live.add_argument("evidence")
    live.add_argument("--start", required=True)
    live.add_argument("--end", required=True)
    live.add_argument("--basis", choices=("Accrual", "Cash"), required=True)
    mode = live.add_mutually_exclusive_group()
    mode.add_argument("--native-reopen", action="store_true",
                      help="require exact closed SA17 decoded rows after read-only reopen")
    mode.add_argument("--acceptance", action="store_true",
                      help="require subledgers, an operator edit and native reconciliation")
    offline = commands.add_parser("compare")
    for name in ("reference", "candidate", "reference_evidence", "candidate_evidence"):
        offline.add_argument(name)
    args = parser.parse_args(argv)
    try:
        if args.command == "capture":
            require(os.name == "nt", "Windows required")
            dest = Path(args.evidence)
            require(dest.suffix.lower() == ".json" and not os.path.lexists(dest),
                    "expected a new JSON evidence file")
            data = capture(args.source, args.role, args.start, args.end, args.basis,
                           acceptance=args.acceptance, native_reopen=args.native_reopen)
            with dest.open("x", encoding="utf-8") as f:
                json.dump(data, f, sort_keys=True)
            print("Recorded local evidence from interactive query sessions.")
        else:
            result = compare(args.reference, args.candidate,
                             _read(args.reference_evidence), _read(args.candidate_evidence))
            print(json.dumps(result, sort_keys=True))
    except Exception as exc:
        # SDK errors can contain private company names or financial values.
        parser.exit(1, f"Desktop validation incomplete ({type(exc).__name__}). No approval issued.\n")


if __name__ == "__main__":
    main()
