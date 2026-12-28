"""Read-only native accounting migration preflight; no SlowBooks posting.

Accept only local, trusted output from the patched SA11 decoder. The
diagnostic tables are assertions, not cryptographic proof of provenance.
Return aggregate results suitable for a future migration preview screen.
Do not call directly on arbitrary uploaded databases.
"""
import contextlib
import io
import json
from pathlib import Path
import re
import sqlite3
import tempfile
from snapshot_checks import metrics, forwarding, VerificationError

REPORTS={"_export_report","_forwarding_report","_allocation_report"}
REQUIRED={"abmc_account_user","abmc_account_internal","abmc_customer_internal","abmc_vendor_internal"}


class PreviewError(ValueError):
    pass


def gate(db):
    names={n for n, in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    if not all(re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*",n) for n in names):
        raise PreviewError("invalid source table name")
    if not REPORTS|REQUIRED <= names:
        raise PreviewError("required reports or accounts missing")
    if db.execute("PRAGMA integrity_check").fetchone()!=("ok",):
        raise PreviewError("source integrity check failed")
    try:
        allocation = metrics(db, "_allocation_report")
        forward = forwarding(db)
    except VerificationError as exc:
        raise PreviewError("invalid diagnostic reports") from exc
    if allocation.get("synthetic_fixture") not in (None,0):
        raise PreviewError("synthetic fixture cannot be imported as native QuickBooks data")
    if "native_candidate" in allocation and allocation["native_candidate"]!=1:
        raise PreviewError("source not classified as a native QuickBooks candidate")
    if allocation.get("verified_layout")!=1 or type(allocation.get("free_pages")) is not int or allocation["free_pages"]<0:
        raise PreviewError("unverified dbspace allocation")
    ids=set()
    rows={}
    for n,tid,exported,failed,catalog,partial in db.execute(
        "SELECT table_name,table_id,exported,failed,catalog_rows,long_incomplete FROM _export_report"
    ):
        if not isinstance(n,str) or n in rows or type(exported) is not int or exported<0 or failed!=0 or partial!=0 or exported!=catalog:
            raise PreviewError("unreconciled row count")
        if type(tid) is not int or tid<0 or tid in ids or any(type(i) is not int for i in (failed,catalog,partial)):
            raise PreviewError("invalid report identity or counters")
        ids.add(tid)
        rows[n]=exported
        if n in names:
            if db.execute('SELECT count(*) FROM "'+n+'"').fetchone()[0]!=exported:
                raise PreviewError("row count differs from report")
        elif exported:
            raise PreviewError("populated source table missing")
    if not names-REPORTS <= rows.keys():
        raise PreviewError("unreported source table")
    return {"populated_tables":sum(v>0 for v in rows.values()),"rows":sum(rows.values()),
            "catalog_count_mismatches":0,"free_pages":allocation["free_pages"],
            "forwarding_resolved":forward["resolved"]}


def reconciliation(db):
    import ledger11
    import check11
    ledger11.NOT_CENTS.clear()
    entries=ledger11.entries(db);names=ledger11.Names(db)
    # Legacy checker prints balances/identifiers on failure; never expose
    # that output from a migration preview, including on validation failure.
    with contextlib.redirect_stdout(io.StringIO()):
        failures=[check11.check_transactions(entries),check11.check_accounts(db,entries,names),
                  check11.check_customers(db,entries,names),check11.check_vendors(db,entries,names),
                  check11.check_open_items(db,entries,names)]
    if any(failures) or ledger11.NOT_CENTS:
        raise PreviewError("accounting reconciliation failed")
    return {"posting_entries":len(entries),
            "account_balances":db.execute("SELECT count(*) FROM abmc_account_internal").fetchone()[0],
            "customer_balances":db.execute("SELECT count(*) FROM abmc_customer_internal").fetchone()[0],
            "vendor_balances":db.execute("SELECT count(*) FROM abmc_vendor_internal").fetchone()[0],
            "subcent_values_rounded":len(ledger11.NOT_CENTS),
            "reconciled":True}


def preview(path):
    with tempfile.TemporaryDirectory(prefix="native-qbw-preview-") as directory:
        target=Path(directory,"snapshot.sqlite")
        with contextlib.closing(sqlite3.connect(Path(path).resolve().as_uri()+"?mode=ro",uri=True)) as src:
            with contextlib.closing(sqlite3.connect(target)) as out:
                src.backup(out)
        with contextlib.closing(sqlite3.connect(target)) as db:
            db.execute("PRAGMA query_only=ON");db.execute("PRAGMA trusted_schema=OFF")
            return {"format":"native-qbw-decoded-preview-v1",**gate(db),**reconciliation(db),
                    "native_engine_compatible":False,"postable":False,"source_template_required":True,
                    "source_provenance_verified":False,
                    "source_classification":"unverified-native-style-candidate"}


if __name__=="__main__":
    import argparse
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("trusted_decoder_sqlite")
    a=p.parse_args()
    try:print(json.dumps(preview(a.trusted_decoder_sqlite),sort_keys=True))
    except (OSError,ValueError,sqlite3.Error,KeyError,TypeError):
        p.exit(1,"Native accounting preview refused; nothing posted.\n")
