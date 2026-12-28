import datetime
import unittest
from decimal import Decimal, localcontext
from unittest.mock import patch

from native_row_writer import (WriterError, LongPagePool, encode_row, encode_row_page,
                               encode_numeric, regional_maps)


def col(name,domain,width,nullable=False):
    return dict(name=name,domain=domain,width=width,nullable=nullable)


class SourceFreeWriterTests(unittest.TestCase):
    def test_exact_numeric_sign_scale_and_range(self):
        import schema11 as s
        for value in ("0","-12345.6789","0.00000007","3e50","99999999999999999999999999999999"):
            with self.subTest(value=value),localcontext() as ctx:
                ctx.prec=100
                raw=encode_numeric(value)
                result,end=s.read_numeric(raw,0)
                self.assertEqual(result,Decimal(value))
                self.assertEqual(end,len(raw))
        for value in (float("inf"),0.1,"NaN","1e400","1e-400"):
            with self.assertRaises(WriterError):encode_numeric(value)

    def test_canonical_typed_row_from_values(self):
        import schema11 as s
        cols=[col("amount",3,20),col("day",6,4),col("created",13,8),
              col("credit",19,1,True),col("memo",7,2000),
              col("small_binary",11,64),col("signed",2,4),col("real",4,4)]
        values={"amount":Decimal("-12.3434"),"day":datetime.datetime(2020,5,4),
                "created":datetime.datetime(2020,5,4,11,6,7,890123),"credit":None,
                "memo":"é€"+chr(0x81)+"x"*180,"small_binary":bytes(range(45)),
                "signed":-987,"real":1.25}
        raw=encode_row(values,cols)
        actual=s._walk(raw,cols,max_drop=0)
        self.assertIsNotNone(actual)
        actual["small_binary"]=bytes(ord(x) for x in actual["small_binary"])
        self.assertEqual(actual,values)
        bad=dict(values,real=0.1)
        with self.assertRaises(WriterError):encode_row(bad,cols)
        with self.assertRaises(WriterError):encode_row(dict(values,memo="☺"),cols)

    def test_long_payloads_and_independent_page_placement(self):
        from page11 import Page
        import schema11 as s
        # Noncontiguous addresses are chosen independently of any source.
        ids=[19,8,71,101,15]
        pool=LongPagePool(721,ids,chunk_payload=2100)
        value=(b"\x00\x81\xfe\xff"*1640)
        cols=[col("blob",12,32767),col("memo",7,32767)]
        actual=encode_row({"blob":value,"memo":"note"},cols,long_pool=pool)
        rec=s._walk(actual,cols,max_drop=0)
        pages={pn:Page(pn,lp,True) for pn,lp in pool.pages.items()}
        self.assertEqual(set(pages),set(ids[:4]))
        result,ok=s.resolve_long(pages,rec["blob"],12)
        self.assertTrue(ok)
        self.assertEqual(result,value)
        self.assertEqual(rec["memo"],"note")
        last=pages.pop(ids[3])
        self.assertIsNone(s.chunk_bytes(pages,rec["blob"]))
        pages[last.pn]=last
        self.assertEqual(s.chunk_bytes(pages,rec["blob"]),value)

    def test_long_allocation_is_rolled_back_on_invalid_row(self):
        pool=LongPagePool(100,[6,10,12],chunk_payload=1200)
        fields=[col("blob",12,32767),col("int",2,4)]
        with self.assertRaises(WriterError):
            encode_row({"blob":bytes(1800),"int":1.2},fields,long_pool=pool)
        self.assertEqual(pool.pages,{})
        self.assertEqual(pool.pos,0)
        with self.assertRaises(WriterError):
            encode_row({"blob":bytes(4000),"int":1},fields,long_pool=pool)
        self.assertEqual(pool.pos,0)

    def test_deleted_slots_and_header_stash(self):
        from page11 import Page
        cols=[col("name",7,32)]
        rows=[encode_row({"name":x},cols) for x in ("first","second","third")]
        lp=encode_row_page(73,888,[rows[0],None,rows[1],rows[2]],kind=3,physical_type=7)
        page=Page(73,lp,True)
        self.assertTrue(page.valid_directory())
        self.assertEqual(page.slots[1],0)
        self.assertEqual(list(page.rows()),[(0,rows[0],True),(2,rows[1],True),(3,rows[2],True)])
        self.assertEqual(lp[0xff2],7)

    def test_regional_planes_derive_geometry_and_contents(self):
        from dbspace11 import discover_allocation, regional_planes
        from page11 import Page
        import struct
        n=112
        # Vary spacing, offset, bit order and base address; category geometry
        # is checked against independent row objects rather than map bytes.
        for stride,offset,delta,lsb in ((32,24,-1,False),(24,40,0,True),(48,36,0,False)):
            with self.subTest(stride=stride,offset=offset,delta=delta,lsb=lsb):
                anchors=set(range(1,n,stride))
                live={pn:(pn*7//3)%5 for pn in range(1,n) if pn not in anchors and pn%4!=0}
                free=set(range(1,n))-set(live)-anchors
                maps=regional_maps(n,free,live,stride=stride,offset=offset,
                                   base_delta=delta,lsb_first=lsb)
                data=bytearray(n*4096)
                struct.pack_into("<IIHHI",data,0x10,3,0xDA7ABA5E,201,12,n)
                for pn,raw in maps.items():
                    data[pn*4096:(pn+1)*4096]=raw
                rows={pn:Page(pn,encode_row_page(pn,123,[],kind=k),True) for pn,k in live.items()}
                # Deliberately omit physical fill/rotation: this test covers
                # the writer primitive's logical bytes and independent map
                # interpretation, not sector-calibration reconstruction.
                with patch("dbspace11.head_sectors",side_effect=lambda d,pn,sectors=7: bytes(d[pn*4096:pn*4096+sectors*512])):
                    alloc=discover_allocation(data,rows,claims=set(live),expected_free=free)
                    self.assertEqual(alloc.free_pages,free)
                    self.assertEqual(alloc.map_pages,anchors)
                    self.assertEqual(alloc.stride,stride)
                    self.assertEqual(alloc.offset,offset)
                    self.assertEqual(alloc.base_delta,delta)
                    self.assertEqual(alloc.lsb_first,lsb)
                    for k,plane in enumerate(regional_planes(data,alloc)[1:5],1):
                        self.assertEqual(plane,{pn for pn,v in live.items() if v<k})

    def test_regional_map_rejects_overlap_or_missing_coverage(self):
        for free,live,kwargs in (({2},{2:1},{}),({1},{},{}),({50},{},{}),
                                 (set(),{2:300},{}),(set(),{},{"stride":24,"first":3})):
            with self.assertRaises(WriterError):regional_maps(50,free,live,**kwargs)


if __name__=="__main__":
    unittest.main()
