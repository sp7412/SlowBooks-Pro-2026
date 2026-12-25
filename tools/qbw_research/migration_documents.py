"""Private, non-postable single-currency document and aging projection."""

from collections import Counter, defaultdict
from datetime import date
from decimal import Decimal, localcontext
import re

from migration_stage import _cents, _require

# Document role, control type and debit-positive control sign.
ROLE = {
    "Invoice": ("customer", "Accounts Receivable", 1),
    "Payment": ("customer", "Accounts Receivable", -1),
    "Bill": ("vendor", "Accounts Payable", -1),
    "Bill Pmt -Check": ("vendor", "Accounts Payable", 1),
}
PAIR = {"Invoice": "Payment", "Bill": "Bill Pmt -Check"}
COUNTS = {
    "customers",
    "vendors",
    "service_items",
    "documents",
    "document_lines",
    "open_invoices",
    "open_bills",
    "overdue_documents",
    "payments",
    "aging_rows",
}
OMISSIONS = [
    "contact_details",
    "inventory",
    "payroll",
    "tax_details",
    "bank_reconciliation",
    "class_and_job_mapping",
    "unrepresented_source_tables",
]


def _money(value):
    _require(value.currency_id == 0)
    return _cents(value.amount)


def _detail(line):
    _require(line.class_id is None and line.role in ("Account", "Item"))
    _require(_money(line.amount) == _money(line.home_amount))
    if line.rate is not None:
        _require(line.rate.currency_id == 0 and line.rate.kind.value == "each")
    return dict(
        target=line.id,
        account=line.account_id,
        role=line.role,
        description=line.description,
        item=line.item_id,
        service_date=line.service_date.isoformat() if line.service_date else None,
        quantity=line.quantity,
        rate=line.rate.amount if line.rate else None,
        cents=_money(line.amount),
    )


def extract(company, docs, control):
    """Only API fields needed for the review. No SDK objects are serialized."""
    import qbw

    day = company.transaction_days().end
    parties = []
    for side, kind, fetch in (
        (qbw.Side.Receivable, "customer", company.customers),
        (qbw.Side.Payable, "vendor", company.vendors),
    ):
        aging = company.aging(side, day, basis=qbw.AgingBasis.DueDate)
        _require(
            aging.side == side
            and aging.day == day
            and aging.basis.value == "due_date"
            and aging.left_out.rows
            == aging.left_out.pages
            == aging.left_out.unread_tables
            == 0
            and not _money(aging.adjustments)
        )
        _require(
            [(b.first_day, b.last_day) for b in aging.buckets]
            == [(None, 0), (1, 30), (31, 60), (61, 90), (91, None)]
        )
        rows = {}
        totals = [0] * 5
        for row in aging.rows:
            values = list(map(_money, row.home_amounts))
            _require(
                type(row.name_id) is int
                and row.name_id not in rows
                and len(values) == 5
                and values == list(map(_money, row.amounts))
                and sum(values) == _money(row.home_total) == _money(row.total)
            )
            rows[row.name_id] = values
            totals = [a + b for a, b in zip(totals, values, strict=True)]
        _require(
            totals == list(map(_money, aging.totals))
            and sum(totals) == _money(aging.total)
        )
        for party in fetch():
            _require(
                party.kind.value == kind
                and party.currency_id == 0
                and party.stored is not None
            )
            balance = _money(party.stored.amount)
            if party.stored.home_amount is not None:
                _require(balance == _money(party.stored.home_amount))
            parties.append(
                dict(
                    id=party.id,
                    role=kind,
                    name=party.name,
                    parent=party.parent_id,
                    active=party.is_active,
                    list_id=party.list_id,
                    balance=balance,
                    aging=rows.pop(party.id, None),
                )
            )
        _require(not rows)

    items = []
    for item in company.items():
        _require(item.kind == "Service" and not item.is_stocked)
        items.append(
            dict(
                id=item.id,
                name=item.name,
                list_id=item.list_id,
                active=item.is_active,
                income_account=item.income_account_id,
            )
        )
    documents = []
    for tx in docs.values():
        if tx.kind not in ROLE:
            continue
        total = _money(tx.total)
        _require(
            total == _money(tx.home_total)
            and (tx.tax_total is None or not _money(tx.tax_total))
            and (tx.subtotal is None or _money(tx.subtotal) == total)
        )
        documents.append(
            dict(
                id=tx.id,
                kind=tx.kind,
                party=tx.name_id,
                number=tx.number,
                date=tx.date.isoformat(),
                memo=tx.memo,
                terms=tx.terms_name,
                due=tx.due_date.isoformat() if tx.due_date else None,
                total=total,
                open=_money(tx.open),
                paid=tx.is_paid,
                control=control[tx.id],
                details=[_detail(line) for line in tx.lines],
            )
        )
    return dict(party=parties, item=items, document=documents)


def _unique(entries):
    result = {}
    for row in entries:
        key = row["id"]
        _require(type(key) is int and key not in result)
        result[key] = row
    return result


def _check_line(line, items):
    _require(type(line["cents"]) is int and line["cents"] > 0)
    if line["role"] == "Account":
        _require(line["item"] is line["quantity"] is line["rate"] is None)
        return
    _require(
        line["role"] == "Item"
        and type(line["item"]) is int
        and line["item"] in items
        and items[line["item"]]["income_account"] == line["account"]
    )
    for value in (line["quantity"], line["rate"]):
        _require(
            isinstance(value, str)
            and re.fullmatch(r"[0-9]{1,19}(?:\.[0-9]{1,18})?", value)
        )
    with localcontext() as ctx:
        ctx.prec = 80
        _require(
            Decimal(line["quantity"]) * Decimal(line["rate"]) * 100 == line["cents"]
        )


def check(records, accounts, journals, links):
    """Reconstruct controls, open balances and due buckets from saved rows."""
    from migration_catalog import check_links

    check_links(journals, links)
    parties = _unique(records["party"])
    items = _unique(records["item"])
    docs = _unique(records["document"])
    chart = {a["source_account_id"]: a["source_type"] for a in accounts}
    expected = {
        j["source_transaction_id"]: j
        for j in journals
        if j["source_kind"] != "General Journal"
    }
    _require(docs.keys() == expected.keys())
    as_of = max(date.fromisoformat(j["date"]) for j in journals)
    settled = Counter()
    for link in links:
        a, b = link["transaction_id"], link["payment_id"]
        cents = _cents(link["amount_amt"])
        _require(a in docs and b in docs and cents > 0)
        x, y = docs[a], docs[b]
        _require(
            PAIR.get(x["kind"]) == y["kind"]
            and x["party"] == y["party"]
            and x["control"] == link["target_1_id"]
            and y["control"] == link["target_2_id"]
        )
        settled[a] += cents
        settled[b] += cents

    controls = {}
    open_by_account = Counter()
    counts = dict.fromkeys(COUNTS, 0)
    buckets = defaultdict(lambda: [0] * 5)
    counts["service_items"] = len(items)
    counts["documents"] = len(docs)
    for key, d in docs.items():
        j = expected[key]
        party = d["party"]
        kind = d["kind"]
        _require(kind in ROLE and type(party) is int and party in parties)
        role, account_type, sign = ROLE[kind]
        _require(
            role == parties[party]["role"]
            and party == j["source_name_id"]
            and kind == j["source_kind"]
            and d["number"] == j["reference"]
            and d["date"] == j["date"]
        )
        total = d["total"]
        _require(
            type(total) is int
            and total > 0
            and type(d["open"]) is int
            and 0 <= d["open"] == total - settled[key] == j["open_cents"]
            and d["paid"] is j["is_paid"] is (d["open"] == 0)
        )
        lines = {line["source_target_id"]: line for line in j["lines"]}
        _require(type(d["control"]) is int and d["control"] in lines)
        control = lines[d["control"]]
        _require(
            chart[control["source_account_id"]] == account_type
            and (_cents(control["debit"]) - _cents(control["credit"])) == sign * total
        )
        controls[key] = control["source_account_id"]
        open_by_account[controls[key]] += sign * d["open"]
        seen = set()
        for line in d["details"]:
            target = line["target"]
            _require(type(target) is int and target in lines and target not in seen)
            seen.add(target)
            part = lines[target]
            _check_line(line, items)
            _require(
                line["account"] == part["source_account_id"]
                and _cents(part["debit"]) - _cents(part["credit"])
                == line["cents"] * (sign if target == d["control"] else -sign)
            )
        _require(sum(line["cents"] for line in d["details"]) == total)
        counts["document_lines"] += len(seen)
        if kind in PAIR:
            _require(seen == lines.keys() - {d["control"]})
            if d["open"]:
                _require(d["due"] is not None)
                late = (as_of - date.fromisoformat(d["due"])).days
                index = sum(late > limit for limit in (0, 30, 60, 90))
                buckets[party][index] += d["open"]
                counts["open_invoices" if kind == "Invoice" else "open_bills"] += 1
                counts["overdue_documents"] += int(late > 0)
        else:
            _require(d["open"] == 0 and seen == {d["control"]} and len(lines) == 2)
            counts["payments"] += 1

    # Receivables and payables can each span several accounts. Netting them
    # together can conceal a payment applied against the wrong control.
    for link in links:
        _require(controls[link["transaction_id"]] == controls[link["payment_id"]])
    ledger = Counter()
    for journal in journals:
        for line in journal["lines"]:
            account = line["source_account_id"]
            if chart[account] in ("Accounts Receivable", "Accounts Payable"):
                ledger[account] += _cents(line["debit"]) - _cents(line["credit"])
    for account in ledger.keys() | open_by_account.keys():
        _require(ledger[account] == open_by_account[account])

    for key, p in parties.items():
        _require(p["role"] in ("customer", "vendor") and type(p["balance"]) is int)
        counts[p["role"] + "s"] += 1
        _require(
            sum(buckets[key]) == p["balance"] * (1 if p["role"] == "customer" else -1)
        )
        if p["aging"] is not None:
            counts["aging_rows"] += 1
            _require(
                all(type(amount) is int for amount in p["aging"])
                and p["aging"] == buckets[key]
            )
        else:
            _require(not any(buckets[key]))
    return counts
