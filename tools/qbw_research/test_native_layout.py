import dataclasses
import unittest
try:
    from native_layout import build_layout, validate_layout, LayoutError
except ModuleNotFoundError as exc:
    if exc.name != "qbsynth": raise
    raise unittest.SkipTest("optional qbsynth package unavailable") from exc
from index_research import IndexError
from qbsynth.qbw.schema import Column
from qbsynth.qbw.layers import QbwFormatError

class NativeLayoutTests(unittest.TestCase):
    def setUp(self):
        self.tables = {"example":([Column("id",2,4,nullable=False),Column("memo",7,255)],
                                 [[i, "test"] for i in range(500)]),
                       "empty":([Column("id",2,4)],[])}
        self.specs = {"example":(("id",),),"empty":(("id",),)}
        self.layout = build_layout(self.tables,self.specs,capacity=96)
    def check(self,l):
        return validate_layout(l,self.tables,self.specs)
    def test_roundtrip(self):
        result=self.check(self.layout)
        self.assertEqual(result["rows"],500)
        self.assertEqual(result["index_keys"],500)
        self.assertEqual(result["indexes"],2)
        self.assertFalse(result["native_compatible"])
        self.assertGreater(result["index_pages"],10)
        self.assertEqual(self.layout,build_layout(self.tables,self.specs,capacity=96))
    def test_missing_page(self):
        self.layout.pages.pop(1)
        with self.assertRaises(LayoutError):self.check(self.layout)
    def test_shared_page(self):
        self.layout.catalogs[2] += self.layout.catalogs[1]
        with self.assertRaises(LayoutError):self.check(self.layout)
    def test_wrong_owner(self):
        self.layout.allocation[1]=("catalog",2,0)
        with self.assertRaises(LayoutError):self.check(self.layout)
    def test_orphan(self):
        pn=len(self.layout.pages)+1
        self.layout.pages[pn]=bytes(4096)
        self.layout.allocation[pn]=("row",100,0)
        with self.assertRaises(LayoutError):self.check(self.layout)
    def test_root_missing(self):
        ix=self.layout.indexes[0]
        self.layout.indexes=(dataclasses.replace(ix,root=99999),)+self.layout.indexes[1:]
        with self.assertRaises(IndexError):self.check(self.layout)
    def test_missing_index(self):
        self.layout.indexes=self.layout.indexes[:-1]
        with self.assertRaises(LayoutError):self.check(self.layout)
    def test_corrupt_catalog(self):
        pn=self.layout.catalogs[1][0]
        self.layout.pages[pn]=bytes(4096)
        with self.assertRaises(QbwFormatError):self.check(self.layout)
    def test_changed_expected(self):
        self.tables["example"][1][0][1]="different"
        with self.assertRaises(LayoutError):self.check(self.layout)
    def test_unknown_index_column(self):
        with self.assertRaises(LayoutError):build_layout(self.tables,{"example":(("missing",),)})
