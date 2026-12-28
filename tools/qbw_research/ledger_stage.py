"""Read-only accounting staging contract for verified qbsynth-layout data.

Source IDs are not SlowBooks account IDs; this module cannot post. The caller
must still map to a specific company, enforce closing dates, model subledgers,
check duplicates and reconcile under the production migration workflow.
"""
from __future__ import annotations
import argparse
from collections import defaultdict
from contextlib import closing
import datetime as dt
import json
import sqlite3
import tempfile
from pathlib import Path

from qbsynth.model import KIND_TABLES, parse_cents, fmt_cents
from qbsynth.validate import validate
from qbsynth.fileio import open_sqlite_readonly

DETAILS = (
    ("asset","bank"),("asset","accounts_receivable"),("asset","other_current_asset"),
    ("asset","fixed_asset"),("asset","other_asset"),("liability","accounts_payable"),
    ("liability","credit_card"),("liability","other_current_liability"),("liability","long_term_liability"),
    ("equity","equity"),("income","income"),("cogs","cost_of_goods_sold"),("expense","expense"),
    ("income","other_income"),("expense","other_expense"),
)


class StageError(ValueError):
    pass


def exact_money(v):
    if v is None or v == "": raise StageError("missing posting amount")
    return parse_cents(v)


def stage(path):
    # Validate and map the same private transactionally consistent snapshot;
    # never allow a source edit between validation and staging.
    with tempfile.TemporaryDirectory(prefix="qbw-stage-") as tmp:
        snap = str(Path(tmp, "snapshot.sqlite"))
        with closing(open_sqlite_readonly(path)) as src, closing(sqlite3.connect(snap)) as dest:
            src.backup(dest)
        return _stage_snapshot(snap)


def _stage_snapshot(path):
    # A validated known-layout source is required, not an arbitrary file that
    # happens to have familiar table names. Validation is separate from native
    # decoder completeness; partial genuine databases must not use this path.
    report=validate(path)
    if not report.ok:
        raise StageError("source failed schema/accounting validation")
    with closing(open_sqlite_readonly(path)) as db:
        db.execute("BEGIN")
        if db.execute(
            "SELECT count(*) FROM _export_report WHERE failed IS NULL OR failed!=0 "
            "OR long_incomplete IS NULL OR long_incomplete!=0 OR catalog_rows IS NULL "
            "OR exported IS NULL OR exported!=catalog_rows"
        ).fetchone()[0]:
            raise StageError("source decoder reports incomplete data")
        accounts={}
        for ident,name,parent,ty,num,inactive in db.execute(
            "SELECT account_id,name,parent_id,type,account_num,is_inactive_bool FROM abmc_account_user"
        ):
            if type(ident) is not int or ident in accounts or type(ty) is not int or not 0<=ty<len(DETAILS):
                raise StageError("unsupported account identity or type")
            base,detail=DETAILS[ty]
            accounts[ident]={"source_account_id":ident,"name":name,"parent_source_id":parent,
                            "account_type":base,"detail_type":detail,"account_number":num,
                            "inactive":bool(inactive)}
        groups={}
        balances=defaultdict(int)
        targets=set()
        total=0
        for kind,prefix in KIND_TABLES.items():
            for ident,date,num in db.execute(f"SELECT transaction_id,transaction_date,doc_num FROM {prefix}_header"):
                if ident in groups: raise StageError("duplicate transaction identity")
                if not isinstance(date,str) or dt.date.fromisoformat(date).isoformat()!=date:
                    raise StageError("invalid journal date")
                groups[ident]={"source_transaction_id":ident,"source_kind":kind,"date":date,
                               "reference":num,"lines":[]}
            for target,txn,acct,amt,memo,cust,vend,emp,item,mem,nop in db.execute(
                f"SELECT target_id,transaction_id,account_id,amount_amt,memo,customer_id,vendor_id,employee_id,item_id,"
                f"is_memorized_transaction_bool,is_no_post_bool FROM {prefix}_lineitem"
            ):
                if target in targets or txn not in groups or groups[txn]["source_kind"]!=kind or acct not in accounts:
                    raise StageError("duplicate or unresolved posting line")
                if mem or nop: raise StageError("nonposting record in posting set")
                targets.add(target)
                c=exact_money(amt)
                balances[acct]+=c
                total+=1
                groups[txn]["lines"].append({
                    "source_target_id":target,"source_account_id":acct,
                    "debit":fmt_cents(max(-c,0)),"credit":fmt_cents(max(c,0)),
                    "description":memo,"source_customer_id":cust,"source_vendor_id":vend,
                    "source_employee_id":emp,"source_item_id":item,
                })
        check={ident:exact_money(amt) for ident,amt in db.execute("SELECT account_id,ending_balance_amt FROM abmc_account_internal")}
        if set(check)!=set(accounts) or any(balances[i]!=v for i,v in check.items()):
            raise StageError("account balance mismatch")
        for g in groups.values():
            if not g["lines"] or sum(exact_money(l["credit"])-exact_money(l["debit"]) for l in g["lines"]):
                raise StageError("unbalanced or empty journal")
        links=db.execute("SELECT count(*) FROM abmc_transaction_link").fetchone()[0]
        handled={"abmc_account_user","abmc_account_internal"}
        handled.update(f"{prefix}_{suffix}" for prefix in KIND_TABLES.values() for suffix in ("header","lineitem"))
        unmapped = {name:db.execute('SELECT count(*) FROM "'+name.replace('"','""')+'"').fetchone()[0]
                    for (name,) in db.execute("SELECT name FROM sqlite_master WHERE type='table'")
                    if name not in handled}
        return {"format":"qbw-ledger-stage-v1","postable":False,"native_compatible":False,
                "accounts":list(accounts.values()),"journals":list(groups.values()),
                "posting_lines":total,"application_links_requiring_mapping":links, "unmapped_tables":unmapped}


def main():
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument("verified_synthetic_sqlite")
    a=ap.parse_args()
    try:
        proposed=stage(a.verified_synthetic_sqlite)
    except (ValueError,OSError,sqlite3.Error):
        ap.exit(1,"Accounting staging refused; nothing posted.\n")
    # Default CLI exposes aggregate counts only; actual objects are private
    # and used only inside an explicitly authorized migration adapter.
    print(json.dumps({"accounts":len(proposed["accounts"]),"journals":len(proposed["journals"]),
                     "posting_lines":proposed["posting_lines"],
                     "application_links_requiring_mapping":proposed["application_links_requiring_mapping"],
                     "unmapped_tables":len(proposed["unmapped_tables"]),"postable":False},sort_keys=True))


if __name__=="__main__": main()
