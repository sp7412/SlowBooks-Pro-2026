"""Read-only comparison for an authorized disposable SlowBooks test session.

Trusted in-process input only, never JSON or browser data. The caller owns
the company-scoped session, permissions, snapshot and rollback. No company
is opened by this module. No import key or permission to post is returned.
"""

from collections import Counter
from datetime import date
import os


def _account_matches(db, source):
    from app.models.accounts import Account, detail_type_problem
    from app.services.account_tree import MAX_DEPTH

    # Decline even plausible name-only joins. Check the full parent chain,
    # and never assume a source ID refers to the destination's primary key.
    numbers = Counter(a["account_number"] for a in source)
    chart = {a.account_number: a for a in db.query(Account) if a.account_number}
    pending = {a["source_account_id"]: a for a in source}
    if len(pending) != len(source) or any(type(i) is not int for i in pending):
        raise ValueError("invalid or duplicate source account")
    matched = {}
    for _ in range(MAX_DEPTH):
        progress = {}
        for ident, item in pending.items():
            number = item["account_number"]
            target = chart.get(number)
            parent = item["parent_source_id"]
            if parent is not None and (
                type(parent) is not int or parent not in matched
            ):
                continue
            if (
                target is not None
                and numbers[number] == 1
                and target.is_active
                and not item["inactive"]
                and target.name == item["name"]
                and target.account_type.value == item["account_type"]
                and target.detail_type == item["detail_type"]
                and target.parent_id
                == (matched[parent].id if parent is not None else None)
                and not detail_type_problem(
                    target.detail_type, target.account_type, target.bank_kind, number
                )
            ):
                progress[ident] = target
        if not progress:
            break
        matched.update(progress)
        for ident in progress:
            del pending[ident]
    return matched


def compare_destination(db, plan, kind_names):
    """Compare a ledger_stage.stage plan against prior QB report imports.

    kind_names maps each supported synthetic kind to its exact QB report
    type. Unmapped kinds or lines are counted separately. Only whole,
    standing entries with equal line multisets count as potential matches.
    """
    if os.environ.get("SLOWBOOKS_QBW_PREVIEW") != "1":
        raise PermissionError("QBW preview disabled")
    if (
        plan["format"] != "qbw-ledger-stage-v1"
        or plan["postable"] is not False
        or plan["native_compatible"] is not False
    ):
        raise ValueError("requires a non-postable research plan")
    from app.schemas.journal import JournalLineCreate
    from app.services import qb_ledger_import as qb
    from app.services.closing_date import get_closing_date

    with db.no_autoflush:
        matched = _account_matches(db, plan["accounts"])
        closing = get_closing_date(db)
        closed = 0
        candidates = Counter()
        seen = set()
        for journal in plan["journals"]:
            ident = journal["source_transaction_id"]
            if type(ident) is not int or ident in seen:
                raise ValueError("invalid or duplicate transaction identity")
            seen.add(ident)
            day = date.fromisoformat(journal["date"])
            if closing and day <= closing:
                closed += 1
            kind = kind_names.get(journal["source_kind"])
            ref = journal["reference"]
            if (
                not kind
                or len(kind) > 50
                or (ref is not None and (not isinstance(ref, str) or len(ref) > 100))
            ):
                continue
            lines = []
            for line in journal["lines"]:
                src = line["source_account_id"]
                if type(src) is not int or src not in matched:
                    break
                try:
                    amounts = JournalLineCreate(
                        account_id=matched[src].id,
                        debit=line["debit"],
                        credit=line["credit"],
                    )
                except (ValueError, ArithmeticError):
                    raise ValueError("invalid journal amounts") from None
                if not (
                    (amounts.debit > 0 and amounts.credit == 0)
                    or (amounts.credit > 0 and amounts.debit == 0)
                ):
                    raise ValueError("invalid posting line")
                lines.append(dict(path=src, debit=amounts.debit, credit=amounts.credit))
            else:
                if not lines or sum(row["debit"] - row["credit"] for row in lines):
                    raise ValueError("empty or unbalanced journal")
                ttd = qb.type_num_date(kind, ref, day)
                amounts = qb.journal_amounts(lines, matched)
                candidates[ttd, frozenset(amounts.items())] += 1

        # Keep the same void and partial-entry exclusions as the report
        # importer. One standing entry can account for at most one candidate.
        present = qb._entries_here(db, set(), {ttd for ttd, _ in candidates})
        whole = Counter(
            (ttd, frozenset(entry["amounts"].items()))
            for ttd, entries in present["whole"].items()
            for entry in entries
        )
        return {
            "format": "slowbooks-qbw-destination-review-v1",
            "matched_accounts": len(matched),
            "unmapped_accounts": len(plan["accounts"]) - len(matched),
            "journals_compared": candidates.total(),
            "journals_not_compared": len(seen) - candidates.total(),
            "possible_duplicates": (candidates & whole).total(),
            "closed_period_journals": closed,
            "postable": False,
        }
