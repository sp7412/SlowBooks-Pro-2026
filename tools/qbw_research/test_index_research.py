from dataclasses import replace
import unittest
from index_research import (
    Entry, IndexError, Tree, component, make_key, pack_page, parse_page,
    build_tree, validate_tree, lookup, EXPLICIT, END,
)


class IndexTests(unittest.TestCase):
    def key(self, i):
        return make_key([i % 27], [2], 10 + i // 100, i % 100)

    def test_signed_order_and_exact_width(self):
        values = [-2**31, -1, 0, 1, 2**31-1]
        keys = [component(v, 2) for v in values]
        self.assertEqual(keys, sorted(keys))
        self.assertEqual(keys[0], bytes.fromhex("6000000000"))
        self.assertEqual(keys[-1], bytes.fromhex("60ffffffff"))
        for bad in (2**31, -2**31-1, 1.0, True):
            with self.assertRaises(IndexError):
                component(bad, 2)

    def test_null_and_unsupported_domain(self):
        self.assertLess(component(None, 2), component(-2**31, 2))
        for d in (3, 4, 5, 7, 11):
            with self.assertRaises(IndexError):
                component(None, d)

    def test_date_preserves_order(self):
        self.assertLess(component("2020-01-01", 6), component("2020-01-02", 6))
        with self.assertRaises(IndexError):
            component("2020-01-01 12:00:00", 6)
        self.assertLess(component("2020-01-01 01:02:03.000001", 13),
                        component("2020-01-01 01:02:03.000002", 13))

    def test_canonical_page_and_corrupt_lengths(self):
        entries = [Entry(EXPLICIT, self.key(i)) for i in (1,2,3)]
        raw = pack_page(10, 100, 1, entries, internal=False)
        self.assertEqual(entries, parse_page(raw, internal=False, expected_page=10))
        for field, value in ((20, (END-48+1).to_bytes(2,"little")), (22,b"\0\0"), (49,b"\xff"), (50,b"\xff")):
            bad = bytearray(raw)
            bad[field:field+len(value)] = value
            with self.assertRaises(IndexError):
                parse_page(bytes(bad), internal=False)
        with self.assertRaises(IndexError):
            parse_page(raw[:-1], internal=False)

    def test_multilevel_and_duplicate_values(self):
        keys = [self.key(i) for i in range(1800)]
        tree = build_tree(reversed(keys), 100, 1, 200, capacity=96)
        res = validate_tree(tree, keys)
        self.assertEqual(res["leaf_keys"], len(keys))
        self.assertGreater(res["depth"], 1)
        self.assertTrue(all(lookup(tree,k) for k in keys))
        self.assertFalse(lookup(tree,make_key([30],[2],9,3)))
        self.assertEqual(tree, build_tree(keys, 100, 1, 200, capacity=96))

    def test_empty(self):
        t = build_tree([], 100, 1, 200)
        self.assertEqual(validate_tree(t, []), {"index_pages":1,"leaf_keys":0,"depth":0})
        self.assertFalse(lookup(t,self.key(0)))

    def test_duplicate_row_ref(self):
        with self.assertRaises(IndexError):
            build_tree([self.key(1),self.key(1)],100,1,200)

    def test_unreachable_and_missing(self):
        keys = [self.key(i) for i in range(180)]
        t = build_tree(keys,100,1,200,capacity=96)
        with self.assertRaises(IndexError):
            validate_tree(replace(t,pages={**t.pages,9999:t.pages[t.root]}),keys)
        pages = dict(t.pages)
        del pages[min(pages)]
        with self.assertRaises(IndexError):
            validate_tree(replace(t,pages=pages),keys)

    def test_cycle_and_invalid_separator(self):
        keys = [self.key(i) for i in range(180)]
        t = build_tree(keys,100,1,200,capacity=96)
        internal, raw = t.pages[t.root]
        self.assertTrue(internal)
        es = parse_page(raw,internal=True)
        for bad in (replace(es[0],child=t.root),replace(es[0],key=b"\x01")):
            new = dict(t.pages)
            new[t.root] = (True,pack_page(t.root,100,1,[bad]+es[1:],internal=True))
            with self.assertRaises(IndexError):
                validate_tree(replace(t,pages=new),keys)

    def test_missing_expected_key(self):
        keys = [self.key(i) for i in range(180)]
        t = build_tree(keys,100,1,200)
        with self.assertRaises(IndexError):
            validate_tree(t,keys[:-1])


if __name__ == "__main__":
    unittest.main()
