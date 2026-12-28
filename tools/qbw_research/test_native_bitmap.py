import struct,random,unittest
from native_bitmap import Bitmap,BitmapError,decode_bitmap,encode_bitmap,decode_bitmap_prefix

class BitmapTests(unittest.TestCase):
    def test_known_synthetic_runs(self):
        # Independent constructed masks: word0 bit 7, skip two words,
        # word3 bit1/31, two trailing zero words.
        raw=struct.pack("<6I",192,1,1<<7,(2<<7)|1,(1<<1)|(1<<31),2<<7)
        self.assertEqual(decode_bitmap(raw),Bitmap(192,frozenset({7,97,127})))
    def test_prefix(self):
        bitmap=Bitmap(64,frozenset({1,34}))
        b=encode_bitmap(bitmap)
        self.assertEqual(decode_bitmap_prefix(b+b"unrelated"),(bitmap,len(b)))
        with self.assertRaises(BitmapError):decode_bitmap_prefix(b[:-1])
    def test_empty(self):
        self.assertEqual(decode_bitmap(bytes(4)),Bitmap(0,frozenset()))
        self.assertEqual(decode_bitmap(encode_bitmap(Bitmap(257,frozenset()))),Bitmap(257,frozenset()))
    def test_random_roundtrip(self):
        rng=random.Random(123456)
        for cap in (1,31,32,33,99,4096,10000):
            for n in (0,1,cap//2):
                bitmap=Bitmap(cap,frozenset(rng.sample(range(cap),min(n,cap))))
                self.assertEqual(decode_bitmap(encode_bitmap(bitmap)),bitmap)
    def test_dense_run_and_literals(self):
        # 1 clear word, one literal, a repeated set run of two words,
        # one literal and a trailing clear word. Independent byte oracle.
        raw=struct.pack("<6I",192,129,1, (2<<7)|64|1,2,128)
        pages=frozenset({32,129})|frozenset(range(64,128))
        self.assertEqual(decode_bitmap(raw),Bitmap(192,pages))
        with self.assertRaises(BitmapError):
            decode_bitmap(raw,max_set_bits=64)
    def test_long_literal_sequence(self):
        b=Bitmap(32*300,frozenset(i*32 for i in range(300)))
        self.assertEqual(decode_bitmap(encode_bitmap(b)),b)
    def test_reject_invalid(self):
        for raw in (b"",b"\0"*5,struct.pack("<I",1),struct.pack("<2I",32,0),
                    struct.pack("<2I",32,1),struct.pack("<2I",32,256),
                    struct.pack("<3I",1,1,2),struct.pack("<3I",32,128,128),
                    struct.pack("<I",0xffffffff)):
            with self.subTest(raw=raw),self.assertRaises(BitmapError):decode_bitmap(raw)
    def test_encode_reject_invalid(self):
        for b in (Bitmap(1,frozenset({1})),Bitmap(-1,frozenset()),Bitmap(32,frozenset({-1}))):
            with self.assertRaises(BitmapError):encode_bitmap(b)
