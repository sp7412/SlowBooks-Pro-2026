import struct,unittest
from types import SimpleNamespace
from unittest.mock import patch
from native_system_catalog import discover_schemas,native_index_headers,audit_maps,discover_index_bitmap_fields,read_bitmap,CORE
from native_bitmap import Bitmap,encode_bitmap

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
    def test_missing_foreign_table_id_only_at_known_gap(self):
        fields=("foreign_table_id","foreign_index_id","primary_table_id","primary_index_id","match_type","check_on_commit","nulls")
        source=cols(fields)
        actual=[dict(c,column_id=i) for i,c in enumerate(source[1:],2)]
        schemas={6:actual,506:source}
        result=discover_schemas({506:"SYSFKEY"},schemas)
        self.assertEqual([c["name"] for c in result[6][1]],list(fields))
        actual[0]["column_id"]=1
        self.assertNotIn(6,discover_schemas({506:"SYSFKEY"},schemas))
    def test_dbfile_appended_internal_lob_map(self):
        source=cols(("dbfile_id","dbspace_id","dbfile_name","file_name"))
        result=discover_schemas({570:"SYSDBFILE"},{70:source,570:source})
        self.assertEqual(result[70][1][-1],dict(name="lob_map",domain=28,width=32767,nullable=True))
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
    def test_actual_relocated_catalog_precedes_legacy_view(self):
        actual=cols(CORE[3])
        actual=[dict(c,column_id=i) for i,c in enumerate(actual,1)]
        names={813:"ISYSIDX",501:"SYSIDX"}
        found=discover_schemas(names,{813:actual,501:cols(CORE[3])})
        self.assertEqual(set(found),{813})
        self.assertEqual(found[813][0],"ISYSIDX")
    def test_short_map_cp1252_nonlatin1_codepoint(self):
        import schema11
        raw=encode_bitmap(Bitmap(32,frozenset({7})))
        self.assertIn("€",schema11.decode_text(raw))
        self.assertEqual(read_bitmap({},schema11.decode_text(raw)).pages,{7})
    def test_index_bitmap_roles_are_derived_not_field_names(self):
        def bitmap(*pn):return encode_bitmap(Bitmap(128,frozenset(pn)))
        rec={"table_id":81,"phys_index_id":2,"root":11,
             "relocated_a":bitmap(99),"relocated_b":bitmap(11,12),
             "relocated_c":bitmap(23)}
        fields=[dict(name=n,domain=31,width=32767) for n in ("relocated_a","relocated_b","relocated_c")]
        expected={(81,2):{11,12,23}}
        self.assertEqual(discover_index_bitmap_fields([rec],fields,{},expected),
                         ("relocated_b","relocated_c"))
        rec["relocated_a"]=bitmap(23)  # equally evidenced pair; do not guess
        self.assertIsNone(discover_index_bitmap_fields([rec],fields,{},expected))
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
