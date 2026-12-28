import datetime,struct,unittest
from decimal import Decimal
from native_replay import capture,encode_row,numeric_bytes,inverse_sector7,apply_fill,text_bytes,ReplayError,reencode_head,reencode_page,rotate_right
import rowpage11 as rp
import fill11

def col(n,d,w,nullable=False):return dict(name=n,domain=d,width=w,nullable=nullable)
def row(body,flags=0):return struct.pack("<HB",len(body)+3,flags)+body

class ReplayTests(unittest.TestCase):
    def test_cp1252_roundtrip_all_bytes(self):
        import schema11
        raw=bytes(range(256))
        self.assertEqual(text_bytes(schema11.decode_text(raw)),raw)
    def test_numeric_preserves_control_and_zero(self):
        self.assertEqual(numeric_bytes(Decimal("1.20"),2,63),b"\x02\x3f\x14\x01")
        self.assertEqual(numeric_bytes(Decimal(0),0,129),b"\x00\x81")
        with self.assertRaises(ReplayError):numeric_bytes("1.234",1,63)
    def test_layout_flexible_text_extra_and_null(self):
        cols=[col("a",8,128),col("b",2,4,True),col("c",3,8)]
        raw=row(b"\x0a\x00\xff\x00\x03abc\x02\x3f\x14\x01",64)
        val,lay=capture(raw,cols)
        self.assertEqual(val,{"a":"abc","b":None,"c":Decimal("1.20")})
        self.assertEqual(encode_row(val,lay),raw)
    def test_short_long_descriptor_replay(self):
        cols=[col("a",11,128),col("b",21,4)]
        raw=row(b"\x80"+struct.pack("<BIIHH",0,20,7,0,1)+struct.pack("<I",42))
        val,lay=capture(raw,cols)
        self.assertEqual(encode_row(dict(a=b"x"*20,b=42),lay),raw)
    def test_sector7_inverse(self):
        raw=bytes(i%251 for i in range(4096))
        for r7 in (0,32,100,296,496):
            if (496-r7)%512>480:continue
            plain=raw[3584:4080]
            lp=raw[:3584]+rp._place7(plain,raw,r7)+raw[4080:]
            self.assertEqual(inverse_sector7(lp,r7),plain)
    def test_unknown_head_rotations_are_proved_against_source(self):
        from native_row_writer import encode_row_page,encode_row
        raw=encode_row_page(9,243,[encode_row({"name":"record"},[col("name",7,20)])])
        rotations=[123,121,375,119,111,109,107]
        head=b"".join(rotate_right(raw[i*512:(i+1)*512],r) for i,r in enumerate(rotations))
        source=head+raw[3584:]
        self.assertEqual(reencode_head(raw,source,9),head)
        changed=bytearray(raw);changed[1800]=99
        with self.assertRaises(ReplayError):reencode_head(bytes(changed),source,9)
    def test_sector7_replay_uses_evidenced_parity_orientation(self):
        from native_row_writer import encode_row_page,encode_row
        raw=encode_row_page(9,243,[encode_row({"name":"record"},[col("name",7,20)])])
        rotations=[140,138,394,136,136,134,134]
        head=b"".join(rotate_right(raw[i*512:(i+1)*512],r) for i,r in enumerate(rotations))
        # Other phase and offset than the former fixed 41/297 rule.
        r7=(140-2*((7+1)//2)+256)%512
        crow=bytes((i%17 for i in range(496)))
        plain=inverse_sector7(raw,r7)
        source=head+bytes((x+97*y)&255 for x,y in zip(plain,crow,strict=True))+raw[4080:]
        self.assertEqual(reencode_page(raw,source,9,{r7:crow}),source)
    def test_fill_rejects_missing_step(self):
        with self.assertRaises(ReplayError):apply_fill(bytes(8192),13,{})
    def test_fill_inverse(self):
        data=bytes(i%251 for i in range(3*4096));steps={i:i*3 for i in range(1,7)}
        self.assertEqual(fill11.decode(apply_fill(data,13,steps),13,steps),data)

if __name__=="__main__":unittest.main()
