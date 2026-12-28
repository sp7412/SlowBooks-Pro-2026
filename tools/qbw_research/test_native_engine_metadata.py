"""Independent cross-checks for generated page-zero fields and special maps."""
from datetime import datetime, timezone
import importlib.util
import struct
import unittest

import native_engine_metadata as m


class EngineHeader(unittest.TestCase):
    def test_observed_public_date_and_offsets(self):
        # F5/F11 public sample creation time provides an independent test vector.
        h = m.build_header(10537, created_at=datetime(2009,8,31,0,45))
        self.assertEqual(len(h),4096)
        self.assertEqual(struct.unpack_from("<IIHHI",h,0x10),
                         (3,0xDA7ABA5E,201,12,10537))
        self.assertEqual(h[0x2A:0x2E], bytes.fromhex("2d68d60c"))
        self.assertEqual(h[0x2B8:0x2BC],bytes.fromhex("5eba7ada"))
        self.assertTrue(h[0x16c:].startswith(b"1252LATIN1"))
        self.assertTrue(h[0x2C4:].startswith(m.FINGERPRINT*2))
        self.assertFalse(any(x in h.lower() for x in (b"{", b"seed", b"qbsynth", b"synthetic")))
        result=m.inspect_header(h,page_count=10537)
        self.assertEqual(result["created_at"],"2009-08-31 00:45")
        self.assertFalse(result["engine_compatibility_verified"])

    def test_signature_discovery(self):
        h=m.build_header(50,format_version=(202,14),
                         fingerprint=b"Sybase Inc., Copyright (c)2000 11.0.1.1 ",
                         fingerprint_at=0x400)
        info=m.inspect_header(h,page_count=50)
        self.assertEqual(info["format_version"],(202,14))
        self.assertEqual(info["fingerprint_at"],0x400)

    def test_header_faults(self):
        h=m.build_header(300)
        for i in [0x08,0x10,0x14,0x1C,0x16C,0x2B8,0x2C4,0x500,4095]:
            broken=bytearray(h)
            broken[i]^=1
            with self.subTest(i=i), self.assertRaises(m.MetadataError):
                m.inspect_header(broken,page_count=300)
        with self.assertRaises(m.MetadataError):
            m.inspect_header(h,page_count=301)

    def test_reject_invalid_fields(self):
        for kwargs in (dict(created_at=datetime(1500,1,1)),
                       dict(created_at=datetime(2020,1,1,0,0,1)),
                       dict(created_at=datetime(2020,1,1,tzinfo=timezone.utc)),
                       dict(format_version=(1,True)),dict(format_version=(-1,1)),
                       dict(fingerprint_at=0x2b8),dict(fingerprint_at=4095),
                       dict(fingerprint=b"Sybase Inc., Copyright (c)2000 17.0.1.1 ")):
            with self.subTest(kwargs=kwargs), self.assertRaises(m.MetadataError):
                m.build_header(9,**kwargs)
        for size in (True,1,0,-5,m.MAX_BITS+1):
            with self.assertRaises(m.MetadataError):
                m.build_header(size)


class EngineMaps(unittest.TestCase):
    def setUp(self):
        self.maps={4:m.build_bootstrap_map(4,400,[23,77]),
                   11:m.build_bootstrap_map(11,400,[190,200]),
                   15:m.build_index_reference_map(15,400,[2,16])}
        self.header=m.build_header(400)
        self.expected={"page_count":400,"catalog_pages":[23,77,190,200],
                       "index_pages":[2,16],"free_pages":[3,8],"reserved_pages":[1]}

    def test_page_bytes_and_sparse_literal(self):
        # Independent one-word example: 32 valid bits, one 32-bit literal.
        page=m.build_bootstrap_map(5,32,[2,9,30])
        self.assertEqual(page[:4],b"\x05\0\0\0")
        self.assertEqual((page[16],page[0xff2]),(20,8))
        self.assertEqual(struct.unpack_from("<III",page,24),(32,1,(1<<2)|(1<<9)|(1<<30)))
        self.assertEqual(m.parse_metadata_map(page,5,page_count=32),((8,20),{2,9,30}))

    def test_validate_against_independent_coverage(self):
        result=m.validate_metadata(self.header,self.maps,**self.expected)
        self.assertEqual(result["bootstrap_maps"],2)
        self.assertEqual(result["bootstrap_mapped_pages"],4)
        self.assertEqual(result["marker21_references"],2)
        self.assertFalse(result["marker21_purpose_verified"])

    def test_no_index(self):
        del self.maps[15]
        self.expected["index_pages"]=[]
        result=m.validate_metadata(self.header,self.maps,**self.expected)
        self.assertEqual(result["marker21_maps"],0)
        self.maps[15]=m.build_index_reference_map(15,400,[])
        self.assertEqual(m.validate_metadata(self.header,self.maps,**self.expected)["marker21_references"],0)

    def test_invalid_ownership(self):
        for changed in ({"catalog_pages":[2,77,190,200]}, {"free_pages":[4]},
                        {"reserved_pages":[190]}, {"index_pages":[2,5]},
                        {"catalog_pages":[23,77,190]}, {"free_pages":[77]},
                        {"catalog_pages":[23,77,190,200,200]}):
            with self.subTest(changed=changed), self.assertRaises(m.MetadataError):
                m.validate_metadata(self.header,self.maps,**(self.expected|changed))
        self.maps[25]=m.build_bootstrap_map(25,400,[23])
        with self.assertRaises(m.MetadataError):
            m.validate_metadata(self.header,self.maps,**self.expected)

    def test_reject_illegal_references_or_excessive_maps(self):
        for target in ([4],[1,1],[0],[400],[False],[]):
            with self.subTest(target=target), self.assertRaises(m.MetadataError):
                m.build_bootstrap_map(4,400,target)
        with self.assertRaisesRegex(m.MetadataError,"seven-sector"):
            m.build_bootstrap_map(2,64000,range(32,64000,32))

    def test_malformed_map_refused(self):
        for i in (0,8,16,19,24,28,32,100,4082,4095):
            bad=bytearray(self.maps[4])
            bad[i]^=1
            with self.subTest(i=i), self.assertRaises(m.MetadataError):
                m.validate_metadata(self.header,self.maps|{4:bad},**self.expected)

    @unittest.skipUnless(importlib.util.find_spec("discovery11"),"requires discovery decoder")
    def test_decoder_observes_header(self):
        import discovery11
        raw=self.header+bytes(399*4096)
        result=discovery11.discover_header(raw)
        self.assertEqual(result["family"],"sa11-candidate")
        self.assertTrue(result["engine_version_confirmed"])


@unittest.skipUnless(importlib.util.find_spec("qbsynth"),"requires patched qbsynth")
class MetadataPhysical(unittest.TestCase):
    def test_physical_inverse_varied_profiles(self):
        from qbsynth.qbw.discovery_writer import FixtureParams, DiscoveryProfile
        for p in (DiscoveryProfile(17,32,44,-1,False,1,61),
                  DiscoveryProfile(28,48,20,0,True,0,86,False)):
            params=FixtureParams(p)
            for pn,build in ((4,m.build_bootstrap_map),(5,m.build_index_reference_map)):
                with self.subTest(pn=pn,seed=p.seed):
                    logical=build(pn,400,[2,12,35,189,395])
                    raw=m.encode_metadata_page(logical,params,pn)
                    self.assertEqual(raw[-16:],logical[-16:])
                    self.assertEqual(m.decode_metadata_page(raw,pn,params),logical)
                    corrupted=bytearray(raw)
                    corrupted[0xff2]=7
                    with self.assertRaises(m.MetadataError):
                        m.decode_metadata_page(corrupted,pn,params)

    @unittest.skipUnless(importlib.util.find_spec("dbspace11"),"requires discovery decoder")
    def test_separate_audit_of_sparse_payload_in_several_sectors(self):
        import dbspace11, rowpage11
        from qbsynth.qbw import layers
        from qbsynth.qbw.discovery_writer import FixtureParams, DiscoveryProfile
        from bitmap11 import decode_bitmap_prefix
        # One target in each second word, requiring > 512 bytes of map.
        expected=set(range(32,18000,64))
        profile=DiscoveryProfile(11,64,20,0,True,1,61)
        params=FixtureParams(profile)
        pn=3
        logical=m.build_bootstrap_map(pn,20000,expected)
        raw=m.encode_metadata_page(logical,params,pn)
        decoded=bytes(pn*4096)+layers._fill(raw,pn,params,-1)
        previous=(rowpage11.PHASE_XOR,rowpage11.FLIP_BELOW)
        try:
            rowpage11.PHASE_XOR=profile.phase_xor
            rowpage11.FLIP_BELOW=profile.flip_below
            head=dbspace11.head_sectors(decoded,pn)
        finally:
            rowpage11.PHASE_XOR,rowpage11.FLIP_BELOW=previous
        self.assertEqual(head,logical[:7*512])
        self.assertEqual(decode_bitmap_prefix(head[24:])[0].pages,expected)


if __name__=="__main__":
    unittest.main()
