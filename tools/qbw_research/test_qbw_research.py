import json
import tempfile
import unittest
from pathlib import Path
from qbw_research import classify, inspect, PAGE, MARK

class ResearchTests(unittest.TestCase):
    def test_header(self):
        head = bytearray(PAGE)
        head[0x2c4:0x2c4+len(MARK)] = MARK
        self.assertEqual(classify(head, PAGE), "unverified-sql-anywhere-fingerprint")
        data = json.dumps({"format":"qbsynth-qbw","version":1,"pages":1,"key_seed":2}).encode()
        head[0x400:0x400+len(data)] = data
        self.assertEqual(classify(head, PAGE), "synthetic-v1")
        self.assertEqual(classify(head, PAGE*2), "invalid-synthetic-header")
        self.assertEqual(classify(head, PAGE-1), "invalid-size")
    def test_source_unchanged_and_refusal(self):
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp)/"input.qbw"
            source.write_bytes(bytes(PAGE))
            self.assertEqual(inspect(source)["format"], "unknown")
            with self.assertRaises(ValueError):
                inspect(source, source)
            self.assertEqual(source.read_bytes(), bytes(PAGE))

    def test_late_destination_never_replaced(self):
        import os
        from unittest.mock import patch
        from qbw_research import publish_copy

        with tempfile.TemporaryDirectory() as tmp:
            result = Path(tmp) / "source.qbw"
            dest = Path(tmp) / "dest.qbw"
            result.write_bytes(b"verified")
            link = os.link

            def concurrent(source, target):
                dest.write_bytes(b"existing")
                link(source, target)

            with patch("qbw_research.os.link", side_effect=concurrent), self.assertRaises(FileExistsError):
                publish_copy(result, dest)
            self.assertEqual(dest.read_bytes(), b"existing")
            self.assertEqual(set(Path(tmp).iterdir()), {result, dest})
