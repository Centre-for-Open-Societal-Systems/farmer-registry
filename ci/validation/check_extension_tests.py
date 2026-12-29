"""Run Farmer extension tests in the built staff API image and owned PostgreSQL."""
from __future__ import annotations

import os
from pathlib import Path
import re
import secrets
import subprocess
import sys
import tempfile
import time
import uuid
import xml.etree.ElementTree as ET

ROOT = Path(__file__).resolve().parents[2]
TESTS = ROOT / "farmer-extension" / "tests"
TIMEOUT = 600
EXPECTED_SKIPS = {
    "test_awe_process_settings": "Platform AWE settings tests",
    "test_dci_photo_search": "Platform AWE settings tests",
    "test_farmer_notice_publish::test_the_platform_s_publish_job_completes_for_a_held_and_a_sent_notice":
        "Platform AWE settings tests",
    **{f"test_partner_signature_http::test_real_http_signature_boundary[{case}]":
       "Real ODK signature client against PM contract simulation"
       for case in ("valid", "wrong-signing-key", "unsigned", "tampered", "wrong-message",
                    "wrong-issuer", "expired", "wrong-partner-key", "pm-unavailable")},
    "test_name_rules::test_javascript_gives_the_same_results[]":
        "Real ODK signature client against PM contract simulation",
    "test_name_rules::test_javascript_gives_the_same_results[u]":
        "Real ODK signature client against PM contract simulation",
    "test_name_rules::test_every_character_agrees_between_python_and_javascript":
        "Real ODK signature client against PM contract simulation",
}


def database_test_files() -> list[Path]:
    """Find tests coupled to the native database fixture, without a maintained file list."""
    found = []
    for path in sorted(TESTS.glob("test_*.py")):
        source = path.read_text(encoding="utf-8")
        if "FARMER_TEST_DATABASE_URL" in source or "NativeDbFixture" in source:
            found.append(path)
    return found


def skipped_cases(report: Path) -> list[tuple[str, str]]:
    root = ET.parse(report).getroot()
    cases = []
    for case in root.iter("testcase"):
        skipped = case.find("skipped")
        if skipped is not None:
            # pytest writes the path from its root folder first: "farmer-extension.tests.test_x".
            classname = case.get("classname", "").split("tests.", 1)[-1]
            name = case.get("name", "")
            # A module that is skipped as a whole has no class name, and its reason only in the text.
            nodeid = f"{classname}::{name}" if classname else name.split("tests.", 1)[-1]
            cases.append((nodeid, (skipped.text if not classname else "") or skipped.get("message", "")))
    return cases


def test_count(report: Path) -> int:
    root = ET.parse(report).getroot()
    suites = [root] if root.tag == "testsuite" else list(root.iter("testsuite"))
    return sum(int(suite.get("tests", "0")) for suite in suites)


def invoke(args: list[str], *, env: dict[str, str] | None = None, timeout: int = TIMEOUT):
    return subprocess.run(["docker", *args], env=env, capture_output=True, text=True,
                          timeout=timeout, check=False)


def output(result, password: str = "") -> str:
    value = (result.stdout or "") + (result.stderr or "")
    return value.replace(password, "[redacted]") if password else value


def check_result(result, label: str, password: str = "") -> None:
    if result.returncode:
        raise RuntimeError(f"{label} failed ({result.returncode}):\n{output(result, password)}")


def check_suite_skips(cases: list[tuple[str, str]], db_stems: set[str]) -> None:
    for nodeid, reason in cases:
        print(f"SKIP {nodeid}: {reason}")
    seen = {nodeid for nodeid, _ in cases}
    unexpected = [nodeid for nodeid in sorted(seen - set(EXPECTED_SKIPS))
                  if re.split(r"::|\.", nodeid)[0] not in db_stems]
    if unexpected:
        raise RuntimeError("Unexpected skip(s) in Farmer extension suite: " + ", ".join(unexpected))
    stale = set(EXPECTED_SKIPS) - seen
    if stale:
        raise RuntimeError("Expected skip(s) no longer skipped; update the exception list: " + ", ".join(sorted(stale)))


def check_no_skips(report: Path, label: str) -> None:
    cases = skipped_cases(report)
    for nodeid, reason in cases:
        print(f"SKIP {nodeid}: {reason}")
    if cases:
        raise RuntimeError(f"Tests skipped in {label}: " + ", ".join(x[0] for x in cases))
    if test_count(report) == 0:
        raise RuntimeError(f"No tests ran in {label}")


def print_pytest_last_line(label: str, result) -> None:
    lines = [line for line in (result.stdout or "").splitlines() if line.strip()]
    print(f"{label}: {lines[-1] if lines else '[pytest produced no stdout]'}")


def cleanup_owned(docker, owner: str, network: str, network_created: bool) -> None:
    try:
        listed = docker(["ps", "--all", "--quiet", "--filter", f"label=ci.farmer.owner={owner}"])
        if listed.returncode:
            print(f"Could not list owned containers: {output(listed)}", file=sys.stderr)
        elif listed.stdout.strip():
            removed = docker(["rm", "--force", *listed.stdout.split()])
            if removed.returncode:
                print(f"Could not remove owned containers: {output(removed)}", file=sys.stderr)
    except Exception as error:
        print(f"Could not remove owned containers: {error}", file=sys.stderr)
    if network_created:
        try:
            removed = docker(["network", "rm", network])
            if removed.returncode:
                print(f"Could not remove owned network {network}: {output(removed)}", file=sys.stderr)
        except Exception as error:
            print(f"Could not remove owned network {network}: {error}", file=sys.stderr)


def run(image: str, docker=invoke) -> None:
    files = database_test_files()
    if not files:
        raise RuntimeError("No Farmer extension tests use FARMER_TEST_DATABASE_URL or NativeDbFixture")
    db_stem = {path.stem for path in files}
    suffix = uuid.uuid4().hex
    owner = suffix
    network = f"farmer-test-net-{suffix}"
    network_created = False
    password = ""
    database = ""
    database_started = False

    try:
        with tempfile.TemporaryDirectory(prefix="farmer-extension-tests-") as report_dir:
            reports = Path(report_dir)
            suite_report = reports / "suite.xml"
            suite_args = ["run", "--rm", "--label", f"ci.farmer.owner={owner}",
                          "-v", f"{ROOT}:/repo:ro", "-v", f"{reports}:/reports",
                          "-w", "/repo/farmer-extension", "-e", "PYTHONPATH=/repo/farmer-extension/tests",
                          "--entrypoint", "sh", image, "-euc",
                          "pip install --quiet pytest==8.4.2 openpyxl==3.1.5 shapely==2.1.2 pyproj==3.7.2 && "
                          "python -m pytest -q -p no:cacheprovider --junitxml=/reports/suite.xml tests"]
            suite_result = docker(suite_args)
            print_pytest_last_line("Farmer extension suite", suite_result)
            check_result(suite_result, "Farmer extension suite")
            if not suite_report.exists():
                raise RuntimeError("Farmer extension suite did not write its JUnit report")
            check_suite_skips(skipped_cases(suite_report), db_stem)

            password = secrets.token_hex(24)
            database = f"farmer-test-pg-{suffix}"
            network_created = True
            check_result(docker(["network", "create", "--label", f"ci.farmer.owner={owner}", network]),
                         "create disposable PostgreSQL network")
            env = dict(os.environ, POSTGRES_PASSWORD=password)
            database_started = True
            check_result(docker(["run", "-d", "--name", database, "--network", network,
                                 "--network-alias", "farmer-test-db", "--label", f"ci.farmer.owner={owner}",
                                 "--env", "POSTGRES_PASSWORD", "postgres:15-alpine"], env=env),
                         "start disposable PostgreSQL", password)
            ready_env = dict(os.environ, PGPASSWORD=password)
            deadline = time.monotonic() + 60
            while True:
                ready = docker(["exec", "--env", "PGPASSWORD", database, "psql", "-h", "127.0.0.1",
                                "-U", "postgres", "-d", "postgres", "-tAc", "SELECT 1"], env=ready_env)
                if ready.returncode == 0 and ready.stdout.strip() == "1":
                    break
                if time.monotonic() >= deadline:
                    raise RuntimeError("Disposable PostgreSQL did not become ready for a TCP query")
                time.sleep(1)

            for index, path in enumerate(files):
                db_name = f"farmer_test_{index}"
                create = docker(["exec", "--env", "PGPASSWORD", database, "psql", "-h", "127.0.0.1",
                                 "-U", "postgres", "-d", "postgres", "-v", "ON_ERROR_STOP=1",
                                 "-c", f'CREATE DATABASE "{db_name}"'], env=ready_env)
                check_result(create, f"create database for {path.name}", password)
                url = f"postgresql+asyncpg://postgres:{password}@farmer-test-db:5432/{db_name}"
                report = f"/reports/database-{index}.xml"
                args = ["run", "--rm", "--label", f"ci.farmer.owner={owner}",
                        "--network", network, "-v", f"{ROOT}:/repo:ro",
                        "-v", f"{reports}:/reports", "-w", "/repo/farmer-extension",
                        "-e", "PYTHONPATH=/repo/farmer-extension/tests", "-e", "FARMER_TEST_DATABASE_URL",
                        "--entrypoint", "sh", image, "-euc",
                        "pip install --quiet pytest==8.4.2 openpyxl==3.1.5 shapely==2.1.2 pyproj==3.7.2 && "
                        f"python -m pytest -q -p no:cacheprovider --junitxml={report} tests/{path.name}"]
                db_env = dict(os.environ, FARMER_TEST_DATABASE_URL=url)
                result = docker(args, env=db_env)
                print_pytest_last_line(f"Database tests {path.name}", result)
                report_path = reports / f"database-{index}.xml"
                check_result(result, f"database tests in {path.name}", password)
                if not report_path.exists():
                    raise RuntimeError(f"Database tests in {path.name} did not write a JUnit report")
                check_no_skips(report_path, path.name)
    except Exception:
        if database_started:
            try:
                logs = docker(["logs", database])
                tail = "\n".join(output(logs, password).splitlines()[-30:])
                print(f"Disposable PostgreSQL log tail:\n{tail}", file=sys.stderr)
            except Exception as error:
                print(f"Could not read disposable PostgreSQL logs: {error}", file=sys.stderr)
        raise
    finally:
        cleanup_owned(docker, owner, network, network_created)


def main(arguments: list[str]) -> None:
    if arguments:
        # Other CI steps pass their JUnit reports here, so that a listed exception really runs there.
        for report in arguments:
            check_no_skips(Path(report), Path(report).name)
        return
    image = os.environ.get("FARMER_EXTENSION_TEST_IMAGE")
    if not image:
        raise RuntimeError("FARMER_EXTENSION_TEST_IMAGE is required")
    run(image)


if __name__ == "__main__":
    try:
        main(sys.argv[1:])
    except (RuntimeError, subprocess.TimeoutExpired) as error:
        print(str(error), file=sys.stderr)
        raise SystemExit(1)
