"""Tests for the extension test runner's JUnit, skip, and cleanup decisions."""
from contextlib import redirect_stderr, redirect_stdout
import io
from pathlib import Path
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch
import xml.etree.ElementTree as ET

import yaml

import check_extension_tests as runner


def write_report(path: Path, cases: list[tuple[str, str]] = (), tests: int = 1) -> None:
    suite = ET.Element("testsuite", tests=str(tests))
    for nodeid, reason in cases:
        module, name = nodeid.split("::", 1) if "::" in nodeid else ("", nodeid)
        case = ET.SubElement(suite, "testcase", classname=module, name=name)
        ET.SubElement(case, "skipped", message=reason)
    ET.ElementTree(suite).write(path, encoding="utf-8")


def host_reports(args: list[str]) -> Path:
    mount = next(item for item in args if ":/reports" in item)
    return Path(mount.split(":/reports", 1)[0])


class ExtensionTestRunnerTests(unittest.TestCase):
    def test_parser_matches_pytest_842_junit_for_real_skip_shapes(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            # As in the repository: pytest's root folder is one level above the extension.
            (root / "pytest.ini").write_text("[pytest]\n", encoding="utf-8")
            test_dir = root / "farmer-extension" / "tests"
            test_dir.mkdir(parents=True)
            samples = {
                "test_awe_process_settings.py": 'import pytest\npytest.skip("no platform packages", allow_module_level=True)\n',
                "test_dci_photo_search.py": 'import pytest\npytest.skip("no partner package", allow_module_level=True)\n',
                "test_farmer_notice_publish.py": (
                    'import pytest\n@pytest.mark.skip(reason="no worker package")\n'
                    'def test_the_platform_s_publish_job_completes_for_a_held_and_a_sent_notice(): pass\n'),
                "test_single_skip.py": 'import pytest\n@pytest.mark.skip(reason="single")\ndef test_skipped(): pass\n',
                "test_param_empty.py": (
                    'import pytest\n@pytest.mark.parametrize("value", [1], ids=[""])\n'
                    '@pytest.mark.skip(reason="param")\ndef test_skipped(value): pass\n'),
                "test_unittest_skip.py": (
                    'import unittest\n@unittest.skip("class")\nclass TestSkipped(unittest.TestCase):\n'
                    '    def test_method(self): pass\n'),
            }
            for name, source in samples.items():
                (test_dir / name).write_text(source, encoding="utf-8")
            report = root / "pytest.xml"
            result = subprocess.run(
                [sys.executable, "-m", "pytest", "-q", "--junitxml", str(report),
                 *[f"tests/{name}" for name in samples]],
                cwd=test_dir.parent, capture_output=True, text=True, check=False,
            )
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            cases = runner.skipped_cases(report)
            self.assertEqual(
                {nodeid for nodeid, _ in cases},
                {
                    "test_awe_process_settings", "test_dci_photo_search",
                    "test_farmer_notice_publish::test_the_platform_s_publish_job_completes_for_a_held_and_a_sent_notice",
                    "test_single_skip::test_skipped", "test_param_empty::test_skipped[]",
                    "test_unittest_skip.TestSkipped::test_method",
                },
            )
            self.assertTrue(all(reason for _, reason in cases))

    def test_suite_skip_exceptions_are_allowed_but_unlisted_skips_fail(self):
        cases = [(nodeid, "other CI step") for nodeid in runner.EXPECTED_SKIPS]
        cases.append(("test_partner_message_coordinates_native.NativeTests::test_native", "Requires isolated PostgreSQL"))
        with patch("builtins.print"):
            runner.check_suite_skips(cases, {"test_partner_message_coordinates_native"})
            with self.assertRaisesRegex(RuntimeError, "Unexpected skip"):
                runner.check_suite_skips([("test_unexpected::test_case", "missing dependency")], set())

    def test_stale_exception_fails(self):
        with patch.object(runner, "EXPECTED_SKIPS", {"test_old::test_case": "Old CI step"}):
            with self.assertRaisesRegex(RuntimeError, "no longer skipped"):
                runner.check_suite_skips([], set())

    def test_every_exception_step_name_exists_in_checks_workflow(self):
        workflow = Path(__file__).resolve().parents[2] / ".github" / "workflows" / "checks.yml"
        config = yaml.safe_load(workflow.read_text(encoding="utf-8"))
        step_names = {step.get("name") for step in config["jobs"]["contracts"]["steps"]}
        self.assertTrue(set(runner.EXPECTED_SKIPS.values()) <= step_names)

    def test_no_database_test_files_fails_before_docker(self):
        docker = unittest.mock.Mock()
        with patch.object(runner, "database_test_files", return_value=[]):
            with self.assertRaisesRegex(RuntimeError, "No Farmer extension tests"):
                runner.run("image", docker)
        docker.assert_not_called()

    def test_first_suite_timeout_cleans_up_its_labeled_container(self):
        calls = []

        def fake_docker(args, *, env=None, timeout=runner.TIMEOUT):
            calls.append(args)
            if args[0] == "run":
                self.assertIn("--label", args)
                raise subprocess.TimeoutExpired(["docker", *args], timeout)
            if args[0] == "ps":
                return SimpleNamespace(returncode=0, stdout="suite-id\n", stderr="")
            return SimpleNamespace(returncode=0, stdout="", stderr="")

        with patch.object(runner, "database_test_files", return_value=[Path("test_native.py")]):
            with self.assertRaises(subprocess.TimeoutExpired):
                runner.run("image", fake_docker)
        self.assertIn(["rm", "--force", "suite-id"], calls)
        self.assertFalse(any(call[:2] == ["network", "rm"] for call in calls))

    def test_zero_database_tests_and_database_skip_fail(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "empty.xml"
            write_report(path, tests=0)
            with self.assertRaisesRegex(RuntimeError, "No tests ran"):
                runner.main([str(path)])
            write_report(path, [("test_native::test_postgres", "Requires isolated PostgreSQL")])
            with patch("builtins.print"):
                with self.assertRaisesRegex(RuntimeError, "Tests skipped"):
                    runner.main([str(path)])

    def test_database_timeout_removes_every_owned_container_before_network(self):
        calls = []
        password = ""
        owner = ""

        def fake_docker(args, *, env=None, timeout=runner.TIMEOUT):
            nonlocal password, owner
            calls.append(args)
            if args[0] == "run" and "suite.xml" in " ".join(args):
                owner = next(item.split("=", 1)[1] for item in args if item.startswith("ci.farmer.owner="))
                write_report(host_reports(args) / "suite.xml", list(runner.EXPECTED_SKIPS.items()))
                return SimpleNamespace(returncode=0, stdout="100 passed, 15 skipped", stderr="")
            if env and "POSTGRES_PASSWORD" in env:
                password = env["POSTGRES_PASSWORD"]
                return SimpleNamespace(returncode=0, stdout="container", stderr="")
            if args[0] == "network":
                return SimpleNamespace(returncode=0, stdout="", stderr="")
            if args[0] == "exec" and "SELECT 1" in args:
                return SimpleNamespace(returncode=0, stdout="1\n", stderr="")
            if args[0] == "exec":
                return SimpleNamespace(returncode=0, stdout="", stderr="")
            if args[0] == "run":
                raise subprocess.TimeoutExpired(["docker", *args], timeout)
            if args[0] == "logs":
                return SimpleNamespace(returncode=0, stdout=f"database log {password}", stderr="")
            if args[0] == "ps":
                self.assertEqual(args[-1], f"label=ci.farmer.owner={owner}")
                return SimpleNamespace(returncode=0, stdout="postgres-id\ntest-id\n", stderr="")
            return SimpleNamespace(returncode=0, stdout="", stderr="")

        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "test_native.py"
            path.write_text("", encoding="utf-8")
            with patch.object(runner, "database_test_files", return_value=[path]), \
                 patch.object(runner, "ROOT", Path(directory)):
                stdout, stderr = io.StringIO(), io.StringIO()
                with redirect_stdout(stdout), redirect_stderr(stderr):
                    with self.assertRaises(subprocess.TimeoutExpired):
                        runner.run("image", fake_docker)

        container_runs = [call for call in calls if call[0] == "run"]
        self.assertEqual(len(container_runs), 3)
        for call in container_runs:
            self.assertIn(f"ci.farmer.owner={owner}", call)
        remove_index = next(i for i, call in enumerate(calls) if call[:2] == ["rm", "--force"])
        network_index = next(i for i, call in enumerate(calls) if call[:2] == ["network", "rm"])
        self.assertEqual(calls[remove_index], ["rm", "--force", "postgres-id", "test-id"])
        self.assertLess(remove_index, network_index)
        self.assertNotIn(password, stdout.getvalue() + stderr.getvalue())
        self.assertIn("Farmer extension suite:", stdout.getvalue())


if __name__ == "__main__":
    unittest.main()
