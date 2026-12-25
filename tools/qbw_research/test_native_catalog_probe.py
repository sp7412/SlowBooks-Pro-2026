import struct
import unittest
from types import SimpleNamespace
from native_catalog_probe import coverage,root_evidence,index_headers

def rec(owner,index,root,extra=False):
    b=b"\x00"+struct.pack("<III",owner,index,root)
    if extra:b=b"\x00"+b
    return struct.pack("<HB",len(b)+3,0x40 if extra else 0)+b

def page(owner,*rows):
    return SimpleNamespace(owner=owner,rows=lambda:iter((i,row,trust) for i,(row,trust) in enumerate(rows)))

class CatalogProbeTests(unittest.TestCase):
    def test_independent_root_match_and_mismatch(self):
        p=page(4,(rec(10,3,8),True),(rec(11,3,9,True),True),
               (rec(10,2,8),True),(rec(10,3,99),True),(rec(10,3,0),True))
        result=root_evidence([p],{8:(10,3),9:(11,3)},20)
        self.assertEqual(result["candidate_slots"],{"confirmed":2,"header_mismatch":1,"out_of_range":1,"zero":1})
        self.assertEqual(result["distinct_owner_index_pairs"],2)
        self.assertFalse(result["native_catalog_complete"])
    def test_distinct_conflicts(self):
        r=root_evidence([page(4,(rec(10,3,8),True),(rec(10,3,9),True))],
                        {8:(10,3),9:(10,3)},20)
        self.assertEqual(r["conflicting_pairs"],1)
        self.assertEqual(r["distinct_confirmed_pages"],2)
    def test_trust_owner_and_short(self):
        r=root_evidence([page(3,(rec(10,3,8),True)),
                         page(4,(rec(10,3,8),False),(b"abc",True))],{8:(10,3)},20)
        self.assertEqual(r["candidate_slots"],{"short":1,"untrusted":1})
    def test_coverage(self):
        p=[page(1,(b"a",True)),page(2,(b"a",False)),page(4,(b"a",True)),
           page(100,(b"a",True)),page(101,(b"a",True))]
        r=coverage(p,{100:"known",101:"no_schema"},{100:[1]})
        self.assertEqual(r["catalog_only"],{"pages":2,"owners":2,"trusted_slots":1})
        self.assertEqual(r["missing_schema_or_name"],{"pages":2,"owners":2,"trusted_slots":2})
        self.assertEqual(r["export_eligible"],{"pages":1,"owners":1})
    def test_header_rotation(self):
        raw=bytearray(4096);raw[:4]=(1).to_bytes(4,"little");raw[16]=5
        raw[24:32]=struct.pack("<II",10,3);raw[0xff2]=1
        # Right rotate by 100; decoder uses left rotation.
        raw[:512]=raw[412:512]+raw[:412]
        self.assertEqual(index_headers(bytes(4096)+raw),{1:(10,3)})
        raw[0xff2]=5
        self.assertEqual(index_headers(bytes(4096)+raw),{})

    def test_relocated_root_duplicate_and_bad_length(self):
        raw = rec(66, 12, 102)
        rows = page(871, (raw, True), (raw, True), (raw + b"x", True))
        report = root_evidence([rows], {102:(66,12)}, 110, owner_id=871)
        self.assertEqual(report["candidate_slots"],
                         {"confirmed":2, "duplicate_confirmed":1, "invalid_length":1})
        self.assertEqual(report["distinct_confirmed_pages"], 1)

    def test_index_anchor_ambiguity_and_geometry(self):
        raw = bytearray(4096)
        raw[0xff2] = 1
        raw[0] = 1
        raw[16] = 5
        raw[24] = 9
        raw[100:140] = raw[:40]
        self.assertEqual(index_headers(bytes(4096)+raw), {})
        raw[136:140] = bytes.fromhex("cc 0e cc 0f")
        self.assertEqual(index_headers(bytes(4096)+raw), {1:(9,0)})
        raw[20:22] = raw[120:122] = b"\xff\xff"
        self.assertEqual(index_headers(bytes(4096)+raw), {})
        with self.assertRaises(ValueError):
            index_headers(bytes(4096)+raw[:-1])
