"""Generated physical index tests. Require no company data or source layout."""
import datetime
import sqlite3
import struct
import unittest
from contextlib import closing
from unittest.mock import patch

import index_research as codec
import native_index_writer as ix


def free_pages(count):
    # Sparse reverse allocation exercises internal page links across gaps.
    return reversed(range(4001, 4001 + count*3, 3))


def construct(rows, domains=(2,), **kwargs):
    return ix.build_index(937, 71, domains, rows, free_pages, **kwargs)


def audit(tree, rows, domains=(2,), **kwargs):
    return ix.validate_index(tree.pages, tree.owner, tree.index, tree.root,
                             tree.depth, domains, rows, **kwargs)


def group(n):
    return [(p//80+20, p%80, [p%17]) for p in range(n)]


def explicit_order(tree):
    """Read each full row ID directly in tree order without sorting any keys."""
    def walk(pn, depth):
        for entry in ix.parse_page(tree.pages[pn], pn, internal=depth > 1):
            if depth > 1:
                yield from walk(entry.child, depth-1)
            elif entry.flag != ix.FENCE:
                if entry.flag != ix.EXPLICIT:
                    raise AssertionError("expected uncompressed test entries")
                yield codec.key_ref(entry.key)
    return list(walk(tree.root, tree.depth))


class IndexTests(unittest.TestCase):
    def test_empty_index(self):
        tree = construct([])
        self.assertEqual(audit(tree, []), {
            "index_pages":1, "leaf_page_count":1, "depth":1, "key_value_count":0, "row_count":0})
        self.assertEqual((tree.depth, tree.row_count, tree.key_value_count), (1, 0, 0))

    def test_single_key_bytes(self):
        tree = construct([(49, 13, [-7])])
        buf = tree.pages[tree.root]
        self.assertEqual(struct.unpack_from("<I", buf)[0], tree.root)
        self.assertEqual(struct.unpack_from("<HHII", buf, 20), (19,1,937,71))
        self.assertEqual(buf[16], 5)
        self.assertEqual(buf[36:40], bytes.fromhex("cc 0e cc 0f"))
        self.assertEqual(buf[48:67], bytes.fromhex(
            "08 00 0c 60 7f ff ff f9 60 00 00 00 31 00 1a 80 00 01 e0"))
        self.assertEqual(buf[0xff2], 1)

    def test_repeated_same_value_runs(self):
        rows = [(10, i, [1]) for i in range(100)]
        tree = construct(rows)
        self.assertEqual(audit(tree, rows)["key_value_count"], 1)
        self.assertEqual(tree.row_count, 100)
        es = ix.parse_page(tree.pages[tree.root], tree.root, internal=False)
        self.assertEqual([e.flag for e in es], [ix.OPEN, ix.CLOSE, ix.FENCE])
        self.assertEqual([codec.key_ref(e.key) for e in es[:2]], [(10, 0), (10, 99)])
        self.assertEqual(audit(construct(rows, compress_duplicates=False),rows)["row_count"],100)

    def test_split_runs_at_gaps_and_changes(self):
        rows = [(p, s, [p//2]) for p in (8, 9, 10) for s in (0, 1, 2, 4, 5, 6)]
        tree = construct(rows, capacity=64)
        self.assertEqual(audit(tree, rows)["key_value_count"], 2)
        self.assertEqual(tree.row_count, len(rows))
        self.assertGreater(tree.depth,1)

    def test_compressed_runs_split_before_extended_count_overflow(self):
        rows = [(p, slot, [4]) for p in range(20, 152) for slot in range(500)]
        tree = construct(rows)
        self.assertEqual((tree.depth, tree.leaf_page_count), (2, 2))
        self.assertEqual(audit(tree, rows)["row_count"], 66000)
        counts = [struct.unpack_from("<H", page, 22)[0]
                  for pn, page in tree.pages.items() if pn not in tree.internal]
        self.assertEqual(sorted(counts), [500, 65500])

    def test_standalone_parser_rejects_bad_row_ids_and_flags(self):
        tree = construct([(49, 13, [-7])])
        raw = tree.pages[tree.root]
        for rowid in (b"\x60" + b"\0"*6, b"\x60\0\0\0\x31\0\x01",
                      b"\x60\0\0\0\x31\xff\xfe", b"\x00\0\0\0\x31\0\x1a"):
            page = raw[:56] + rowid + raw[63:]
            with self.assertRaises(ValueError):
                ix.parse_page(page, tree.root, internal=False)
        with self.assertRaises(ValueError):
            construct([], compress_duplicates=2)
        with self.assertRaises(ValueError):
            ix.parse_page(raw, tree.root, internal=1)

    def test_multilevel_sparse_ownership(self):
        rows = group(1300)
        t = construct(reversed(rows), capacity=96)
        self.assertEqual(construct(rows, capacity=96),t)
        result = audit(t,rows)
        self.assertEqual(result["row_count"], 1300)
        self.assertEqual(result["key_value_count"],17)
        self.assertGreater(t.depth,2)
        self.assertEqual(result["leaf_page_count"],len(t.pages)-len(t.internal))
        self.assertIn(t.root,t.internal)
        self.assertTrue(all((p-4001)%3==0 for p in t.pages))
        self.assertEqual(set(t.pages), set(free_pages(len(t.pages))))

    def test_separators_and_fences(self):
        self.assertEqual(ix.separator(b"\x60\x03\x00",b"\x60\x09\x08"),b"\x60\x04")
        self.assertEqual(ix.separator(b"\x60\x03\x00",b"\x60\x04\x08"),b"\x60\x03\x01")
        with self.assertRaises(ValueError):ix.separator(b"A",b"A")
        rows = group(25)
        t = construct(rows,capacity=96)
        self.assertEqual(t.depth,2)
        route = ix.parse_page(t.pages[t.root],t.root,internal=True)
        self.assertEqual(route[-1].key,ix.SENTINEL)
        for a,b in zip(route,route[1:]):
            left = ix.parse_page(t.pages[a.child],a.child,internal=False)
            right = ix.parse_page(t.pages[b.child],b.child,internal=False)
            self.assertEqual(left[-1].key,a.key)
            self.assertEqual(left[-1],right[0])
            self.assertLess(left[-2].key,a.key)
            self.assertLess(a.key,right[1].key)

    def test_temporals_and_nullable_signed_composites(self):
        rows = [(7,0,[None,"2021-03-04",datetime.datetime(2020,4,5)]),
                (8,0,[-32768,datetime.date(2021,3,4),"2020-04-05T00:00:00.000001"]),
                (8,1,[32767,None,None])]
        domains=[1,6,13]
        self.assertEqual(audit(construct(rows,domains),rows,domains)["row_count"],3)
        with self.assertRaises(ValueError):
            construct([(9,1,["2020-01-01 00:00:30"])],[6])

    def test_explicit_text_weights(self):
        rows=[(20,i,[s]) for i,s in enumerate(("a","Z",None,"A",""))]
        maps={0:{"a":17,"A":17,"Z":23}}
        t=construct(rows, [7], collations=maps)
        self.assertEqual(audit(t,rows,[7],collations=maps)["key_value_count"],4)
        for c in ({}, {0:{"A":0}}, {0:{"A":1}}, {1:{"A":1}}):
            with self.assertRaises(ValueError):construct(rows,[7],collations=c)
        with self.assertRaises(ValueError):construct(rows,[7],collations=maps,unique=True)

    def test_mixed_directions_follow_independent_sql_sort(self):
        words = (None, "", "a", "A", "aa", "aC", "C", "CC")
        stamps = (None, "2022-04-12T11:04:02.000001", "2022-04-12T11:04:02.000002")
        rows = [(20+i//60, i%60, [None if i%5 == 0 else i%7-3, words[i%8],
                                  stamps[(i//3)%3]]) for i in range(500)]
        domains = (2, 7, 13)
        maps = {1: {"a": 1, "A": 1, "C": 255}}
        with closing(sqlite3.connect(":memory:")) as db:
            db.execute("CREATE TABLE sample(pn,slot,n,word,stamp)")
            db.executemany("INSERT INTO sample VALUES (?,?,?,?,?)",
                           ((pn, slot, *values) for pn, slot, values in rows))
            for mask in range(8):
                desc = tuple(bool(mask & (1<<j)) for j in range(3))
                with self.subTest(desc=desc):
                    tree = construct(reversed(rows), domains, collations=maps, descending=desc,
                                     capacity=150, compress_duplicates=False)
                    self.assertGreater(tree.depth, 2)
                    self.assertEqual(audit(tree, rows, domains, collations=maps,
                                           descending=desc)["row_count"], len(rows))
                    order = ", ".join(field + (" DESC" if d else " ASC")
                                      for field, d in zip(("n", "word COLLATE NOCASE", "stamp"), desc))
                    expected = db.execute(f"SELECT pn,slot FROM sample ORDER BY {order},pn,slot")
                    self.assertEqual(explicit_order(tree), expected.fetchall())
                    with self.assertRaises(ValueError):
                        audit(tree, rows, domains, collations=maps,
                              descending=(not desc[0], *desc[1:]))

    def test_descending_null_and_limits_by_domain(self):
        for dom, low, high in ((1, -32768, 32767), (2, -(2**31), 2**31-1),
                               (19, 0, 255), (20, -(2**63), 2**63-1),
                               (21, 0, 2**32-1), (22, 0, 65535), (23, 0, 2**64-1),
                               (24, 0, 1), (6, "1600-02-29", "2024-02-29"),
                               (13, "2024-02-29", "2024-02-29T00:00:00.000001"),
                               (14, "2024-02-29", "2024-02-29T00:00:00.000001")):
            rows = [(7, i, [v]) for i, v in enumerate((low, None, high))]
            with self.subTest(dom=dom):
                t = construct(rows, (dom,), descending=(True,))
                self.assertEqual(explicit_order(t), [(7, 2), (7, 0), (7, 1)])
                self.assertEqual(audit(t, rows, (dom,), descending=(True,))["key_value_count"], 3)
                self.assertEqual(construct(rows, (dom,)), construct(rows, (dom,), descending=(False,)))

    def test_descending_runs_use_ascending_row_ids(self):
        rows = [(7, i, [2, -7]) for i in range(100)]
        opts = dict(descending=(False, True))
        tree = construct(rows, (2, 2), **opts)
        self.assertEqual(audit(tree, rows, (2, 2), **opts)["key_value_count"], 1)
        es = ix.parse_page(tree.pages[tree.root], tree.root, internal=False)
        self.assertEqual([e.flag for e in es], [ix.OPEN, ix.CLOSE, ix.FENCE])
        self.assertEqual(es[0].key, bytes.fromhex("60 80000002 9f 80000006 60 00000007 0000"))
        self.assertEqual(codec.key_ref(es[1].key), (7, 99))
        with self.assertRaises(ValueError):
            construct(rows, (2, 2), unique=True, **opts)

    def test_bad_direction_spec_fails_even_without_input_rows(self):
        tree = construct([], (1, 2))
        for desc in (False, None, "AD", (True,), (False, 0), (True, True, True)):
            with self.subTest(desc=desc):
                with self.assertRaises(ValueError):
                    construct([], (1, 2), descending=desc)
                with self.assertRaises(ValueError):
                    audit(tree, [], (1, 2), descending=desc)

    def test_unsupported_and_out_of_range(self):
        for d in (3,4,5,7,11,31,999,True):
            with self.assertRaises(ValueError):construct([], [d])
        for row in ((0,1,[1]),(1,-1,[1]),(1,2032,[1]),(1,1,[1<<31]),
                    (1,1,[True]),(1,1,[]),(1,1,[1,2])):
            with self.assertRaises(ValueError):construct([row])
        with self.assertRaises(ValueError):construct([(1,1,[256])],[19])
        with self.assertRaises(ValueError):construct([(1,1,[2])],[24])
        with self.assertRaises(ValueError):construct([(1,1,["A"*247])],[7],collations={0:{"A":1}})

    def test_allocator_and_duplicate_ref_rejection(self):
        rows=group(5)
        for bad in ([],[0],[20],[55,56],[102]):
            with self.assertRaises(ValueError):
                ix.build_index(1,0,[2],rows,lambda n:bad,reserved=[102])
        with self.assertRaises(ValueError):
            ix.build_index(1,0,[2],group(70),lambda n:[4000]*n,capacity=64)
        with self.assertRaises(ValueError):construct(rows + [(20,0,[77])])
        with self.assertRaises(ValueError):construct(group(18),unique=True)

    def test_corrupt_header_prefix_key_fence_tail(self):
        rows=group(20)
        tree=construct(rows)
        raw=tree.pages[tree.root]
        used=struct.unpack_from("<H",raw,20)[0]
        for at in (0,16,17,20,22,24,28,36,48,49,50,53,48+used-1,48+used,0xff2):
            damaged=bytearray(raw)
            damaged[at]^=1
            tree.pages[tree.root]=bytes(damaged)
            with self.subTest(at=at),self.assertRaises(ValueError):audit(tree,rows)

    def test_invalid_claims_and_unknown_child(self):
        rows=group(110)
        t=construct(rows,capacity=96)
        with self.assertRaises(ValueError):audit(t,rows[1:])
        with self.assertRaises(ValueError):audit(t,rows,reserved={t.root})
        t.pages[10000]=t.pages[t.root]
        with self.assertRaises(ValueError):audit(t,rows)
        t.pages.pop(10000)
        raw=t.pages[t.root]
        for to in (None,t.root,0,9999):
            page=bytearray(raw)
            at=51+page[50]
            if to is None:
                to=int.from_bytes(page[at+7+page[at+6]:at+11+page[at+6]],"little")
            struct.pack_into("<I",page,at,to)
            t.pages[t.root]=bytes(page)
            with self.assertRaises(ValueError):audit(t,rows)

    def test_tampered_run(self):
        rows=[(10,s,[1]) for s in range(50)]
        t=construct(rows)
        original=t.pages[t.root]
        at=51+original[50]
        for offset in (at, at+3, at+4):
            damaged=bytearray(original)
            damaged[offset]^=1
            t.pages[t.root]=bytes(damaged)
            with self.assertRaises(ValueError):audit(t,rows)

    def test_sqlite_order_by_matches_physical_composite_traversal(self):
        # Independent ascending reference for integer and NULL ordering.
        rows = [(73 + i//40, i%40, [None if i%11==0 else (i//8)%7-4, i//13%3])
                for i in range(2000)]
        tree = construct(reversed(rows), [1, 21], capacity=96)
        self.assertGreater(tree.depth, 2)
        with closing(sqlite3.connect(":memory:")) as db:
            db.execute("CREATE TABLE fixture(pn INTEGER, slot INTEGER, a INTEGER, b INTEGER)")
            db.executemany("INSERT INTO fixture VALUES(?,?,?,?)",
                           ((p, s, *values) for p, s, values in rows))
            expected = db.execute("SELECT pn, slot FROM fixture ORDER BY a, b, pn, slot").fetchall()

        def traverse(pn, depth):
            entries = ix.parse_page(tree.pages[pn], pn, internal=depth>1)
            if depth > 1:
                for entry in entries:
                    yield from traverse(entry.child, depth-1)
            else:
                for key in ix._expanded(e for e in entries if e.flag != ix.FENCE):
                    page, word = struct.unpack(">IH", key[-6:])
                    yield page, word // 2

        self.assertEqual(list(traverse(tree.root, tree.depth)), expected)

    def test_audit_catches_shared_encoder_error(self):
        rows = group(200)
        # A monotone, consistently wrong writer can produce flawless routing.
        original = codec.component
        with patch.object(codec, "component", lambda v, d: original(v+1, d)):
            tree = construct(rows, capacity=96)
            with self.assertRaisesRegex(ValueError, "unexpected key"):
                audit(tree, rows)
        with patch.object(codec, "rowid", lambda p, s: struct.pack(">BIH", 96, p+1, s*2)):
            tree = construct(rows, capacity=96)
            with self.assertRaisesRegex(ValueError, "unexpected key"):
                audit(tree, rows)

    def test_audit_does_not_reencode_large_mixed_keys(self):
        rows = [(100+i//50, i%50, [
            None if i%5 == 0 else -i, "a"*200 + ("Z" if i%3 else "A"),
            i%256, i%2, datetime.datetime(2025,1,1,12,0,59,i), 2**64-1-i,
        ]) for i in range(600)]
        maps = {1:{"a":10, "A":10, "Z":20}}
        domains = (20, 7, 19, 24, 14, 23)
        tree = construct(rows, domains, capacity=768, collations=maps)
        self.assertGreater(tree.depth, 2)
        with patch.object(ix, "_keys", side_effect=AssertionError("re-encoded")):
            self.assertEqual(audit(tree, reversed(rows), domains,
                                   collations=maps)["key_value_count"], len(rows))

    def test_temporal_truncation_refused(self):
        for domain in (6, 13, 14):
            with self.subTest(domain=domain), self.assertRaises(ValueError):
                construct([(42, 0, ["2020-01-01T00:00:00.0000001"])], [domain])

    def test_strict_generated_trailer_and_empty_fence(self):
        tree = construct([])
        for offset, value in ((0xff2, 3), (0xff2, 0x41), (51, 0x60)):
            raw = bytearray(tree.pages[tree.root])
            raw[offset] = value
            with self.subTest(offset=offset, value=value), self.assertRaises(ValueError):
                ix.parse_page(raw, tree.root, internal=False)

    def test_anchor_collision_and_ambiguous_threshold_pair(self):
        from native_system_catalog import native_index_headers

        # The last byte of the threshold pair reads as page 15 and the
        # first integer key repeats marker 5 exactly 16 bytes after it.
        tree = ix.build_index(9, 1, [2], [(14, i, [5+i]) for i in range(3)], lambda n: [15])
        raw = tree.pages[15]
        self.assertEqual(raw[39:43], raw[:4])
        self.assertEqual(raw[55], raw[16])
        for shift in (0, 7, 29, 300, 510):
            sec = raw[shift:512] + raw[:shift]
            self.assertEqual(ix._anchor(sec, 15), (-shift) % 512)
            data = bytes(15*4096) + sec + raw[512:]
            self.assertEqual(native_index_headers(data), {15:(9, 1)})

        two = bytearray(raw)
        two[150:190] = two[:40]
        with self.assertRaises(ValueError):
            ix._anchor(bytes(two[:512]), 15)
        self.assertEqual(native_index_headers(bytes(15*4096) + two), {})
        # Unique legacy anchors still qualify with unknown threshold bytes.
        old = bytearray(raw)
        old[36:40] = bytes(4)
        self.assertEqual(native_index_headers(bytes(15*4096) + old), {15:(9, 1)})

    def test_physical_roundtrip_with_catalog_header_scan(self):
        try:
            from qbsynth.qbw.discovery_writer import DiscoveryProfile,FixtureParams
            from qbsynth.qbw.layers import _fill
            from native_system_catalog import native_index_headers
            import rowpage11
        except ModuleNotFoundError as e:
            if e.name not in ("qbsynth","rowpage11"):
                raise
            self.skipTest("requires optional generator and decoder")
        rows=group(3300)
        # Use sparse IDs below 20 or above all referenced row pages.
        tree=ix.build_index(42,5,[2],rows,lambda n: range(70,70+2*n,2))
        self.assertTrue(any(int.from_bytes(x[20:22],"little")>3584-48 for x in tree.pages.values()))
        for phase in (0,1):
            p=FixtureParams(DiscoveryProfile(123+phase,64,28,0,False,phase,57))
            physical={}
            filled=bytearray((max(tree.pages)+1)*4096)
            for pn,logical in tree.pages.items():
                raw=ix.encode_page(logical,p)
                self.assertNotEqual(logical,raw)
                physical[pn]=ix.decode_page(raw,pn,p)
                filled[pn*4096:(pn+1)*4096]=_fill(raw,pn,p,-1)
                with self.assertRaises(ValueError):ix.decode_page(raw, pn+1, p)
            self.assertEqual(physical,tree.pages)
            self.assertEqual(native_index_headers(filled),{pn:(42,5) for pn in tree.pages})
            self.assertEqual(ix.validate_index(physical,42,5,tree.root,tree.depth,[2],rows)["row_count"],3300)


if __name__=="__main__":
    unittest.main()
