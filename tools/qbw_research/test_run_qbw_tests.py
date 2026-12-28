"""Deterministic runner checks. These mocks never start nested suites."""
from contextlib import redirect_stderr, redirect_stdout
import io
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

import run_qbw_tests as runner


class RunnerTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.args = []
        for option, files in runner.REQUIRED.items():
            directory = self.root / option
            self.args.extend(["--" + option, str(directory)])
            for item in files:
                path = directory / item
                path.parent.mkdir(parents=True, exist_ok=True)
                path.touch()
        self.out = io.StringIO()
        self.err = io.StringIO()

    def invoke(self, args=None):
        with redirect_stdout(self.out), redirect_stderr(self.err):
            return runner.main(self.args if args is None else args)

    @staticmethod
    def success(cmd, **kwargs):
        if "pytest" in cmd:
            option = next(arg for arg in cmd if arg.startswith("--junitxml="))
            Path(option.split("=", 1)[1]).write_text(
                "<testsuites><testsuite><testcase/><testcase/></testsuite></testsuites>")
        return subprocess.CompletedProcess(cmd, 0, "", "Ran 1 test in 0.1s\n\nOK\n")

    @patch.object(runner.subprocess, "run")
    def test_four_suites_isolated_from_shell(self, run):
        run.side_effect = self.success
        with patch.dict(os.environ, PYTHONPATH="unwanted", PYTEST_ADDOPTS="-k nothing"):
            self.assertEqual(self.invoke(), 0)
        self.assertIn("Passed 6 tests across 4 suites", self.out.getvalue())
        self.assertEqual([c.kwargs["cwd"].name for c in run.call_args_list],
                         ["generator", "tools", "research", "bridge"])
        for call in run.call_args_list:
            env = call.kwargs["env"]
            self.assertEqual(env["QBW_DECODER_DIR"], str(self.root / "tools" / "decoder"))
            self.assertEqual(env["PYTEST_ADDOPTS"], "")
            self.assertNotIn("unwanted", env["PYTHONPATH"])

    @patch.object(runner.subprocess, "run")
    def test_prerequisites_reported_together(self, run):
        for path in ("tools/decoder/discovery11.py", "generator/qbsynth/qbw/discovery_writer.py",
                     "research/verified_export.py", "bridge/test_bridge.py"):
            (self.root / path).unlink()
        with patch.object(runner.importlib.util, "find_spec", return_value=None):
            self.assertEqual(self.invoke(), 2)
        for problem in ("pytest", "discovery11", "discovery_writer", "verified_export", "test_bridge"):
            self.assertIn(problem, self.err.getvalue())
        run.assert_not_called()

    @patch.object(runner.subprocess, "run")
    def test_bridge_exclusion_must_be_explicit(self, run):
        run.side_effect = self.success
        with self.assertRaises(SystemExit):
            self.invoke(self.args[:-2])
        self.assertEqual(self.invoke(self.args[:-2] + ["--without-bridge"]), 0)
        self.assertEqual(run.call_count, 3)
        self.assertIn("Bridge omitted", self.out.getvalue())

    @patch.object(runner.subprocess, "run")
    def test_unittest_failure_skip_empty_or_missing_summary(self, run):
        for status, output in ((1, "Ran 1 test in 1s\nFAILED (failures=1)"),
                               (0, "Ran 5 tests in 1s\nOK (skipped=1)"),
                               (0, "Ran 0 tests in 1s\nOK"), (0, "")):
            with self.subTest(output=output):
                run.reset_mock()
                run.side_effect = lambda cmd, **kw: (
                    subprocess.CompletedProcess(cmd, status, "", output)
                    if kw["cwd"].name == "tools" else self.success(cmd, **kw))
                self.assertEqual(self.invoke(), 1)
                self.assertEqual(run.call_count, 4)
                self.assertIn("decoder", self.err.getvalue())

    def test_pytest_skip_empty_or_missing_report(self):
        for xml in (None, "<testsuite/>", "<testsuite><testcase><skipped/></testcase></testsuite>"):
            def fake(cmd, **kwargs):
                if kwargs["cwd"].name != "generator":
                    return self.success(cmd, **kwargs)
                if xml:
                    opt = next(arg for arg in cmd if arg.startswith("--junitxml="))
                    Path(opt.split("=", 1)[1]).write_text(xml)
                return subprocess.CompletedProcess(cmd, 0, "", "")
            with self.subTest(xml=xml), patch.object(runner.subprocess, "run", side_effect=fake):
                self.assertEqual(self.invoke(), 1)
                self.assertIn("generator", self.err.getvalue())
