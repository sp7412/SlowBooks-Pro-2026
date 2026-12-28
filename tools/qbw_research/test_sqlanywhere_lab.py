"""Simulated utility calls only. Never invoke a real installed database."""
from contextlib import redirect_stdout
import hashlib
import io
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

import sqlanywhere_lab as lab


class EngineLabTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        for name in ("dbinit", "dbvalid", "dbeng11"):
            tool = self.root / (name + (".exe" if os.name == "nt" else ""))
            tool.touch(mode=0o700)
        self.source = self.root / "private fixture.qbw"
        self.source.write_bytes(bytes(4096))
        run = patch.object(subprocess, "run", side_effect=self.simulate)
        self.run = run.start()
        self.addCleanup(run.stop)

    def simulate(self, args, **kwargs):
        self.assertEqual(args[1:], ["@QBW_LAB_OPTIONS"])
        self.assertEqual(Path(args[0]).parent, self.root)
        self.assertEqual(kwargs["stdin"], subprocess.DEVNULL)
        self.assertEqual(kwargs["stderr"], subprocess.DEVNULL)
        self.assertEqual(kwargs["stdout"], subprocess.DEVNULL)
        self.assertNotIn("SQLCONNECT", kwargs["env"])
        if Path(args[0]).stem == "dbinit":
            (kwargs["cwd"] / "control.db").write_bytes(bytes(8192))
        return subprocess.CompletedProcess(args, 0)

    def test_disposable_control(self):
        with patch.dict(os.environ, SQLCONNECT="unexpected"):
            result = lab.probe(self.root)
        self.assertEqual(result["mode"], "engine-created-control")
        self.assertEqual(result["geometry"]["pages_4k"], 2)
        self.assertFalse(result["desktop_compatibility_verified"])
        self.assertFalse(result["utility_warnings_reviewed"])
        self.assertEqual(self.run.call_count, 3)
        init, default, pages = [call.kwargs["env"]["QBW_LAB_OPTIONS"]
                                for call in self.run.call_args_list]
        self.assertIn("-s -t control.log", init)
        self.assertIn("START=dbeng11 -r -xd", default)
        self.assertIn("control.db", default)
        self.assertNotIn('" -d', default)
        self.assertTrue(pages.endswith('" -d'))
        self.assertNotEqual(default.split("ENG=")[1].split(";")[0],
                            pages.split("ENG=")[1].split(";")[0])
        self.assertFalse(self.run.call_args.kwargs["cwd"].exists())

    def test_candidate_is_separate(self):
        secret = "exampleOnly"
        result = lab.probe(self.root, self.source, uid="lab", password=secret)
        self.assertEqual(result["mode"], "synthetic-candidate-copy")
        self.assertNotIn(secret, json.dumps(result))
        self.assertEqual(self.run.call_count, 2)
        for call in self.run.call_args_list:
            self.assertNotIn(secret, str(call.args))
            config = call.kwargs["env"]["QBW_LAB_OPTIONS"]
            self.assertIn("candidate.qbw", config)
            self.assertNotIn(str(self.source), config)
            self.assertFalse(call.kwargs["cwd"].exists())

    def test_candidate_pinned_to_writer_digest(self):
        digest = hashlib.sha256(self.source.read_bytes()).hexdigest()
        for wrong in ("", "0" * 64, digest.upper()):
            with self.subTest(wrong=wrong), self.assertRaisesRegex(lab.LabError, "digest"):
                lab.probe(self.root, self.source, uid="lab", password="example", sha256=wrong)
        with self.assertRaisesRegex(lab.LabError, "requires a candidate"):
            lab.probe(self.root, sha256=digest)
        self.run.assert_not_called()
        report = lab.probe(self.root, self.source, uid="lab", password="example", sha256=digest)
        self.assertTrue(report["expected_digest_checked"])
        self.assertEqual(report["candidate_sha256"], digest)

    def test_identical_replacement_refused(self):
        def replace(args, **kwargs):
            work = kwargs["cwd"] / "candidate.qbw"
            other = kwargs["cwd"] / "other.qbw"
            other.write_bytes(work.read_bytes())
            other.replace(work)
            return subprocess.CompletedProcess(args, 0)

        self.run.side_effect = replace
        with self.assertRaisesRegex(lab.LabError, "changed"):
            lab.probe(self.root, self.source, uid="lab", password="example")
        self.assertEqual(self.run.call_count, 1)

    def test_bad_credentials_rejected_before_execution(self):
        for value in ("", None, "test;DBF=other", 'user" -d', "test\n", "@file"):
            with self.subTest(value=value), self.assertRaises(lab.LabError):
                lab.probe(self.root, self.source, uid="lab", password=value)
        self.run.assert_not_called()

    def test_failed_init_no_validation_or_leak(self):
        for failure in (subprocess.TimeoutExpired("private", 5), OSError("private"),
                        subprocess.CompletedProcess([], 1), subprocess.CompletedProcess([], 0)):
            self.run.side_effect = [failure]
            output = io.StringIO()
            with redirect_stdout(output):
                self.assertEqual(lab.main(["--bin-dir", str(self.root)]), 1)
            self.assertNotIn("private", output.getvalue())
            self.assertFalse(json.loads(output.getvalue())["postable"])

    def test_failed_second_pass_rejected(self):
        self.run.side_effect = [subprocess.CompletedProcess([], c) for c in (0, 1)]
        with self.assertRaisesRegex(lab.LabError, "ownership"):
            lab.probe(self.root, self.source, uid="lab", password="example")

    def test_changed_copy_rejected_without_changing_source(self):
        def mutate(args, **kwargs):
            (kwargs["cwd"] / "candidate.qbw").write_bytes(b"unexpected change")
            return subprocess.CompletedProcess(args, 0)
        self.run.side_effect = mutate
        with self.assertRaisesRegex(lab.LabError, "changed"):
            lab.probe(self.root, self.source, uid="lab", password="example")
        self.assertEqual(self.source.read_bytes(), bytes(4096))
        self.assertEqual(self.run.call_count, 1)

    def test_unsupported_geometry_refused(self):
        self.source.write_bytes(bytes(4097))
        with self.assertRaisesRegex(lab.LabError, "4096"):
            lab.probe(self.root, self.source, uid="lab", password="example")
        self.run.assert_not_called()

    def test_missing_installation(self):
        missing = self.root / "empty"
        missing.mkdir()
        with self.assertRaisesRegex(lab.LabError, "dbeng11"):
            lab.probe(missing)
        self.run.assert_not_called()
