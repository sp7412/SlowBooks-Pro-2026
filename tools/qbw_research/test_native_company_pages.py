"""Generated-only tests of physical assembly, stock discovery and full-page readback."""
import random
import unittest
from unittest.mock import patch

import native_company_pages as physical
import native_engine_metadata as metadata
import native_index_writer as indexes
import native_row_writer as rows


def mixed_pages():
    keys = [(4, slot, [slot]) for slot in range(500)]
    tree = indexes.build_index(11, 3, (2,), keys, lambda n: range(10, 10+n))
    count = 10 + len(tree.pages) + 12
    free = range(count-12, count)
    pages = {
        **rows.regional_maps(count, free, {4: 1, 5: 1, 6: 20, 7: 20, 8: 20, 9: 20}),
        2: metadata.build_bootstrap_map(2, count, [4]),
        3: metadata.build_index_reference_map(3, count, [tree.root]),
        4: rows.encode_row_page(4, 11, [rows.row_bytes(i.to_bytes(2, "little"))
                                         for i in range(500)], physical_type=1),
        5: rows.encode_row_page(5, 12, [None, rows.row_bytes(b"A" * 3000)], physical_type=7),
        **tree.pages,
        **{pn: rows.encode_row_page(pn, 11, []) for pn in free},
    }
    chunks = rows.LongPagePool(12, range(6, 10), chunk_payload=380)
    chunks.descriptor(bytes(range(256)) + bytes(range(124)) + b"\xff"*380
                      + random.Random(4).randbytes(380) + b"last")
    pages.update(chunks.pages)
    return metadata.build_header(count), pages, tree, keys


class PhysicalCompanyTests(unittest.TestCase):
    def test_dense_high_bit_text_does_not_depend_on_printability(self):
        header, pages, _, _ = mixed_pages()
        # More printable but incorrect multiplier candidates must lose to
        # the actual row-length chain, even without neighboring hints.
        pages[5] = rows.encode_row_page(5, 12, [rows.row_bytes(b"\xe9" * 200)] * 19,
                                        physical_type=7)
        for seed in (1, 17):
            image = physical.encode(header, pages, seed)
            with patch("rowpage11.learn_d_hints", return_value=(0, 0)):
                _, _, decoded = physical.decode(image)
            self.assertEqual(decoded[5].raw, pages[5])

    def test_stock_reader_mixed_page_types_and_binary_chains(self):
        import page11
        import sector7
        header, pages, tree, keys = mixed_pages()
        self.assertGreater(tree.depth, 1)
        self.assertTrue(any(any(p[3584:4080]) for p in tree.pages.values()))
        for seed in (0, 19, -437):
            with self.subTest(seed=seed):
                image = physical.encode(header, pages, seed)
                self.assertEqual(image[:4096], header)
                self.assertEqual(len(image), 4096*(1+len(pages)))
                with patch.object(physical, "_parameters", side_effect=AssertionError):
                    data, c7, decoded = physical.decode(image)
                    exact, _, counts = sector7.learn([data])
                    self.assertEqual(c7, exact)
                    self.assertEqual(len(exact), 5)
                    self.assertEqual(len(counts), 1)
                    expected = {pn: p for pn, p in pages.items() if p[16] == 4}
                    self.assertEqual({pn: p.raw for pn, p in decoded.items()}, expected)
                    self.assertEqual({p.pn: p.raw for p in page11.iter_pages(data, c7=c7)}, expected)
                    for pn in (1, 2, 3):
                        self.assertEqual(physical.read_map(data, c7, pn), pages[pn])
                    found = {pn: physical.read_index(data, c7, pn) for pn in tree.pages}
                    self.assertEqual(found, tree.pages)
                    result = indexes.validate_index(found, 11, 3, tree.root, tree.depth, (2,), keys)
                    self.assertEqual(result["row_count"], len(keys))

    def test_seed_reproducibility_without_header_hints(self):
        header, pages, _, _ = mixed_pages()
        first = physical.encode(header, pages, 56)
        second = physical.encode(header, dict(reversed(list(pages.items()))), 56)
        third = physical.encode(header, pages, 10007)
        self.assertEqual(first, second)
        self.assertEqual(first[:4096], third[:4096])
        self.assertNotEqual(first[4096:], third[4096:])

    def test_free_pages_still_cover_each_bank_across_regional_map(self):
        for seed in (1, 21, 222):
            params = physical._parameters(seed)
            for start in range(4053, 4066):
                free = [pn for pn in range(start, start+13) if pn % 4064 != 1]
                observed = {params.profile.rotation(params.r0(pn, 0), 7, pn) for pn in free}
                self.assertEqual(observed, set(params.rotations))

    def test_invalid_geometry_identity_and_marker(self):
        header, pages, _, _ = mixed_pages()
        broken = bytearray(pages[1])
        broken[16] = 11
        for replacement in (bytes(broken), pages[2], pages[1][:-1], None):
            with self.assertRaises(ValueError):
                physical.encode(header, {**pages, 1: replacement}, 7)
        sparse = dict(pages)
        sparse[99] = sparse.pop(4)
        with self.assertRaises(ValueError):
            physical.encode(header, sparse, 7)
        with self.assertRaises(ValueError):
            physical.encode(header[:-1], pages, 7)
        with self.assertRaises(ValueError):
            physical.decode(header + b"\0")

    def test_fails_when_encoder_inverse_disagrees(self):
        header, pages, _, _ = mixed_pages()
        for module, method in ((metadata, "encode_metadata_page"), (indexes, "encode_page")):
            encode = getattr(module, method)

            def corrupt(logical, params, pn):
                raw = bytearray(encode(logical, params, pn))
                raw[3991] ^= 0x80
                return bytes(raw)

            with patch.object(module, method, corrupt), self.assertRaisesRegex(
                    physical.CompanyPageError, "round trip"):
                physical.encode(header, pages, 7)

    def test_no_speculative_readback_on_missing_evidence(self):
        header, pages, _, _ = mixed_pages()
        image = physical.encode(header, pages, 17)
        for counts in ({}, {1: 2, 3: 4}):
            with patch("sector7.learn", return_value=({1: bytes(496)}, {}, counts)):
                with self.assertRaisesRegex(physical.CompanyPageError, "observations"):
                    physical.decode(image)
        data, c7, _ = physical.decode(image)
        for reader in (physical.read_map, physical.read_index):
            for pn in (0, -1, True, len(pages)+1, 4):
                with self.assertRaises(ValueError):
                    reader(data, c7, pn)
        c7.clear()
        with self.assertRaisesRegex(physical.CompanyPageError, "observations"):
            physical.read_map(data, c7, 1)
        with self.assertRaisesRegex(physical.CompanyPageError, "observations"):
            physical.read_index(data, c7, 10)


if __name__ == "__main__":
    unittest.main()
