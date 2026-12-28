"""Exercise the fresh writer's logical plan with deterministic synthetic books.

This workload has its own explicit schema. No production company or external
generator is required. --public-reader uses qbw2012-re/scripts on PYTHONPATH
for a second implementation of logical row decoding only.
"""

import argparse
from contextlib import closing
from datetime import date, datetime, timedelta
from decimal import Decimal
import json
import random
import sqlite3
import sys
from time import perf_counter

import native_company_writer as writer
import logical_verify


def field(name, domain=2, width=4, *, nullable=False, scale=0):
    return dict(name=name, domain=domain, width=width, nullable=nullable, scale=scale)


SCHEMA = {
    "accounts": [field("account_id"), field("name", 7, 120)],
    "customers": [field("customer_id"), field("name", 7, 120)],
    "entries": [
        field("entry_id"),
        field("customer_id"),
        field("applies_to", nullable=True),
        field("kind", 7, 20),
        field("posted", 13, 8),
        field("memo", 7, 32767, nullable=True),
        field("payload", 12, 32767, nullable=True),
        field("rate", 3, 27, scale=10),
    ],
    "lines": [field("entry_id"), field("account_id"), field("amount", 3, 18, scale=2)],
    "empty_items": [field("item_id"), field("description", 7, 255)],
}


def generate(db, transactions, parties, seed, start, profile):
    if not 1 <= transactions <= 1_000_000 or not 2 <= parties <= 100_000:
        raise ValueError("unsupported workload size")
    rng = random.Random(seed)
    db.executescript("""
        CREATE TABLE accounts(account_id INTEGER PRIMARY KEY,name TEXT);
        CREATE TABLE customers(customer_id INTEGER PRIMARY KEY,name TEXT);
        CREATE TABLE entries(entry_id INTEGER PRIMARY KEY,customer_id INTEGER REFERENCES customers,applies_to INTEGER REFERENCES entries,
                             kind TEXT,posted TEXT,memo TEXT,payload BLOB,rate TEXT);
        CREATE INDEX by_customer ON entries(customer_id, entry_id DESC);
        CREATE INDEX application ON entries(applies_to);
        CREATE TABLE lines(entry_id INTEGER REFERENCES entries,account_id INTEGER REFERENCES accounts,amount TEXT,
                           PRIMARY KEY(entry_id,account_id));
        CREATE INDEX by_account ON lines(account_id);
        CREATE TABLE empty_items(item_id INTEGER PRIMARY KEY,description TEXT);
    """)
    for table in ("accounts", "customers"):
        db.executemany(
            f"INSERT INTO {table} VALUES(?,?)",
            ((i, f"{profile} {table} {i}") for i in range(1, parties + 1)),
        )
    for i in range(1, transactions + 1):
        phase = (i - 1) % 4
        if phase == 0:
            customer = rng.randint(1, parties)
            if profile == "services":
                customer = 1 if rng.randrange(4) else customer
                amount = rng.randint(10000, 10**9)
                paid = amount * 9 // 10
            else:
                amount = rng.randint(10, 100000)
                paid = amount // 2
            account = rng.randint(2, parties)
        # Each complete quartet settles exactly, including the adjustment.
        cents = (amount, -paid, -1, 1 + paid - amount)[phase]
        kind = ("invoice", "payment", "credit", "adjustment")[phase]
        stamp = datetime.combine(start, datetime.min.time()) + timedelta(
            days=(i - 1) // 100, microseconds=i
        )
        memo = "€ – é" * 1800 if i % 5000 == 1 else None if phase else ""
        payload = rng.randbytes(9100) if i % 7000 == 1 else None
        db.execute(
            "INSERT INTO entries VALUES(?,?,?,?,?,?,?,?)",
            (
                i,
                customer,
                i - phase if phase else None,
                kind,
                stamp.isoformat(),
                memo,
                payload,
                "-1234567890123456.1234567891",
            ),
        )
        offset = 2 if phase == 1 else account
        for ident, value in ((1, cents), (offset, -cents)):
            db.execute(
                "INSERT INTO lines VALUES(?,?,?)",
                (i, ident, format(Decimal(value).scaleb(-2), "f")),
            )
    db.commit()


def check_ledger(db):
    bad = db.execute("""
        SELECT 1 FROM entries e LEFT JOIN customers c USING(customer_id)
        LEFT JOIN entries p ON e.applies_to=p.entry_id
        WHERE c.customer_id IS NULL OR (e.kind='invoice') != (e.applies_to IS NULL)
           OR (e.applies_to IS NOT NULL AND
             (p.entry_id IS NULL OR p.kind!='invoice' OR p.customer_id!=e.customer_id))
        LIMIT 1""").fetchone()
    if bad or db.execute("""
        SELECT 1 FROM lines l LEFT JOIN accounts a USING(account_id)
        LEFT JOIN entries e USING(entry_id)
        WHERE e.entry_id IS NULL OR a.account_id IS NULL LIMIT 1""").fetchone():
        raise ValueError("broken application or posting reference")
    count = 0
    balances = {}
    for ident, kind, parent, a, b in db.execute(
        """
        SELECT e.entry_id,e.kind,e.applies_to,d.amount,c.amount FROM entries e
        LEFT JOIN lines d ON d.entry_id=e.entry_id AND d.account_id=1
        LEFT JOIN lines c ON c.entry_id=e.entry_id AND c.account_id!=1 ORDER BY e.entry_id"""
    ):
        if a is None or b is None or Decimal(a) != -Decimal(b):
            raise ValueError("unbalanced journal")
        if kind == "invoice":
            if Decimal(a) <= 0 or ident in balances:
                raise ValueError("invalid invoice")
            balances[ident] = Decimal(a)
        elif (
            kind in ("payment", "credit", "adjustment")
            and parent in balances
            and Decimal(a) < 0
        ):
            balances[parent] += Decimal(a)
            if balances[parent] < 0 or (kind == "adjustment" and balances[parent]):
                raise ValueError("application amount mismatch")
            if not balances[parent]:
                del balances[parent]
        else:
            raise ValueError("invalid or duplicate application")
        count += 1
    if count != db.execute("SELECT count(*) FROM entries").fetchone()[0]:
        raise ValueError("incorrect posting multiplicity")
    return count


def verify_rows(db, pages, ordinary, extension):
    import page11
    import schema11

    for name, fields in SCHEMA.items():
        chunks = {n: page11.Page(n, pages[n], True) for n in extension[name]}
        expected = writer._rows(db, name, fields)
        for pn in sorted(ordinary[name]):
            for _, raw, trusted in page11.Page(pn, pages[pn], True).rows():
                values = schema11.walk(raw, fields) if trusted else None
                if values is None:
                    raise ValueError("public row walk failed")
                for col in fields:
                    key = col["name"]
                    if isinstance(values[key], schema11.LongRef):
                        values[key], complete = schema11.resolve_long(
                            chunks, values[key], col["domain"]
                        )
                        if not complete:
                            raise ValueError("public long-value resolution failed")
                if tuple(values[c["name"]] for c in fields) != next(expected, None):
                    raise ValueError("public readback mismatch")
        if next(expected, None) is not None:
            raise ValueError("missing logical rows")


def exercise(db, *, public_reader=False, free_pages=12, chunk_size=380):
    start = perf_counter()
    count = check_ledger(db)
    schemas, specs = writer._definitions(db, SCHEMA, (), False)
    times = {}
    plan = writer._plan(
        db,
        schemas,
        specs,
        datetime(2026, 1, 1),
        free_pages=free_pages,
        chunk_size=chunk_size,
        timings=times,
    )
    _, pages, trees, main, extra, counts, free, passes = plan
    planned = perf_counter()
    stats = logical_verify.verify(db, schemas, specs, datetime(2026, 1, 1), plan)
    checked = perf_counter()
    if public_reader:
        verify_rows(db, pages, main, extra)
    elapsed = perf_counter() - start
    return dict(
        logical_only=True,
        engine_verified=False,
        public_row_comparison=public_reader,
        transactions=count,
        records=sum(counts.values()),
        pages=len(pages) + 1,
        cells=sum(n * len(SCHEMA[t]) for t, n in counts.items()),
        indexes=len(trees),
        foreign_keys=sum(s.foreign is not None for s in specs),
        descending_indexes=sum(any(s.descending) for s in specs),
        max_depth=max(t.depth for t in trees.values()),
        index_pages=sum(len(t.pages) for t in trees.values()),
        free_pages=len(free),
        long_pages=sum(map(len, extra.values())),
        catalog_passes=passes,
        regional_maps=sum(page[16] == 2 for page in pages.values()),
        verification_seconds=checked - planned,
        public_seconds=perf_counter() - checked if public_reader else None,
        **stats,
        planning_and_checks_seconds=elapsed,
        pages_per_second=(1 + len(pages)) / elapsed,
        records_per_second=sum(counts.values()) / elapsed,
        **times,
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--transactions", type=int, default=1000)
    parser.add_argument("--parties", type=int, default=100)
    parser.add_argument("--seed", type=int, default=1)
    parser.add_argument("--start", type=date.fromisoformat, default=date(2022, 12, 30))
    parser.add_argument("--profile", choices=("retail", "services"), default="retail")
    parser.add_argument("--free-pages", type=int, default=12)
    parser.add_argument("--chunk-size", type=int, default=380)
    parser.add_argument("--public-reader", action="store_true")
    args = parser.parse_args()
    with closing(sqlite3.connect(":memory:")) as db:
        began = perf_counter()
        generate(
            db, args.transactions, args.parties, args.seed, args.start, args.profile
        )
        result = exercise(
            db,
            public_reader=args.public_reader,
            free_pages=args.free_pages,
            chunk_size=args.chunk_size,
        )
        if sys.platform.startswith("linux"):
            import resource

            result["peak_rss_kib"] = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
        print(json.dumps(dict(result, total_seconds=perf_counter() - began)))
