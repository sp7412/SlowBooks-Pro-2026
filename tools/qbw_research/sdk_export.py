"""Reviewed manual journals from disposable SlowBooks books to a Desktop lab copy.

Only an authorized, in-process lab caller may supply the clean read session,
the reviewed account crosswalk and both paths. No uploaded XML, arbitrary
requests, unattended authentication, automatic retries or live ledger writes.
"""

from collections import Counter
from contextlib import closing, contextmanager
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
import os
from pathlib import Path
import re
import shutil
import sqlite3
import tempfile
import xml.etree.ElementTree as ET

import quickbooks_validation as desktop
from quickbooks_validation import ValidationError, require, _one, _text, _digest

# No party-, product-, tax- or control-account mappings.
TYPES = {
    "bank": "Bank",
    "income": "Income",
    "expense": "Expense",
    "other_income": "OtherIncome",
    "other_expense": "OtherExpense",
}


@dataclass(frozen=True)
class Journal:
    day: date
    reference: str
    # Immutable tuples of (side, reviewed Desktop ListID, exact cents).
    lines: tuple
    accounts: tuple


def _identifier(value):
    require(
        isinstance(value, str) and re.fullmatch("[A-Za-z0-9-]{1,36}", value),
        "unsupported SDK ID",
    )
    return value


def _enabled():
    require(
        os.environ.get("SLOWBOOKS_QBW_PREVIEW") == "1"
        and os.environ.get("SLOWBOOKS_QBW_SDK_LAB") == "1",
        "SDK lab disabled",
    )


MAX_JOURNALS = 25
MAX_SPLITS = 50


def prepare(db, end, accounts):
    """Retain the original single-journal contract."""
    journals = prepare_batch(db, end, end, accounts)
    require(len(journals) == 1, "requires exactly one test journal")
    return journals[0]


def prepare_batch(db, start, end, accounts):
    """The dates bound the entire synthetic company, never a partial export."""
    _enabled()
    from app.models.accounts import Account, detail_type_problem
    from app.models.transactions import (
        Transaction,
        TransactionLine,
        READ_ALL,
        LEDGER_BASIS_OPTION,
    )
    import slowbooks_source

    require(
        type(start) is type(end) is date
        and start <= end
        and not (db.new or db.deleted or db.dirty),
        "clean company read transaction required",
    )
    require(
        type(accounts) is dict and all(type(k) is int for k in accounts),
        "explicit source account mapping required",
    )
    with db.no_autoflush, closing(sqlite3.connect(":memory:")) as out:
        transactions = (
            db.query(Transaction)
            .populate_existing()
            .order_by(Transaction.date, Transaction.id)
            .limit(MAX_JOURNALS + 1)
            .all()
        )
        require(
            1 <= len(transactions) <= MAX_JOURNALS, "journal count outside lab bounds"
        )
        for tx in transactions:
            require(
                tx.source_type == "manual"
                and start <= tx.date <= end
                and not tx.is_adjusting
                and all(
                    getattr(tx, k) is None
                    for k in (
                        "source_id",
                        "source_ref",
                        "source_kind",
                        "source_difference",
                        "replaces_id",
                        "replaced_by_id",
                        "class_id",
                        "job_id",
                        "vendor_id",
                    )
                ),
                "unmapped or ineligible journal",
            )
            require(
                isinstance(tx.reference, str)
                and re.fullmatch("SB[0-9A-Z]{1,9}", tx.reference),
                "expected unique SB lab reference",
            )
        require(
            len({tx.reference for tx in transactions}) == len(transactions),
            "duplicate source journal reference",
        )
        split_counts = Counter()
        eligible = {tx.id for tx in transactions}
        lines = (
            db.query(TransactionLine)
            .populate_existing()
            .execution_options(**{LEDGER_BASIS_OPTION: READ_ALL})
            .order_by(TransactionLine.id)
            .limit(MAX_SPLITS * len(transactions) + 1)
            .all()
        )
        split_counts.update(line.transaction_id for line in lines)
        require(
            set(split_counts) == eligible
            and all(2 <= n <= MAX_SPLITS for n in split_counts.values())
            and all(
                line.basis == "both"
                and not line.is_billable
                and not line.cleared
                and all(
                    getattr(line, k) is None
                    for k in (
                        "job_id",
                        "class_id",
                        "cost_code_id",
                        "customer_id",
                        "cost_type",
                        "equipment_id",
                        "function",
                        "billed_invoice_line_id",
                        "reconciliation_id",
                        "deposit_transaction_id",
                        "recognizes_invoice_id",
                        "recognizes_bill_id",
                    )
                )
                for line in lines
            ),
            "unsupported split or dimension",
        )
        require(
            set(accounts) == {line.account_id for line in lines}
            and len({_identifier(v).casefold() for v in accounts.values()})
            == len(accounts)
            >= 2,
            "missing, extraneous or overlapping mapping",
        )
        targets = []
        for key, target in sorted(accounts.items()):
            a = db.get(Account, key, populate_existing=True)
            require(
                a
                and a.is_active
                and a.detail_type in TYPES
                and not detail_type_problem(
                    a.detail_type, a.account_type, a.bank_kind, a.account_number
                ),
                "unsupported source account",
            )
            targets.append((target, TYPES[a.detail_type]))
        slowbooks_source._project(db, out, end)
        journals = []
        net = Counter()
        for tx in transactions:
            mapped = []
            for key, dr, cr in out.execute(
                "SELECT account_id,debit,credit FROM postings WHERE journal_id=? ORDER BY line_id",
                (tx.id,),
            ):
                cents = int((Decimal(dr) or Decimal(cr)) * 100)
                require(0 < cents < 10**11, "amount outside lab bounds")
                mapped.append(
                    ("Debit" if Decimal(dr) else "Credit", accounts[key], cents)
                )
                net[key] += cents if Decimal(dr) else -cents
            participating = {key for _, key, _ in mapped}
            require(
                len(participating) >= 2
                and split_counts[tx.id] == len(mapped)
                and sum(n if side == "Debit" else -n for side, _, n in mapped) == 0,
                "posting projection mismatch",
            )
            journals.append(
                Journal(
                    tx.date,
                    tx.reference,
                    tuple(mapped),
                    tuple(pair for pair in targets if pair[0] in participating),
                )
            )
        require(any(net.values()), "trial balance would not change")
        return tuple(journals)


def _send(call, action, pairs=(), journal=None, *, absent=False):
    require(
        action in ("JournalEntryAdd", "JournalEntryQuery", "AccountQuery", "HostQuery")
        and (journal is not None) == (action == "JournalEntryAdd")
        and (not absent or action == "JournalEntryQuery"),
        "unsupported operation",
    )
    root = ET.Element("QBXML")
    msgs = ET.SubElement(root, "QBXMLMsgsRq", onError="stopOnError")
    req = ET.SubElement(msgs, action + "Rq", requestID="1")
    for k, v in pairs:
        ET.SubElement(req, k).text = v
    if journal is not None:
        add = ET.SubElement(req, "JournalEntryAdd")
        ET.SubElement(add, "TxnDate").text = journal.day.isoformat()
        ET.SubElement(add, "RefNumber").text = journal.reference
        for side, account, n in journal.lines:
            line = ET.SubElement(add, "Journal" + side + "Line")
            ET.SubElement(ET.SubElement(line, "AccountRef"), "ListID").text = account
            ET.SubElement(line, "Amount").text = f"{n//100}.{n%100:02}"
    xml = call(
        '<?xml version="1.0"?><?qbxml version="7.0"?>'
        + ET.tostring(root, encoding="unicode")
    )
    require(
        isinstance(xml, str) and 0 < len(xml) < 1024 * 1024 and "<!" not in xml,
        "unexpected response format",
    )
    try:
        root = ET.fromstring(xml)
    except ET.ParseError:
        raise ValidationError("malformed response") from None
    require(root.tag == "QBXML" and len(root) == 1, "unexpected envelope")
    msgs = _one(root, "QBXMLMsgsRs")
    require(len(msgs) == 1, "unexpected response count")
    msg = _one(msgs, action + "Rs")
    require(
        msg.get("requestID") == "1"
        and msg.get("statusSeverity") == "Info"
        and msg.get("statusCode") in (("0", "1") if absent else ("0",))
        and msg.get("iteratorRemainingCount", "0") == "0"
        and msg.get("retCount", str(len(msg))) == str(len(msg)),
        "SDK error or incomplete result",
    )
    if absent:
        require(len(msg) == 0, "journal reference already present")
    return msg


def _verify(msg, journal, txn=None):
    require(len(msg) == 1, "ambiguous transaction response")
    row = _one(msg, "JournalEntryRet")
    got = _identifier(_text(row, "TxnID"))
    require(
        (txn is None or got == txn)
        and _text(row, "RefNumber") == journal.reference
        and _text(row, "TxnDate") == journal.day.isoformat()
        and len(row.findall("IsAdjustment")) <= 1
        and row.findtext("IsAdjustment", "false").lower() in ("false", "0"),
        "journal identity mismatch",
    )
    observed = Counter()
    for line in row:
        if line.tag not in ("JournalDebitLine", "JournalCreditLine"):
            require(
                line.tag
                in (
                    "TxnID",
                    "TimeCreated",
                    "TimeModified",
                    "EditSequence",
                    "TxnNumber",
                    "TxnDate",
                    "RefNumber",
                    "IsAdjustment",
                ),
                "unexpected journal metadata",
            )
            continue
        require(
            all(
                child.tag in ("TxnLineID", "AccountRef", "Amount", "BillableStatus")
                for child in line
            )
            and len(line.findall("BillableStatus")) <= 1
            and line.findtext("BillableStatus", "NotBillable") == "NotBillable",
            "unexpected split metadata",
        )
        amount = _text(line, "Amount")
        require(
            re.fullmatch(r"[0-9]{1,9}(?:\.[0-9]{1,2})?", amount), "inexact SDK amount"
        )
        side = "Debit" if line.tag == "JournalDebitLine" else "Credit"
        # Parse the validated digits directly so ambient Decimal precision
        # cannot round a one-cent mismatch away during readback.
        whole, _, fraction = amount.partition(".")
        cents = int(whole) * 100 + int(fraction.ljust(2, "0"))
        observed[side, _text(_one(line, "AccountRef"), "ListID"), cents] += 1
    require(observed == Counter(journal.lines), "SDK split mismatch")
    return got


def _readback(call, journal, txn):
    msg = _send(
        call, "JournalEntryQuery", [("TxnID", txn), ("IncludeLineItems", "true")]
    )
    _verify(msg, journal, txn)


def _absent(call, journal):
    _send(call, "JournalEntryQuery", [("RefNumber", journal.reference)], absent=True)


def _check_targets(call, targets):
    names = {}
    for target, kind in targets.items():
        msg = _send(call, "AccountQuery", [("ListID", target)])
        a = _one(msg, "AccountRet")
        require(
            len(msg) == 1
            and _text(a, "ListID") == target
            and _text(a, "IsActive").lower() in ("true", "1")
            and _text(a, "AccountType") == kind
            and a.find("SpecialAccountType") is None,
            "unsupported or inactive target",
        )
        names[target] = _text(a, "FullName")
    require(
        len({name.casefold() for name in names.values()}) == len(names),
        "ambiguous target account names",
    )
    return names


def _transfer_batch(call, journals, confirm, baseline, native=None):
    count = len(journals)
    require(
        1 <= count <= MAX_JOURNALS and len({j.reference for j in journals}) == count,
        "ambiguous batch",
    )
    targets = {}
    for journal in journals:
        for target, kind in journal.accounts:
            require(
                targets.setdefault(target, kind) == kind, "conflicting account mapping"
            )
    names = _check_targets(call, targets)
    require(set(names.values()) <= baseline.keys(), "missing trial balance target")
    if native is not None:
        import sdk_readback

        native_plan = sdk_readback.expected(native, journals, names)
    expected = baseline.copy()
    for journal in journals:
        for side, target, cents in journal.lines:
            expected[names[target]] += cents if side == "Debit" else -cents
    for journal in journals:
        _absent(call, journal)
    approval = "POST" if count == 1 else f"POST {count}"
    require(
        confirm(
            f"Confirm the crosswalk, authorized base and all {count} reviewed journal(s). Enter {approval}: "
        )
        == approval,
        "edit declined",
    )
    # Review can take time. Recheck the entire map before the first write.
    require(_check_targets(call, targets) == names, "target renamed after review")
    ids = []
    for journal in journals:
        # Recheck after operator review and any preceding edits. No retries,
        # including if the preceding edit succeeded and a later check fails.
        _absent(call, journal)
        added = _send(call, "JournalEntryAdd", journal=journal)
        txn = _verify(added, journal)
        require(
            txn.casefold() not in {x.casefold() for x in ids},
            "reused Desktop transaction ID",
        )
        _readback(call, journal, txn)
        ids.append(txn)
    return tuple(ids), expected, native_plan if native is not None else None


def _identity(work, identity):
    require(
        not work.is_symlink()
        and work.stat().st_nlink == 1
        and os.path.samestat(work.stat(), identity),
        "test copy replaced or linked",
    )


@contextmanager
def _session(work, identity):
    from win32com.client import constants

    rp, local, _ = desktop._processor()
    rp.OpenConnection2("", "SlowBooks disposable journal lab", local)
    try:
        ticket = rp.BeginSession("", constants.qbFileOpenSingleUser)
        try:

            def check():
                _identity(work, identity)
                current = rp.GetCurrentCompanyFileName(ticket)
                require(current and work.samefile(current), "wrong active company")

            def call(request):
                check()
                value = rp.ProcessRequest(ticket, request)
                check()
                return value

            host = _one(_send(call, "HostQuery"), "HostRet")
            require(
                _text(host, "IsAutomaticLogin").lower() in ("false", "0")
                and _text(host, "Country") == "US"
                and "7.0" in [v.text for v in host.findall("SupportedQBXMLVersion")],
                "interactive US Desktop with qbXML 7.0 required",
            )
            yield call
        finally:
            rp.EndSession(ticket)
    finally:
        rp.CloseConnection()


def _reports(call, scope):
    from desktop_reports import _rows

    raw = call(desktop._request(scope))
    checked = desktop._parse(raw, scope)
    # A changed report heading alone must never count as an edit.
    root = ET.fromstring(raw)
    report = root.find(
        "./QBXMLMsgsRs/GeneralSummaryReportQueryRs[@requestID='2']/ReportRet"
    )
    checked["trial_amounts"] = desktop._report(report, "Accrual", "TrialBalance", True)[
        "monetary_sha256"
    ]
    rows = _rows(report, trial=True)
    checked["balances"] = {
        name: debit - credit
        for name, (debit, credit) in rows.items()
        if name != "TOTAL"
    }
    checked["income"] = {}
    for index, statement in enumerate(desktop.REPORTS[1:], 3):
        node = root.find(
            f"./QBXMLMsgsRs/GeneralSummaryReportQueryRs[@requestID='{index}']/ReportRet"
        )
        statement_rows = _rows(node, trial=False)
        require("Net Income" in statement_rows, "missing net income")
        checked["income"][statement] = statement_rows["Net Income"][0]
    return checked


def _trial(work, journals, confirm, native=None):
    identity = work.stat()
    scope = desktop._scope(
        journals[0].day.isoformat(), journals[-1].day.isoformat(), "Accrual"
    )

    def clean(instruction):
        require(
            confirm(
                f"{instruction} {work} in single-user Desktop. Run Verify Data. If clean with no upgrade or repair enter CLEAN: "
            )
            == "CLEAN",
            "clean Verify Data required",
        )
        _identity(work, identity)

    clean("Open")
    with _session(work, identity) as call:
        before = _reports(call, scope)
        ids, expected, plan = _transfer_batch(
            call, journals, confirm, before["balances"], native
        )
        after = _reports(call, scope)
    require(
        before["host"] == after["host"]
        and before["trial_amounts"] != after["trial_amounts"]
        and after["balances"] == expected,
        "unexpected trial balance effects",
    )
    # All allowed non-bank targets are income or expense accounts. A debit
    # to either reduces income, a credit increases it. Both statements must
    # reflect the entire batch, so cross-year closing effects are unsupported.
    kinds = {target: kind for journal in journals for target, kind in journal.accounts}
    income_delta = sum(
        cents if side == "Credit" else -cents
        for journal in journals
        for side, target, cents in journal.lines
        if kinds[target] != "Bank"
    )
    require(
        all(
            after["income"][name] - value == income_delta
            for name, value in before["income"].items()
        ),
        "unexpected net income effects",
    )
    clean("Close and reopen")
    with _session(work, identity) as call:
        for journal, txn in zip(journals, ids, strict=True):
            _readback(call, journal, txn)
        require(_reports(call, scope) == after, "report persistence mismatch")
    require(
        confirm("Reconcile expected changes and close this company. Enter CLOSED: ")
        == "CLOSED",
        "closed and reconciled copy required",
    )
    _identity(work, identity)
    return plan


def _local(path):
    """Reject network, device, reparse-point and alternate-stream paths."""
    import win32file
    from stat import FILE_ATTRIBUTE_REPARSE_POINT

    require(
        path.is_absolute()
        and re.fullmatch("[A-Za-z]:", path.drive)
        and ":" not in str(path)[2:]
        and ".." not in path.parts
        and win32file.GetDriveType(path.anchor) == 3
        and all(
            not (
                parent.stat(follow_symlinks=False).st_file_attributes
                & FILE_ATTRIBUTE_REPARSE_POINT
            )
            for parent in path.parents
        ),
        "private local fixed disk paths required",
    )


def _closed(path):
    """Fail if the file cannot be opened exclusively for reading."""
    import win32file

    handle = win32file.CreateFile(
        str(path), win32file.GENERIC_READ, 0, None, win32file.OPEN_EXISTING, 0, None
    )
    handle.Close()


def export_lab(db, end, accounts, source, destination):
    """Interactive Windows test only. All failures require a fresh trial."""
    journal = prepare(db, end, accounts)
    require(os.name == "nt", "Windows Desktop lab required")
    _local(Path(source))
    _local(Path(destination))
    return _publish(journal, source, destination)


def export_batch_lab(
    db, start, end, accounts, source, destination, *, reviewed, native_readback=False
):
    """Require exact operator-reviewed source projection before opening Desktop."""
    journals = prepare_batch(db, start, end, accounts)
    require(
        type(reviewed) is tuple and reviewed == journals,
        "source or mapping changed since review",
    )
    require(os.name == "nt", "Windows Desktop lab required")
    _local(Path(source))
    _local(Path(destination))
    return _publish(journals, source, destination, native_readback=native_readback)


def _publish(journal, source, destination, *, native_readback=False):
    journals = (journal,) if isinstance(journal, Journal) else journal
    base, dest = desktop._source(source), Path(destination)
    require(
        dest.suffix.lower() == ".qbw"
        and not os.path.lexists(dest)
        and base.stat().st_nlink == 1,
        "new QBW destination and unlinked source required",
    )
    require(
        input(
            "Confirm authorized synthetic books only and a closed disposable base. Enter LAB: "
        )
        == "LAB",
        "operator refused lab copy",
    )
    _closed(base)
    original = _digest(base)
    with tempfile.TemporaryDirectory(dir=dest.parent, prefix="sdk-lab-") as tmp:
        work = Path(tmp) / "Trial.qbw"
        shutil.copyfile(base, work)
        require(_digest(work) == original and not work.samefile(base), "copy mismatch")
        try:
            native = None
            if native_readback:
                import sdk_readback

                native = sdk_readback.project(work)
                require(_digest(work) == original, "changed baseline")
            plan = _trial(work, journals, input, native)
            _closed(work)
            saved = _digest(work)
            if native_readback:
                sdk_readback.check(native, sdk_readback.project(work), plan)
            _closed(work)
            _closed(base)
        except Exception:
            raise ValidationError(
                "SDK trial refused or incomplete. Close and discard the trial. Never retry it."
            ) from None
        require(
            _digest(base) == original and _digest(work) == saved != original,
            "unexpected source or output digest",
        )
        os.link(work, dest)
    return dict(
        format="slowbooks-sdk-journal-lab-v1",
        journals=len(journals),
        splits=sum(len(j.lines) for j in journals),
        sdk_readback=True,
        report_persistence=True,
        trial_balance_deltas_verified=True,
        net_income_deltas_verified=True,
        verify_data_operator_confirmed=True,
        native_projection_checked=native_readback,
        native_writer_verified=False,
        whole_company_export=False,
    )
