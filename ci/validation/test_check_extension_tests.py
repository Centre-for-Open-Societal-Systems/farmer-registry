"""Tests for the extension test runner's skip and cleanup decisions."""
from contextlib import redirect_stderr, redirect_stdout
import io
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch
import xml.etree.ElementTree as ET

import check_extension_tests as runner


def report(path: Path, cases: list[tuple[str, str]] = (), tests: int = 1) -> None:
    suite = ET.Element("testsuite", tests=str(tests))
    for nodeid, reason in cases:
        module, name = nodeid.split("::", 1)
        case = ET.SubElement(suite, "testcase", classname=module, name=name)
        ET.SubElement(case, "skipped", message=reason)
    ET.ElementTree(suite).write(path, encoding="utf-8")


def host_reports(args: list[str]) -> Path:
    mount = next(item for item in args if ":/reports" in item)
    return Path(mount.split(":/reports", 1)[0])


class ExtensionTestRunnerTests(unittest.TestCase):
    def test_zero_database_tests_is_detected(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "empty.xml"
            report(path, tests=0)
            with self.assertRaisesRegex(RuntimeError, "No database tests ran"):
                runner.check_database_report(path, "test_native.py")

    def test_database_skip_is_a_failure(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "skipped.xml"
            report(path, [("test_native::test_postgres", "Requires isolated PostgreSQL")])
            with patch("builtins.print"):
                with self.assertRaisesRegex(RuntimeError, "Database tests skipped"):
                    runner.check_database_report(path, "test_native.py")

    def test_suite_skip_exceptions_are_allowed_but_unlisted_skips_fail(self):
        cases = [(nodeid, "other CI step") for nodeid in runner.EXPECTED_SKIPS]
        cases.append(("test_partner_message_coordinates_native::test_native", "Requires isolated PostgreSQL"))
        with patch("builtins.print"):
            runner.check_suite_skips(cases, {"test_partner_message_coordinates_native"})
        with self.assertRaisesRegex(RuntimeError, "Unexpected skip"):
            runner.check_suite_skips([("test_unexpected::test_case", "missing dependency")], set())

    def test_stale_exception_fails(self):
        with patch.object(runner, "EXPECTED_SKIPS", {"test_old::test_case": "Old CI step"}):
            with self.assertRaisesRegex(RuntimeError, "no longer skipped"):
                runner.check_suite_skips([], set())

    def test_no_database_test_files_fails_before_docker(self):
        docker = unittest.mock.Mock()
        with patch.object(runner, "database_test_files", return_value=[]):
            with self.assertRaisesRegex(RuntimeError, "No Farmer extension tests"):
                runner.run("image", docker)
        docker.assert_not_called()

    def test_database_failure_cleans_up_and_redacts_password(self):
        calls = []
        password = ""

        def fake_docker(args, *, env=None, timeout=runner.TIMEOUT):
            nonlocal password
            calls.append(args)
            if env and "POSTGRES_PASSWORD" in env:
                password = env["POSTGRES_PASSWORD"]
            if args[0] == "run" and "suite.xml" in " ".join(args):
                suite = host_reports(args) / "suite.xml"
                report(suite, [(nodeid, step) for nodeid, step in runner.EXPECTED_SKIPS.items()])
                return SimpleNamespace(returncode=0, stdout="", stderr="")
            if args[0] == "exec" and "CREATE DATABASE" in args:
                return SimpleNamespace(returncode=0, stdout="", stderr="")
            if args[0] == "exec" and "SELECT 1" in args:
                return SimpleNamespace(returncode=0, stdout="1\n", stderr="")
            if args[0] == "run" and "database-0.xml" in " ".join(args):
                report_path = host_reports(args) / "database-0.xml"
                report(report_path)
                return SimpleNamespace(returncode=1, stdout="failure", stderr=env["FARMER_TEST_DATABASE_URL"])
            if args[0] == "run":
                return SimpleNamespace(returncode=0, stdout="container-id", stderr="")
            if args[0] == "logs":
                return SimpleNamespace(returncode=0, stdout=f"postgres log {password}", stderr="")
            return SimpleNamespace(returncode=0, stdout="", stderr="")

        with tempfile.TemporaryDirectory() as directory:
            test_file = Path(directory) / "test_native.py"
            test_file.write_text("", encoding="utf-8")
            with patch.object(runner, "database_test_files", return_value=[test_file]), \
                 patch.object(runner, "ROOT", Path(directory)):
                stdout, stderr = io.StringIO(), io.StringIO()
                with redirect_stdout(stdout), redirect_stderr(stderr):
                    with self.assertRaisesRegex(RuntimeError, "database tests"):
                        runner.run("image", fake_docker)
        self.assertTrue(any(call[0:2] == ["rm", "--force"] for call in calls))
        self.assertTrue(any(call[0:2] == ["network", "rm"] for call in calls))
        self.assertTrue(password)
        self.assertNotIn(password, stdout.getvalue() + stderr.getvalue())
        self.assertNotIn("postgresql+asyncpg://postgres:", stderr.getvalue())


if __name__ == "__main__":
    unittest.main()
