"""Shared discovery of a fill-decoded SA11-style research dataset.

This helper intentionally gives the audit and unchanged source-layout replay
the same catalog and allocation evidence as the normal decoder export. It
does not use a previous company's page addresses or calibration to classify
its pages, and it never claims that a structurally valid file opens in the
licensed database engine.
"""
from dataclasses import dataclass


@dataclass
class Dataset:
    table_owner: int
    column_owner: int
    names: dict
    schemas: dict
    pages: dict
    allocation: object
    evidence: object


def resolve_dataset(data, pages, *, require_allocation=True):
    from dbspace11 import superblock, discover_allocation, MapError
    from discovery11 import catalog_evidence
    from schema11 import discover_catalogs, load_names, load_schema

    try:
        n = superblock(data)
    except MapError:
        # A native-looking malformed header is not a legacy synthetic file.
        if require_allocation or data[0x14:0x18] == bytes.fromhex("5eba7ada"):
            raise
        return Dataset(1, 2, load_names(data, pages=pages.values()),
                       load_schema(data, pages=pages.values()), pages, None, None)
    t, c, names, schemas = discover_catalogs(pages)
    evidence = catalog_evidence(pages, t, names, schemas, n)
    allocation = discover_allocation(data, pages, claims=evidence.claims,
                                     expected_free=evidence.expected_free)
    live = {pn:p for pn,p in pages.items() if pn not in allocation.free_pages}
    t, c, names, schemas = discover_catalogs(live)
    evidence = catalog_evidence(live, t, names, schemas, n)
    if evidence.claims & allocation.free_pages or evidence.expected_free - allocation.free_pages:
        raise MapError("discovered allocation contradicts live catalog ownership")
    return Dataset(t, c, names, schemas, live, allocation, evidence)
