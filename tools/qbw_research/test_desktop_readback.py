"""No Windows installation needed. Never use real books."""

import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import desktop_readback as d
import quickbooks_validation as q
from test_quickbooks_validation import response


class ReadbackTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.a, self.b = [Path(temp.name, v + ".qbw") for v in "ab"]
        self.a.write_bytes(b"original")
        self.b.write_bytes(b"copy")
        self.enterContext(patch.dict("os.environ", SLOWBOOKS_QBW_PREVIEW="1"))

    def test_type_and_boundaries(self):
        values = [False, True, None, 1, 0, "", b"", b"1", "1", "1.00", 1.0, -0.0, 0.0]
        self.assertEqual(len(set(map(d._value, values))), len(values))
        self.assertNotEqual(d._pack(["A", "B\0C"]), d._pack(["A\0B", "C"]))
        with self.assertRaises(q.ValidationError):
            d._value(object())

    @staticmethod
    def load(db, source, root, sign):
        d._add(db, "row", 1, [b"secret", b"second"], sign)
        return dict(tables=1, rows=2, cells=2, posting_lines=2)

    def test_multiset(self):
        def load(db, source, root, sign):
            self.load(db, source, root, sign)
            d._add(db, "row", 1, [b"secret"] if sign > 0 else [b"second"], sign)
            d._add(db, "schema", sign, ["private"], sign)
            d._add(db, "journal", 0, ["a", "b"] if sign > 0 else ["b", "a"], sign)
            return {}

        with patch.object(d, "_load", load):
            report = d.compare(self.a, self.b)
        self.assertFalse(report["matching"])
        delta = report["differences"]
        self.assertEqual(delta["row"], dict(affected_tables=1, missing=1, additional=1))
        self.assertEqual(delta["schema"]["affected_tables"], 2)
        self.assertEqual(delta["journal"], dict(missing=0, additional=0))
        for label in ["secret", "private", str(self.a)]:
            self.assertNotIn(label, json.dumps(report))

    def test_source_changes_and_alias(self):
        with self.assertRaises(q.ValidationError):
            d.compare(self.a, self.a)

        def load(db, source, root, sign):
            if sign < 0:
                self.a.write_bytes(b"changed")
            return {}

        with patch.object(d, "_load", load), self.assertRaises(q.ValidationError):
            d.compare(self.a, self.b)

    def test_reopen(self):
        with patch("sdk_export._local"), patch(
            "sdk_export._closed"
        ) as closed, patch.object(d, "_load", self.load), patch.object(
            q,
            "_query",
            return_value=q._parse(
                response(), q._scope("2024-01-01", "2024-12-31", "Accrual")
            ),
        ):

            def trial(path, role):
                return q.capture(
                    path,
                    role,
                    "2024-01-01",
                    "2024-12-31",
                    "Accrual",
                    native_reopen=True,
                    confirm=lambda _: next(answers),
                )

            answers = iter(["CLEAN", "CLEAN", "CLOSED"] * 3)
            a, b = trial(self.a, "reference"), trial(self.b, "candidate")
            self.assertEqual(closed.call_count, 6)
            self.assertTrue(q.compare(self.a, self.b, a, b)["closed_readback_checked"])
            b["closed_readback"]["differences"]["party"]["missing"] = 1
            with self.assertRaises(q.ValidationError):
                q.compare(self.a, self.b, a, b)
            with patch.object(
                d, "compare", return_value={"matching": False}
            ), self.assertRaises(q.ValidationError):
                trial(self.a, "reference")
