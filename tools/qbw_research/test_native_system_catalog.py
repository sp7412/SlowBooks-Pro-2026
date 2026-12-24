import struct,unittest
from types import SimpleNamespace
from unittest.mock import patch
from native_system_catalog import discover_schemas,native_index_headers,audit_maps,CORE
from native_bitmap import Bitmap

def cols(names):return [dict(name=n,domain=21,width=4,nullable=False) for n in names]

class SystemCatalogTests(unittest.TestCase):
    def test_bootstrap_from_matching_view_only(self):
        schema={501:cols(CORE[3]),502:cols(CORE[4]),503:cols(CORE[5]),504:cols(CORE[60])}
        names={501:"SYSIDX",502:"SYSPHYSIDX",503:"SYSIDXCOL",504:"SYSOBJECT"}
        r=discover_schemas(names,schema)
        self.assertEqual(set(r),{3,4,5,60})
        self.assertNotIn("file_id",[c["name"] for c in r[3][1]])
        self.assertEqual([c["name"] for c in r[4][1][-2:]],["allocation_bitmap","long_value_bitmap"])
        schema[502][0]["name"]="invalid"
        self.assertNotIn(4,discover_schemas(names,schema))
    def test_actual_schema_matches_view(self):
        schema={7:cols(("dbspace_id","dbspace_name")),507:cols(("dbspace_id","dbspace_name","derived"))}
        self.assertIn(7,discover_schemas({507:"SYSDBSPACE"},schema))
        schema[7][0]["domain"]=8
        self.assertNotIn(7,discover_schemas({507:"SYSDBSPACE"},schema))
    def test_no_guess_on_duplicate_view(self):
        self.assertEqual(discover_schemas({1:"SYSIDX",2:"SYSIDX"},{1:cols(CORE[3]),2:cols(CORE[3])}),{})
    def test_index_type3_and_ambiguity(self):
        try:import rowpage11
        except ModuleNotFoundError:self.skipTest("optional decoder absent")
        def page(pn,typ):
            raw=bytearray(4096);raw[:4]=pn.to_bytes(4,"little");raw[16]=5
            raw[24:32]=struct.pack("<II",10,3);raw[0xff2]=typ
            raw[:512]=raw[412:512]+raw[:412]
            return raw
        self.assertEqual(native_index_headers(bytes(4096)+page(1,1)+page(2,3)),{1:(10,3),2:(10,3)})
        self.assertEqual(native_index_headers(bytes(4096)+page(1,5)),{})
    def test_map_reconciliation_not_just_decode(self):
        refs={"allocation_bitmap":1,"long_value_bitmap":2,"root":8}
        with patch("native_system_catalog.read_bitmap",side_effect=[Bitmap(32,frozenset({8,9})),Bitmap(0,frozenset())]):
            r=audit_maps([((10,3),refs)],{}, {(10,3):{8,9}},index=True)
        self.assertEqual(r["roots_in_map"],1)
        self.assertEqual(r["exact_page_sets"],1)
        self.assertEqual(r["unmatched_map_pages"],0)
        with patch("native_system_catalog.read_bitmap",side_effect=[Bitmap(32,frozenset({8})),Bitmap(0,frozenset())]):
            r=audit_maps([((10,3),refs)],{}, {(10,3):{8,9}},index=True)
        self.assertEqual(r["unmapped_header_pages"],1)
        self.assertNotIn("exact_page_sets",r)
