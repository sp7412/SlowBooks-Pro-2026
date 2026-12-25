"""Narrow single-currency projection from the public qbw Python API.

This is a ledger cross-check. All documents and applications still require
business-service mapping. No input is ever converted to a posting request.
"""

from collections import Counter, defaultdict

from migration_stage import _cents, _require

TYPES = {
    "Bank": ("asset", "bank"),
    "Accounts Receivable": ("asset", "accounts_receivable"),
    "Accounts Payable": ("liability", "accounts_payable"),
    "Equity": ("equity", "equity"),
    "Income": ("income", "income"),
    "Expense": ("expense", "expense"),
}
# Control account and sign of the posting in the source register.
KINDS = {
    "Invoice": ("Accounts Receivable", 1),
    "Payment": ("Accounts Receivable", -1),
    "Bill": ("Accounts Payable", -1),
    "Bill Pmt -Check": ("Accounts Payable", 1),
}
PAIRS = {"Invoice": "Payment", "Bill": "Bill Pmt -Check"}


def _money(value):
    _require(value.currency_id == 0)
    return _cents(value.amount)


def _decimal(cents):
    return f"{cents//100}.{cents%100:02d}"


def _complete(result):
    _require(
        result.left_out.rows
        == result.left_out.pages
        == result.left_out.unread_tables
        == 0
    )


def _pages(fetch):
    offset = 0
    total = None
    while True:
        page = fetch(offset=offset, limit=500)
        _complete(page)
        if total is None:
            total = page.total_count
        _require(page.total_count == total and offset + len(page.rows) <= total)
        yield from page.rows
        offset += len(page.rows)
        if offset == total:
            break
        _require(page.rows)


def _registers(company):
    accounts, balances = {}, {}
    lines = defaultdict(list)
    for account in company.accounts():
        k = account.id
        _require(
            k not in accounts
            and account.currency_id == 0
            and account.account_type in TYPES
        )
        kind, detail = TYPES[account.account_type]
        accounts[k] = dict(
            source_account_id=k,
            parent_source_id=account.parent_id,
            name=account.name,
            account_number=account.number,
            account_type=kind,
            detail_type=detail,
            inactive=not account.is_active,
            source_type=account.account_type,
        )
        expected = _money(account.stored.amount)
        _require(expected == _money(company.account_balance(k).home_amount))
        if account.stored.home_amount is not None:
            _require(expected == _money(account.stored.home_amount))
        balances[k] = -expected

        def fetch(account_id=k, amount=expected, **kw):
            reg = company.register(account_id, **kw)
            _require(
                reg.account_id == account_id
                and _money(reg.opening_balance) == 0
                and _money(reg.closing_balance) == amount
            )
            return reg

        running = 0
        for row in _pages(fetch):
            value = _money(row.amount)
            running += value
            _require(value and running == _money(row.balance))
            lines[row.transaction_id].append((k, row, value))
        _require(running == expected)
    return accounts, balances, lines


def _payments(company, docs, control):
    # open_verified already checks both directions, paid states, and open amounts.
    for k, tx in docs.items():
        if tx.kind not in PAIRS:
            continue
        links = company.links(k)
        _complete(links)
        _require(links.transaction_id == k and links.currency_id == 0)
        for link in links.links:
            value = _money(link.amount)
            peer = docs[link.transaction_id]
            _require(
                value > 0
                and link.relation == "paid by"
                and peer.kind == PAIRS[tx.kind]
                and peer.name_id == tx.name_id
                and peer.number == link.number
            )
            yield dict(
                transaction_id=k,
                payment_id=peer.id,
                target_1_id=control[k],
                target_2_id=control[peer.id],
                amount_amt=_decimal(value),
            )


def _check_registers(company, registers):
    # A balanced pair of omitted lines can preserve every account total.
    expected = Counter(
        (key, acct, row.line_id, value)
        for key, lines in registers.items()
        for acct, row, value in lines
    )
    with company.ledger_arrow() as batches:
        for batch in batches:
            for line in batch.to_pylist():
                key = (
                    line["transaction_id"],
                    line["account_id"],
                    line["line_id"],
                    _cents(format(line["home_amount"], "f")),
                )
                _require(expected[key] > 0)
                expected[key] -= 1
    _require(not any(expected.values()))


def project(company, report):
    _require(report["reconciled"] is True)
    accounts, balances, registers = _registers(company)
    _require(len(accounts) == report["accounts"])
    _check_registers(company, registers)
    docs, control, journals = {}, {}, []
    for item in _pages(company.transactions):
        tx = company.transaction(item.id)
        k = tx.id
        _require(
            k == item.id
            and k not in docs
            and k in registers
            and not tx.damage
            and tx.kind == item.kind
            and tx.date == item.date
            and tx.currency_id == 0
            and tx.posting.value == "posted"
            and not tx.is_voided
            and (tx.kind in KINDS or tx.kind == "General Journal")
        )
        docs[k] = tx
        parts = []
        detail = {line.id: line.account_id for line in tx.lines}
        _require(len(detail) == len(tx.lines))
        header = []
        for acct, row, value in registers[k]:
            _require(
                row.kind == tx.kind and row.date == tx.date and row.number == tx.number
            )
            if row.line_id in detail:
                _require(detail.pop(row.line_id) == acct)
            else:
                header.append(acct)
            if tx.kind in KINDS:
                side, sign = KINDS[tx.kind]
                if accounts[acct]["source_type"] == side:
                    _require(
                        k not in control
                        and tx.name_id is not None
                        and value * sign == _money(tx.total)
                    )
                    control[k] = row.line_id
            parts.append(
                dict(
                    source_target_id=row.line_id,
                    source_account_id=acct,
                    debit=_decimal(max(0, value)),
                    credit=_decimal(max(0, -value)),
                    description=row.memo,
                    source_name_id=row.name_id,
                )
            )
        _require(
            not detail
            and header == ([] if tx.kind == "General Journal" else [tx.account_id])
        )
        _require(tx.kind not in KINDS or k in control)
        journals.append(
            dict(
                source_transaction_id=k,
                source_kind=tx.kind,
                date=tx.date.isoformat(),
                reference=tx.number,
                lines=parts,
                source_name_id=tx.name_id,
                is_paid=tx.is_paid,
                open_cents=_money(tx.open) if tx.open else None,
            )
        )
    _require(len(docs) == report["transactions"] and docs.keys() == registers.keys())
    links = list(_payments(company, docs, control))
    from migration_documents import extract

    plan = dict(
        subledgers=extract(company, docs, control),
        format="qbw-ledger-stage-v1",
        postable=False,
        native_compatible=False,
        accounts=list(accounts.values()),
        journals=journals,
        posting_lines=sum(len(j["lines"]) for j in journals),
        application_links_requiring_mapping=len(links),
        unmapped_tables={"abmc_transaction_link": len(links)},
    )
    _require(
        len(links) == report["applications"]
        and plan["posting_lines"] == report["posting_lines"]
    )
    return plan, balances, links
