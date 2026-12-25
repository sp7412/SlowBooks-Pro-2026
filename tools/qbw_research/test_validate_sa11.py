"""Offline tests only. No engine, DSN, or customer file is accessed."""
from contextlib import nullcontext, redirect_stderr
import hashlib
import io
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import validate_sa11 as sa


def inventory():
    names = {1: "ISYSIDX", 2: "parent", 3: "children"}
    indexes = {(1, 1): ("system_pk", 1), (2, 1): ("parent_pk", 1),
               (3, 1): ("by_parent", 3), (3, 2): ("parent_fk", 2)}
    catalogs = {name: {} for name in sa._FIELDS}
    for tid in names:
        catalogs["ISYSTABCOL"][tid, 1] = dict(
            table_id=tid, column_id=1, column_name="item_id", domain_id=2, width=4,
            scale=0, nulls="N")
    for (tid, iid), (name, kind) in indexes.items():
        catalogs["ISYSIDX"][tid, iid] = dict(
            table_id=tid, index_id=iid, index_name=name, phys_index_id=iid,
            index_category=kind, unique=1 if kind == 1 else 4)
        catalogs["ISYSPHYSIDX"][tid, iid] = dict(
            table_id=tid, phys_index_id=iid, root=tid * 2 + iid,
            key_value_count=1, depth=1, leaf_page_count=1)
        catalogs["ISYSIDXCOL"][tid, iid, 1] = dict(
            table_id=tid, index_id=iid, sequence=0, column_id=1,
            order="D" if kind == 3 else "A", primary_column_id=1 if kind == 2 else None)
    catalogs["ISYSFKEY"][3, 2] = dict(
        foreign_table_id=3, foreign_index_id=2, primary_table_id=2, primary_index_id=1,
        match_type=1, check_on_commit="N", nulls="Y")
    return SimpleNamespace(
        tables=catalogs, ds=SimpleNamespace(names=names), systems={"ISYSIDX"},
        records={2: [None], 3: [None, None]}, report=dict(
            indexes_verified=True, tables=2, system_tables=1, pages=12, rows=3, columns=3,
            indexes=4, index_columns=4, data_indexes=3, foreign_keys=1))


class FakeSession:
    def __init__(self, path, image):
        self.identity = ["SQL Anywhere", "11.0.1.2250", str(path), "On", "1",
                         "SharedMemory", "FIXED", "4096", "12"]
        self.tables = [("1", "ISYSIDX", "SYS"), ("2", "parent", "lab"), ("3", "children", "lab")]
        self.views = {name: [tuple(None if v is None else str(v) for v in row.values())
                             for row in rows.values()] for name, rows in image.tables.items()}
        self.sql = []
        self.counts = {'"lab"."parent"': "1", '"lab"."children"': "2"}
        self.fail_at = None

    def run(self, sql, width=0, count=0):
        self.sql.append(sql)
        if self.fail_at and self.fail_at in sql:
            raise RuntimeError("sensitive diagnostic")
        if sql == sa._IDENTITY:
            return [tuple(self.identity)]
        if sql == sa._BASE:
            return self.tables[::-1]
        if sql.startswith("SELECT COUNT(*) FROM "):
            return [(self.counts[sql.split()[-1]],)]
        if sql.startswith("SELECT s."):
            return self.views["I" + sql.split(" FROM SYS.")[1].split()[0]][::-1]
        if sql.startswith("VALIDATE "):
            return []
        raise AssertionError("unexpected SQL")


class ValidationTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.file = Path(folder.name).resolve() / "private.qbw"
        self.file.write_bytes(bytes(12 * 4096))
        self.digest = hashlib.sha256(self.file.read_bytes()).hexdigest()
        self.image = inventory()
        self.session = FakeSession(self.file, self.image)
        self.inspector = self._mock("_inspect", self.image)
        self.connection = self._mock("_connect", nullcontext(self.session))

    def _mock(self, name, value):
        mock = patch.object(sa, name, return_value=value)
        self.addCleanup(mock.stop)
        return mock.start()

    def check(self):
        return sa.validate(self.file, "LocalTest", self.digest)

    def test_exact_coverage(self):
        report = self.check()
        self.assertEqual(report, dict(
            sa11_validation_passed=True, quickbooks_verified=False, sha256=self.digest,
            engine_version="11.0.1.2250", tables_validated=3, data_tables=2,
            rows_counted=3, indexes_validated=4))
        self.assertEqual(self.session.sql.count(sa._IDENTITY), 2)
        calls = [s for s in self.session.sql if s.startswith("VALIDATE ")]
        self.assertCountEqual(calls, [
            "VALIDATE DATABASE", 'VALIDATE TABLE "SYS"."ISYSIDX"',
            'VALIDATE TABLE "lab"."parent"', 'VALIDATE TABLE "lab"."children"',
            'VALIDATE PRIMARY KEY ON "SYS"."ISYSIDX"', 'VALIDATE PRIMARY KEY ON "lab"."parent"',
            'VALIDATE INDEX "by_parent" ON "lab"."children"',
            'VALIDATE FOREIGN KEY "parent_fk" ON "lab"."children"'])
        self.assertNotIn("WITH EXPRESS", " ".join(calls))

    def test_unsafe_or_unverified_input_never_connects(self):
        for alias, digest in [("A;B", self.digest), ("A=B", self.digest), ("", self.digest),
                              ("LocalTest", "a"*64), ("LocalTest", "")]:
            with self.subTest(alias=alias), self.assertRaises(sa.ValidationError):
                sa.validate(self.file, alias, digest)
        for field in ("indexes_verified", "tables", "data_indexes", "indexes", "columns",
                      "index_columns", "foreign_keys", "pages"):
            with self.subTest(field=field), patch.dict(self.image.report, {field: 0}), \
                    self.assertRaises(sa.ValidationError):
                self.check()
        self.connection.assert_not_called()

    def test_wrong_engine_file_or_session_never_validates(self):
        for index, bad in enumerate(["Other", "12.0.0.1", str(self.file.with_suffix(".db")),
                                     "Off", "2", "TCPIP", "REMOTE", "2048", "11"]):
            before = self.session.identity[index]
            self.session.identity[index] = bad
            with self.subTest(index=index), self.assertRaises(sa.ValidationError):
                self.check()
            self.session.identity[index] = before
        self.assertEqual(set(self.session.sql), {sa._IDENTITY})

    def test_incomplete_or_mismatched_evidence(self):
        for view in sa._FIELDS:
            original = self.session.views[view]
            for change in (original[:-1], original + original, [("wrong",)] + original[1:]):
                with self.subTest(view=view), patch.dict(self.session.views, {view: change}), \
                        self.assertRaises(sa.ValidationError):
                    self.check()
        self.session.counts['"lab"."children"'] = "1"
        with self.assertRaises(sa.ValidationError):
            self.check()

    def test_ineligible_owner_or_table(self):
        for replacement in [("1", "ISYSIDX", None), ("1", "ISYSIDX", 'X";--'),
                            ("3", "children", "lab"), ("1", "wrong", "SYS")]:
            self.session.tables[0] = replacement
            with self.subTest(replacement=replacement), self.assertRaises(sa.ValidationError):
                self.check()
        self.assertFalse(any(s.startswith("VALIDATE") for s in self.session.sql))

    def test_postcheck_rejects_file_or_version_change(self):
        original = self.session.run

        def changed(sql, *args):
            if sql == sa._IDENTITY and self.session.sql:
                self.session.identity[1] = "11.0.1.2323"
            return original(sql, *args)

        with patch.object(self.session, "run", changed), self.assertRaisesRegex(sa.ValidationError, "engine_changed"):
            self.check()
        with patch.object(sa, "_validate", side_effect=lambda *a: self.file.write_bytes(b"changed")), \
                self.assertRaisesRegex(sa.ValidationError, "candidate_changed"):
            self.check()

    def test_all_validation_failures_are_private(self):
        for stage in ("VALIDATE DATABASE", "VALIDATE TABLE", "VALIDATE PRIMARY",
                      "VALIDATE INDEX", "VALIDATE FOREIGN"):
            self.session.fail_at = stage
            stream = io.StringIO()
            with self.subTest(stage=stage), redirect_stderr(stream):
                self.assertEqual(sa.main([str(self.file), "--dsn", "LocalTest", "--sha256", self.digest]), 1)
            text = stream.getvalue()
            self.assertIn("engine_check_failed", text)
            for private in ("sensitive diagnostic", "private", "LocalTest", "parent_fk"):
                self.assertNotIn(private, text)


class FakeODBC:
    def __init__(self):
        self.fetch = iter([0, 100])
        self.freed = []
        self.disconnected = False

    def SQLAllocHandle(self, kind, parent, out):
        out._obj.value = kind
        return 0

    def SQLFreeHandle(self, kind, handle):
        self.freed.append(kind)
        return 0

    def SQLSetEnvAttr(self, *args):
        return 0

    def SQLConnectW(self, db, *args):
        self.connection_args = args
        return 0

    def SQLDisconnect(self, db):
        self.disconnected = True
        return 0

    def SQLExecDirectW(self, *args):
        return 0

    def SQLNumResultCols(self, stmt, size):
        size._obj.value = 2
        return 0

    def SQLFetch(self, stmt):
        return next(self.fetch)

    def SQLGetData(self, stmt, index, mode, buffer, length, n):
        if index == 1:
            buffer[:4] = "12".encode("utf-16-le")
            n._obj.value = 4
        else:
            n._obj.value = -1
        return 0

    def SQLMoreResults(self, stmt):
        return 100


class ODBCTests(unittest.TestCase):
    def test_dsn_only_nulls_and_cleanup(self):
        api = FakeODBC()
        with patch.object(sa, "_driver", return_value=api), sa._connect("LocalTest") as session:
            self.assertEqual(session.run("SELECT", 2, 1), [("12", None)])
        self.assertEqual(api.connection_args, ("LocalTest", -3, None, 0, None, 0))
        self.assertTrue(api.disconnected)
        self.assertEqual(api.freed, [3, 2, 1])

    def test_reject_warnings_extra_results_and_incomplete_fetch(self):
        for func, result in [("SQLConnectW", 1), ("SQLExecDirectW", 1), ("SQLFetch", 1),
                             ("SQLGetData", 1), ("SQLMoreResults", 0), ("SQLMoreResults", -1),
                             ("SQLFetch", 100), ("SQLFetch", 0), ("SQLDisconnect", 1)]:
            api = FakeODBC()
            with self.subTest(func=func, result=result), patch.object(sa, "_driver", return_value=api), \
                    patch.object(api, func, return_value=result), self.assertRaises(sa.ValidationError):
                with sa._connect("LocalTest") as session:
                    session.run("SELECT", 2, 1)
            self.assertIn(1, api.freed)
            self.assertIn(2, api.freed)


if __name__ == "__main__":
    unittest.main()
