"""Tie a staged SA17 register projection to raw catalog rows on the same snapshot."""

from collections import defaultdict
from importlib.metadata import version
from pathlib import Path
import tempfile

from migration_stage import _cents, _require
from qbw_research import snapshot

# Document kinds covered by the single-currency research profile.
SOURCES = {
    "general_journal": ("General Journal", None),
    "invoice": ("Invoice", "customer_id"),
    "received_payment": ("Payment", "customer_id"),
    "bill": ("Bill", "vendor_id"),
    "bill_check": ("Bill Pmt -Check", "vendor_id"),
}


def _compare(rows, plan, applications):
    expected = {}
    lines = {}
    for journal in plan["journals"]:
        key = journal["source_transaction_id"]
        _require(key not in expected)
        expected[key] = journal
        for line in journal["lines"]:
            target = line["source_target_id"]
            _require(target not in lines)
            lines[target] = (
                key,
                line["source_account_id"],
                _cents(line["debit"]) - _cents(line["credit"]),
            )

    for stem, (kind, party) in SOURCES.items():
        headers = {}
        for raw in rows("abmc_" + stem + "_header"):
            key = raw["transaction_id"]
            _require(key in expected)
            journal = expected.pop(key)
            _require(
                journal["source_kind"] == kind
                and journal["date"] == raw["transaction_date"]
                and raw["is_no_post_bool"] is False
                and raw["is_memorized_transaction_bool"] is False
            )
            if party:
                _require(raw[party] == journal["source_name_id"])
            if kind in ("Bill", "Invoice"):
                _require(raw["is_paid_bool"] is journal["is_paid"])
            headers[key] = journal["date"]
        for raw in rows("abmc_" + stem + "_lineitem"):
            key = raw["transaction_id"]
            target = raw["target_id"]
            _require(
                key in headers
                and raw["transaction_date"] == headers[key]
                and raw["is_no_post_bool"] is False
                and raw["is_memorized_transaction_bool"] is False
            )
            _require(
                lines.pop(target, None)
                == (key, raw["account_id"], _cents(raw["amount_amt"]))
            )
    _require(not expected and not lines)

    attach_links(rows("abmc_transaction_link"), plan["journals"], applications)
    for kind in ("customer", "vendor"):
        parties = {
            (p["id"], p["name"])
            for p in plan["subledgers"]["party"]
            if p["role"] == kind
        }
        for raw in rows("abmc_" + kind + "_user"):
            pair = (raw[kind + "_id"], raw["name"])
            _require(pair in parties and raw.get("is_deleted_bool") in (None, False))
            parties.remove(pair)
        _require(not parties)


EDGE_FIELDS = (
    "link_id",
    "transaction_id",
    "transaction_2_id",
    "target_1_id",
    "target_2_id",
    "amount_amt",
    "link_type",
    "is_t1_source_bool",
)


def attach_links(rows, journals, applications):
    """Keep reciprocal source targets distinct from normalized control postings."""
    grouped = defaultdict(list)
    for row in rows:
        edge = {key: row[key] for key in EDGE_FIELDS}
        a, b = edge["transaction_id"], edge["transaction_2_id"]
        if edge["is_t1_source_bool"]:
            a, b = b, a
        grouped[a, b, -_cents(edge["amount_amt"])].append(edge)
    for link in applications:
        key = link["transaction_id"], link["payment_id"], _cents(link["amount_amt"])
        # No invented pairing of equal-valued repeated applications.
        edges = grouped.pop(key, [])
        _require(len(edges) == 2)
        link["source_edges"] = sorted(edges, key=lambda e: e["is_t1_source_bool"])
    _require(not grouped)
    check_links(journals, applications)


def check_links(journals, applications):
    owners = {}
    types = {}
    for j in journals:
        txn = j["source_transaction_id"]
        types[txn] = j["source_kind"]
        for line in j["lines"]:
            ident = line["source_target_id"]
            _require(ident not in owners)
            owners[ident] = txn
    seen = set()
    for link in applications:
        doc, payment = link["transaction_id"], link["payment_id"]
        kind = {"Invoice": 4, "Bill": 6}.get(types.get(doc))
        edges = link.get("source_edges", [])
        _require(kind and len(edges) == 2)
        first, second = edges
        a, b = first["target_1_id"], first["target_2_id"]
        _require(owners.get(a) == doc and owners.get(b) == payment)
        for edge, src, dst, i, j, forward in (
            (first, doc, payment, a, b, False),
            (second, payment, doc, b, a, True),
        ):
            ident = edge["link_id"]
            _require(
                set(edge) == set(EDGE_FIELDS)
                and type(ident) is int
                and ident not in seen
                and edge["transaction_id"] == src
                and edge["transaction_2_id"] == dst
                and edge["target_1_id"] == i
                and edge["target_2_id"] == j
                and edge["link_type"] == kind
                and edge["is_t1_source_bool"] is forward
                and _cents(edge["amount_amt"]) == -_cents(link["amount_amt"])
            )
            seen.add(ident)


def check(source, digest, names, plan, applications):
    from sa17_catalog import physical

    _require(version("sa17") == "202611.24.0")
    import sa17

    with tempfile.TemporaryDirectory(prefix="catalog-stage-") as tmp:
        path = Path(tmp) / "snapshot.qbw"
        _require(snapshot(source, path)[0] == digest)
        with sa17.Database.open(str(path)) as db:
            tables = physical(db)
            _require(
                len(tables) == len(names)
                and {t[0] for t in tables.values()} == set(names)
            )

            def rows(name):
                return (r.to_dict() for r in db.table(name).rows())

            _compare(rows, plan, applications)
