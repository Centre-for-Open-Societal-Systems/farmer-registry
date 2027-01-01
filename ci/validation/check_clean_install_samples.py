"""Clean-install verification on a disposable PostgreSQL database.

Part A (samples off):
  - Starts a fresh PostgreSQL 15 instance inside an owned Docker network.
  - Runs the staff-api image's ``migrate`` command against the empty database.
  - Extracts ``/seed/meta_data`` from the db-seed image (building the image if
    it is not already present) and replays all SQL files twice with
    ``ON_ERROR_STOP=1``, asserting both passes succeed and leave identical table
    snapshots.
  - Verifies zero farmer, intake, household, land, crop, livestock, farm-input,
    or sample rows exist.
  - Verifies no column or live metadata of the removed field ``farmer_reference``
    exists, and prints any remaining ``farmer_reference*`` metadata entries (for
    example the detached ODK section or the outgestion event model).
  - Verifies the registry-side approval policy bindings in
    ``g2p_registry_awe_policy_configurations`` and records that the policy
    definition tables live in the separate AWE database.
  - Verifies a synthetic farmer intake submission and farmer intake row can be
    created via the staff-api image's ORM models (rolled back).

Parts B and C (samples on, through the real load_sample_data.py):
  - Runs the unmodified ``/seed/load_sample_data.py`` inside the db-seed image
    against the real PostgreSQL database and ``ci/validation/sample_loader_standin.py``.
  - The stand-in replaces the external services absent from the GitHub Actions
    ``staff-api`` job: Staff IAM/Keycloak, Master Data Service (serving the real
    ``ETH-OAN`` pack from the db-seed image), Redis/MinIO, AWE approval tasks,
    and post-approval ingestion into ``g2p_register_*`` with ``FR-`` + 10-digit IDs.
    Every intake save and finalize is checked with ``form_integrity.required_problems``.
  - Part B: loader finishes with ``SUMMARY: OK``, farmer count equals the pack's
    expected farmer count, every Farmer ID matches ``^FR-[0-9]{10}$``, and there
    are no duplicates.
  - Part C1: second run on the same database skips every sample farmer, makes
    zero mutating/upload/approval calls, and leaves every row checksum unchanged.
  - Part C2: adding two non-sample farmer records and re-running leaves counts,
    uniqueness, and every row checksum (sample + both extra rows) unchanged.
  - Part C3: changing one sample farmer's ``foundational_id`` to its trailing
    12 digits (simulating an older load) and re-running still skips every sample
    farmer and leaves every row checksum unchanged.
  - Part C4: replacing every sample person's phone number returned by the Master
    Data stand-in with a different invented number and re-running skips every
    sample farmer, makes zero mutating calls, keeps farmer counts and stored
    phone rows unchanged, and leaves every row checksum unchanged.
  - Checksum sensitivity check: mutating one field of one unrelated record must
    produce exactly one modified row diff, then restoring it returns zero diffs.

Not proven by Parts B and C (stand-in used):
  - Real Keycloak login/JWT verification, Redis sessions, CSRF, or MinIO storage
    inside the staff-api service.
  - Real Master Data Service API authentication, catalogue versioning, or
    staff-api Master Data code-value validation.
  - Real AWE policy evaluation, role checks, or webhook callback delivery.
  - Real Celery ingestion worker or ID Generator service.
  - Full Helm chart hook ordering across all services, and non-Farmer registries.

Does not connect to any existing environment, cluster, or database.
Never prints sample personal data to logs.
"""
from __future__ import annotations

import argparse
import importlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import time
import uuid

ROOT = Path(__file__).resolve().parents[2]
DATABASE = "clean_install"
OWNER_LABEL = "oan.farmer.clean-install.owner"
FARMER_ID_RE = re.compile(r"^FR-[0-9]{10}$")
SUMMARY_RE = re.compile(
    r"^\[load-sample-data\] SUMMARY: (?P<status>OK|INCOMPLETE|SKIPPED|FAILED), "
    r"(?P<in_reg>\d+) of (?P<total>\d+) sample farmers in the register "
    r"\((?P<registered>\d+) registered now, (?P<resumed>\d+) waiting intakes approved, "
    r"(?P<skipped>\d+) already farmers\); failed (?P<failed>\d+)"
)

DOMAIN_TABLES = (
    "g2p_register_farmers",
    "g2p_register_households",
    "g2p_register_lands",
    "g2p_register_crops",
    "g2p_register_livestocks",
    "g2p_register_farm_inputs",
    "g2p_register_farmer_phones",
    "g2p_intake_form_submissions",
    "g2p_intake_form_farmers",
    "g2p_intake_form_households",
    "g2p_intake_form_lands",
    "g2p_intake_form_crops",
    "g2p_intake_form_livestocks",
    "g2p_intake_form_farm_inputs",
)

EXPECTED_POLICY_BINDINGS = {
    "5e6e0e01-a934-4a02-86eb-d988740fb1da": (
        "INTAKE_FORM",
        "registry.intake_form",
        "registry.intake_form.farmer.validator-supervisor",
        ("import_source",),
    ),
    "42bd3bee-990c-43bf-9255-658f37ed14fb": (
        "REGISTER",
        "registry.change_request",
        "registry.change_request.farmer.validator-supervisor",
        ("import_source", "change_source"),
    ),
    "ac2587c4-7505-43b7-9f5d-70eefc34b906": (
        "INTAKE_FORM",
        "registry.intake_form",
        "registry.intake_form.farmer.validator-supervisor",
        ("import_source",),
    ),
    "b4d9d72c-cdf8-45c9-a37c-f7f86da1df34": (
        "REGISTER",
        "registry.change_request",
        "registry.change_request.household.validator-supervisor",
        (),
    ),
    "d8e9f0a1-b2c3-4567-8901-234567890abc": (
        "INTAKE_FORM",
        "registry.intake_form",
        "registry.intake_form.household.validator-supervisor",
        (),
    ),
}

NOT_PROVEN = (
    "real Keycloak sign-in, JWT verification, Redis sessions, CSRF and MinIO storage in staff-api",
    "real Master Data Service auth, catalogue versioning and staff-api code-value validation",
    "real AWE policy evaluation, role checks and webhook callback delivery",
    "real Celery ingestion worker and ID Generator service",
    "full Helm chart hook ordering across services and non-Farmer registries",
)


def _command(*args: str, data: bytes | None = None, timeout: int = 300) -> str:
    result = subprocess.run(args, input=data, capture_output=True, timeout=timeout)
    if result.returncode:
        output = (result.stderr or result.stdout).decode(errors="replace")
        raise RuntimeError(f"{' '.join(args[:4])} failed ({result.returncode}): {output[-4000:]}")
    return result.stdout.decode(errors="replace")


def _probe_create_intake(host: str) -> None:
    """Create and roll back a synthetic farmer intake using the installed ORM models."""
    from datetime import date, datetime

    from sqlalchemy import Boolean, Date, DateTime, Integer, JSON, Numeric, Uuid, create_engine, text

    sys.modules["openg2p_registry_extensions"] = importlib.import_module("openg2p_registry_farmer_extension")
    importlib.import_module("openg2p_registry_staff_api.config").Settings.get_config()
    importlib.import_module("openg2p_registry_extensions.app").Initializer()

    from openg2p_registry_core.models import G2PIntakeFormSubmission
    from openg2p_registry_extensions.register_domain.models import G2PIntakeFormFarmer

    engine = create_engine(f"postgresql+psycopg2://postgres@{host}/{DATABASE}")
    try:
        with engine.connect() as conn:
            tx = conn.begin()
            try:
                form_row = conn.execute(
                    text(
                        "SELECT form_id, register_id FROM g2p_intake_form_definitions "
                        "WHERE form_mnemonic = 'farmer_ingestion_intake'"
                    )
                ).one()
                form_id, register_id = str(form_row[0]), str(form_row[1])
                submission_id = str(uuid.uuid4())
                now = datetime(2027, 1, 1, 0, 0, 0)

                sub_table = G2PIntakeFormSubmission.__table__
                sub_values = {}
                for col in sub_table.columns:
                    if col.nullable or col.default is not None or col.server_default is not None:
                        continue
                    kind = col.type
                    if isinstance(kind, DateTime):
                        sub_values[col.name] = now
                    elif isinstance(kind, Date):
                        sub_values[col.name] = date(2027, 1, 1)
                    elif isinstance(kind, Boolean):
                        sub_values[col.name] = False
                    elif isinstance(kind, (Integer, Numeric)):
                        sub_values[col.name] = 0
                    elif isinstance(kind, JSON):
                        sub_values[col.name] = {}
                    elif isinstance(kind, Uuid):
                        sub_values[col.name] = str(uuid.uuid4())
                    else:
                        sub_values[col.name] = ("test_" + col.name)[: getattr(kind, "length", None)]
                sub_values.update(
                    {
                        k: v
                        for k, v in {
                            "submission_id": submission_id,
                            "submission_reference": "TEST-REF-000001",
                            "register_id": register_id,
                            "form_id": form_id,
                            "draft_status": "DRAFT",
                            "approval_status": "PENDING",
                            "created_by": "clean-install-check",
                            "created_at": now,
                        }.items()
                        if k in sub_table.c
                    }
                )
                conn.execute(sub_table.insert().values(**sub_values))

                farmer_table = G2PIntakeFormFarmer.__table__
                farmer_values = {}
                for col in farmer_table.columns:
                    if col.nullable or col.default is not None or col.server_default is not None:
                        continue
                    kind = col.type
                    if isinstance(kind, DateTime):
                        farmer_values[col.name] = now
                    elif isinstance(kind, Date):
                        farmer_values[col.name] = date(1990, 1, 1)
                    elif isinstance(kind, Boolean):
                        farmer_values[col.name] = False
                    elif isinstance(kind, (Integer, Numeric)):
                        farmer_values[col.name] = 1
                    elif isinstance(kind, JSON):
                        farmer_values[col.name] = {}
                    elif isinstance(kind, Uuid):
                        farmer_values[col.name] = str(uuid.uuid4())
                    else:
                        farmer_values[col.name] = ("test_" + col.name)[: getattr(kind, "length", None)]
                farmer_id = str(uuid.uuid4())
                farmer_values.update(
                    {
                        k: v
                        for k, v in {
                            "internal_record_id": farmer_id,
                            "submission_id": submission_id,
                            "functional_record_id": "TEMP-" + farmer_id[:8],
                            "first_name": "Test",
                            "middle_name": "Clean",
                            "last_name": "Install",
                            "record_status": "ACTIVE",
                            "created_by": "clean-install-check",
                            "created_at": now,
                        }.items()
                        if k in farmer_table.c
                    }
                )
                conn.execute(farmer_table.insert().values(**farmer_values))

                inserted = conn.execute(
                    text(
                        "SELECT count(*) FROM g2p_intake_form_farmers "
                        "WHERE submission_id = :sid AND internal_record_id = :fid"
                    ),
                    {"sid": submission_id, "fid": farmer_id},
                ).scalar_one()
                assert inserted == 1, f"Expected 1 inserted intake farmer row, got {inserted}"
            finally:
                tx.rollback()

            remaining = conn.execute(
                text("SELECT count(*) FROM g2p_intake_form_submissions")
            ).scalar_one()
            assert remaining == 0, f"Rollback did not clear intake submissions: {remaining}"

        print(
            json.dumps(
                {
                    "part_a_intake_creation": "PASS",
                    "form_mnemonic": "farmer_ingestion_intake",
                    "rolled_back": True,
                }
            ),
            flush=True,
        )
    finally:
        engine.dispose()


def _resolve_seed_image(built_tags: list[str]) -> str:
    explicit = os.environ.get("OAN_DB_SEED_TEST_IMAGE")
    if explicit:
        return explicit
    for candidate in ("registry/db-seed:ci",):
        probe = subprocess.run(["docker", "image", "inspect", candidate], capture_output=True)
        if probe.returncode == 0:
            return candidate
    tag = f"registry/db-seed:clean-install-{uuid.uuid4().hex[:8]}"
    print(f"Building db-seed image {tag} for clean-install verification...", flush=True)
    _command(
        "docker",
        "build",
        "--quiet",
        "-f",
        str(ROOT / "docker/db-seed/Dockerfile"),
        "-t",
        tag,
        str(ROOT),
        timeout=300,
    )
    built_tags.append(tag)
    return tag


def _check_part_a(psql, api_image: str, seed_image: str, network: str, database: str, suffix: str, owned: list[str]) -> dict:
    """Run staff-api migrate and replay /seed/meta_data twice on an empty database."""
    psql("CREATE EXTENSION IF NOT EXISTS pg_trgm;")

    settings = {
        "HOSTNAME": database,
        "DBNAME": DATABASE,
        "USERNAME": "postgres",
        "PASSWORD": "unused",
    }
    env_args = [arg for key, value in settings.items() for arg in ("-e", f"REGISTRY_STAFF_PORTAL_API_DB_{key}={value}")]
    _command(
        "docker",
        "run",
        "--rm",
        "--memory=768m",
        "--network",
        network,
        *env_args,
        "-e",
        "REGISTRY_EXTENSION_MODULE=openg2p_registry_farmer_extension",
        "--entrypoint",
        "python",
        api_image,
        "-m",
        "openg2p_registry_staff_api.main",
        "migrate",
        timeout=180,
    )
    print(json.dumps({"part_a_migrate": "PASS", "database": DATABASE}), flush=True)

    def snapshot() -> dict[str, str]:
        tables = psql(
            "SELECT table_name FROM information_schema.tables "
            "WHERE table_schema = 'public' AND table_type = 'BASE TABLE' "
            "ORDER BY table_name"
        ).split()
        return {
            table: psql(
                "SELECT md5(coalesce(string_agg(row, chr(10) ORDER BY row), '')) FROM "
                f"(SELECT (to_jsonb(t) - ARRAY['created_at', 'updated_at'])::text AS row FROM \"{table}\" t) rows"
            ).strip()
            for table in tables
        }

    seed_container = f"clean-install-seed-{suffix}"
    with tempfile.TemporaryDirectory() as directory:
        _command("docker", "create", "--name", seed_container, "--label", f"{OWNER_LABEL}={suffix}", seed_image)
        owned.append(seed_container)
        _command("docker", "cp", f"{seed_container}:/seed/meta_data", directory)
        meta_root = Path(directory) / "meta_data"
        sql_files = sorted(meta_root.rglob("*.sql"), key=lambda path: path.relative_to(meta_root).as_posix())
        if not sql_files:
            raise RuntimeError("The db-seed image holds no SQL files under /seed/meta_data")

        snapshots = []
        for attempt in (1, 2):
            for path in sql_files:
                try:
                    psql(path.read_bytes())
                except RuntimeError as error:
                    raise RuntimeError(
                        f"seed pass {attempt}, {path.relative_to(meta_root).as_posix()}: {error}"
                    ) from error
            snapshots.append(snapshot())

    first, second = snapshots
    changed = sorted(table for table in first if first[table] != second.get(table))
    if changed:
        raise RuntimeError(f"Second seed pass changed tables: {', '.join(changed)}")
    print(
        json.dumps(
            {
                "part_a_seed_replay": "PASS",
                "sql_files_per_pass": len(sql_files),
                "passes": 2,
                "tables_checked": len(second),
                "tables_changed_on_replay": changed,
            }
        ),
        flush=True,
    )

    # 1. No farmer, intake, or sample record exists.
    present_tables = set(second)
    missing_tables = [t for t in DOMAIN_TABLES if t not in present_tables]
    if missing_tables:
        raise RuntimeError(f"Expected domain tables missing after migrate: {missing_tables}")
    counts = {table: int(psql(f'SELECT count(*) FROM "public"."{table}"').strip()) for table in DOMAIN_TABLES}
    non_empty = {table: count for table, count in counts.items() if count != 0}
    if non_empty:
        raise RuntimeError(f"Clean install with samples off has unexpected records: {non_empty}")
    print(json.dumps({"part_a_empty_domain_tables": "PASS", "table_counts": counts}), flush=True)

    # 2. No column or live metadata of the removed field farmer_reference.
    ref_columns = psql(
        "SELECT table_name || '.' || column_name FROM information_schema.columns "
        "WHERE table_schema = 'public' AND column_name = 'farmer_reference' "
        "ORDER BY table_name, column_name"
    ).split()
    assert not ref_columns, f"Removed column farmer_reference exists: {ref_columns}"

    ref_widgets = psql(
        "SELECT DISTINCT s.section_id || '.' || COALESCE(w->>'widget-id', w->>'column-key', '') "
        "FROM public.g2p_register_sections s, "
        "jsonb_path_query(s.section_ui_schema, "
        "'lax $.** ? (@.\"widget-id\" == \"farmer_reference\" || @.\"column-key\" == \"farmer_reference\")') w "
        "ORDER BY 1"
    ).split()
    assert not ref_widgets, f"Removed field farmer_reference present in section widgets: {ref_widgets}"

    ref_attached = psql(
        "SELECT 'register:' || tab_section_id FROM public.g2p_register_ui_tab_sections "
        "WHERE section_id = 'farmer_reference' "
        "UNION ALL "
        "SELECT 'intake:' || tab_section_id FROM public.g2p_intake_form_ui_tab_sections "
        "WHERE section_id = 'farmer_reference'"
    ).split()
    assert not ref_attached, f"Removed section farmer_reference attached to a tab: {ref_attached}"

    other_ref_metadata = {
        "sections_like": psql(
            "SELECT section_id FROM public.g2p_register_sections "
            "WHERE section_id LIKE '%farmer_reference%' ORDER BY section_id"
        ).split(),
        "data_models_like": psql(
            "SELECT data_model_mnemonic FROM public.data_models "
            "WHERE lower(data_model_mnemonic) LIKE '%farmer_reference%' ORDER BY 1"
        ).split(),
        "outgoing_topics_like": psql(
            "SELECT topic_id || ':' || is_active::text FROM public.outgoing_topics "
            "WHERE topic_id LIKE '%farmer_reference%' ORDER BY 1"
        ).split(),
    }
    print(
        json.dumps(
            {
                "part_a_no_farmer_reference_field": "PASS",
                "farmer_reference_columns": ref_columns,
                "farmer_reference_widgets": ref_widgets,
                "farmer_reference_attached_sections": ref_attached,
                "other_farmer_reference_metadata": other_ref_metadata,
            }
        ),
        flush=True,
    )

    # 3. OpenG2P approval policy bindings in this DB; policy definitions live in the AWE DB.
    awe_tables = {
        name: bool(psql(f"SELECT to_regclass('public.{name}') IS NOT NULL").strip() == "t")
        for name in ("approval_policy", "approval_stage", "approver_rule")
    }
    raw_bindings = psql(
        "SELECT json_agg(json_build_object("
        "'id', awe_policy_config_id, 'scope', policy_scope, 'type', policy_type, "
        "'key', policy_key, 'context', context_field_names) ORDER BY awe_policy_config_id)::text "
        "FROM public.g2p_registry_awe_policy_configurations"
    ).strip()
    bindings = json.loads(raw_bindings) if raw_bindings else []
    by_id = {row["id"]: row for row in bindings}
    for config_id, (scope, policy_type, policy_key, expected_ctx) in EXPECTED_POLICY_BINDINGS.items():
        if config_id not in by_id:
            raise RuntimeError(f"Missing approval policy binding {config_id} ({policy_key})")
        row = by_id[config_id]
        if (row["scope"], row["type"], row["key"]) != (scope, policy_type, policy_key):
            raise RuntimeError(f"Policy binding {config_id} mismatch: {row}")
        actual_ctx = row["context"] if isinstance(row["context"], list) else []
        missing_ctx = [field for field in expected_ctx if field not in actual_ctx]
        if missing_ctx:
            raise RuntimeError(f"Policy binding {config_id} missing context fields {missing_ctx}: {row}")
    print(
        json.dumps(
            {
                "part_a_approval_policies": "PASS",
                "policy_bindings_verified": len(EXPECTED_POLICY_BINDINGS),
                "policy_bindings_total": len(bindings),
                "awe_tables_in_registry_db": awe_tables,
                "awe_policy_definitions_location": (
                    "separate AWE database (seeded from awe_meta_data/*.sql; not part of this registry database)"
                    if not any(awe_tables.values())
                    else "present in this database"
                ),
            }
        ),
        flush=True,
    )

    # 4. An intake can be created (and rolled back) via the staff-api ORM models.
    _command(
        "docker",
        "run",
        "--rm",
        "--memory=768m",
        "--network",
        network,
        "--entrypoint",
        "python",
        "-v",
        f"{ROOT.as_posix()}:/repo:ro",
        "-e",
        "PYTHONPATH=/repo/farmer-extension/src",
        "-e",
        "REGISTRY_EXTENSION_MODULE=openg2p_registry_farmer_extension",
        api_image,
        "/repo/ci/validation/check_clean_install_samples.py",
        "--probe-intake",
        database,
        timeout=180,
    )
    print(json.dumps({"part_a_clean_install_samples_off": "PASS"}), flush=True)
    return {"part_a": "PASS", "sql_files": len(sql_files), "tables": len(second)}


WRITABLE_TABLES = frozenset(
    {
        "g2p_intake_form_submissions",
        "g2p_intake_form_households",
        "g2p_register_households",
        "g2p_intake_form_household_members",
        "g2p_register_household_members",
        "g2p_intake_form_farmers",
        "g2p_register_farmers",
        "g2p_intake_form_farmer_phones",
        "g2p_register_farmer_phones",
        "g2p_intake_form_lands",
        "g2p_register_lands",
        "g2p_intake_form_crops",
        "g2p_register_crops",
        "g2p_intake_form_livestocks",
        "g2p_register_livestocks",
        "g2p_intake_form_membership_details",
        "g2p_register_membership_details",
    }
)


def _row_checksums(psql) -> tuple[dict[str, dict[str, str]], list[str]]:
    """Return ({table: {pk: md5(to_jsonb(row)::text)}}, tables_without_pk).

    Tables without a primary key are compared by whole-table content hash and
    must never be among WRITABLE_TABLES.
    """
    tables = psql(
        "SELECT table_name FROM information_schema.tables "
        "WHERE table_schema = 'public' AND table_type = 'BASE TABLE' "
        "AND (table_name LIKE 'g2p_register_%' OR table_name LIKE 'g2p_intake_form_%') "
        "ORDER BY table_name"
    ).split()
    checksums: dict[str, dict[str, str]] = {}
    no_pk_tables: list[str] = []
    for table in tables:
        pk_cols = psql(
            "SELECT a.attname FROM pg_index i "
            "JOIN pg_attribute a ON a.attrelid = i.indrelid AND a.attnum = ANY(i.indkey) "
            f"WHERE i.indrelid = 'public.\"{table}\"'::regclass AND i.indisprimary "
            "ORDER BY a.attnum"
        ).split()
        if not pk_cols:
            no_pk_tables.append(table)
            whole_hash = psql(
                "SELECT md5(coalesce(string_agg(row, chr(10) ORDER BY row), '')) FROM "
                f'(SELECT to_jsonb(t)::text AS row FROM "public"."{table}" t) rows'
            ).strip()
            checksums[table] = {"__whole_table__": whole_hash}
            continue
        empty = "''"
        pk_expr = " || '|' || ".join(f'COALESCE(t."{col}"::text, {empty})' for col in pk_cols)
        raw = psql(
            f"SELECT json_object_agg(pk, digest)::text FROM ("
            f"SELECT ({pk_expr}) AS pk, md5(to_jsonb(t)::text) AS digest "
            f'FROM "public"."{table}" t'
            ") rows"
        ).strip()
        checksums[table] = json.loads(raw) if raw else {}
    writable_without_pk = sorted(set(no_pk_tables) & WRITABLE_TABLES)
    assert not writable_without_pk, f"Writable tables lack a primary key: {writable_without_pk}"
    return checksums, no_pk_tables


def _diff_checksums(before: dict[str, dict[str, str]], after: dict[str, dict[str, str]]) -> dict[str, dict[str, int]]:
    diffs: dict[str, dict[str, int]] = {}
    for table in sorted(set(before) | set(after)):
        old_rows = before.get(table, {})
        new_rows = after.get(table, {})
        added = len(set(new_rows) - set(old_rows))
        removed = len(set(old_rows) - set(new_rows))
        modified = sum(1 for pk in set(old_rows) & set(new_rows) if old_rows[pk] != new_rows[pk])
        if added or removed or modified:
            diffs[table] = {"added": added, "removed": removed, "modified": modified}
    return diffs


def _parse_summary(output: str) -> dict[str, str | int]:
    lines = [line.strip() for line in output.splitlines() if line.strip()]
    summary_line = next((line for line in reversed(lines) if "[load-sample-data] SUMMARY:" in line), "")
    match = SUMMARY_RE.match(summary_line)
    if not match:
        raise RuntimeError(f"Loader did not emit expected SUMMARY line; last line was: {summary_line[:240]}")
    result: dict[str, str | int] = {"line": summary_line}
    for key, value in match.groupdict().items():
        result[key] = value if key == "status" else int(value)
    return result


def _check_parts_b_and_c(psql, seed_image: str, network: str, database: str, suffix: str, owned: list[str]) -> dict:
    """Run the unmodified load_sample_data.py for Parts B, C1, C2, and C3."""
    standin_name = f"clean-install-standin-{suffix}"
    standin_url = f"http://{standin_name}:8080"
    password = "standin-test-password"

    _command(
        "docker",
        "run",
        "--detach",
        "--memory=512m",
        "--name",
        standin_name,
        "--network",
        network,
        "--label",
        f"{OWNER_LABEL}={suffix}",
        "-v",
        f"{ROOT.as_posix()}:/repo:ro",
        "-e",
        f"PGHOST={database}",
        "-e",
        "PGPORT=5432",
        "-e",
        f"PGDATABASE={DATABASE}",
        "-e",
        "PGUSER=postgres",
        "-e",
        "PGPASSWORD=unused",
        "-e",
        f"INTAKE_SEED_PASSWORD={password}",
        "--entrypoint",
        "python3",
        seed_image,
        "/repo/ci/validation/sample_loader_standin.py",
        "--port",
        "8080",
        "--base-url",
        standin_url,
        "--services-dir",
        "/repo/farmer-extension/src/openg2p_registry_farmer_extension/register_domain/services",
    )
    owned.append(standin_name)

    def standin_request(path: str, method: str = "GET") -> dict:
        code = (
            "import json, urllib.request; "
            f"req = urllib.request.Request('{standin_url}{path}', method='{method}'); "
            "print(urllib.request.urlopen(req, timeout=10).read().decode())"
        )
        return json.loads(_command("docker", "exec", standin_name, "python3", "-c", code, timeout=30))

    for _ in range(60):
        try:
            if standin_request("/__health__").get("ok"):
                break
        except RuntimeError:
            time.sleep(0.25)
    else:
        logs = _command("docker", "logs", standin_name)
        raise RuntimeError(f"Stand-in service did not become ready: {logs[-2000:]}")

    pack_counts = json.loads(
        _command(
            "docker",
            "exec",
            standin_name,
            "python3",
            "-c",
            (
                "import json; from pathlib import Path; "
                "p = Path('/openg2p-data/packs/ETH-OAN/samples'); "
                "people = json.loads((p / 'individuals.json').read_text(encoding='utf-8')); "
                "households = json.loads((p / 'households.json').read_text(encoding='utf-8')); "
                "farms = {f['individual_id']: f for f in json.loads((p / 'farms.json').read_text(encoding='utf-8'))}; "
                "heads = {h['head_individual_id'] for h in households}; "
                "expected = 0; non_empty_hh = 0\n"
                "for h in households:\n"
                "  members = [m for m in people if m.get('household_id') == h['household_id']]\n"
                "  if not members: continue\n"
                "  non_empty_hh += 1\n"
                "  for m in members:\n"
                "    farmer = (farms.get(m['individual_id']) or {}).get('farmer') or {}\n"
                "    if farmer.get('is_farmer') is False and m['individual_id'] not in heads: continue\n"
                "    expected += 1\n"
                "print(json.dumps({'individuals': len(people), 'households': non_empty_hh, "
                "'expected_farmers': expected}))"
            ),
            timeout=30,
        )
    )
    expected_farmers = int(pack_counts["expected_farmers"])
    expected_households = int(pack_counts["households"])

    def run_loader() -> dict[str, str | int]:
        # Capture output without printing per-person lines (public repo log hygiene).
        output = _command(
            "docker",
            "run",
            "--rm",
            "--memory=512m",
            "--network",
            network,
            "-e",
            f"PGHOST={database}",
            "-e",
            "PGPORT=5432",
            "-e",
            f"PGDATABASE={DATABASE}",
            "-e",
            "PGUSER=postgres",
            "-e",
            "PGPASSWORD=unused",
            "-e",
            f"MDS_API_URL={standin_url}",
            "-e",
            f"MDS_TOKEN_URL={standin_url}/token",
            "-e",
            "MDS_CLIENT_ID=standin-client",
            "-e",
            "MDS_CLIENT_SECRET=standin-secret",
            "-e",
            f"STAFF_IAM_URL={standin_url}",
            "-e",
            f"STAFF_API_URL={standin_url}",
            "-e",
            f"INTAKE_SEED_PASSWORD={password}",
            "-e",
            "INTAKE_SEED_APPROVE_TIMEOUT=30",
            "-e",
            "INTAKE_SEED_INGEST_TIMEOUT=30",
            "-e",
            "INTAKE_SEED_TOTAL_TIMEOUT=120",
            "--entrypoint",
            "python3",
            seed_image,
            "/seed/load_sample_data.py",
            timeout=180,
        )
        return _parse_summary(output)

    def assert_farmer_ids_and_uniqueness(expected_total: int) -> dict[str, int | bool]:
        total = int(psql("SELECT count(*) FROM public.g2p_register_farmers").strip())
        assert total == expected_total, f"Expected {expected_total} farmers, found {total}"
        ids = psql("SELECT functional_record_id FROM public.g2p_register_farmers ORDER BY functional_record_id").split()
        bad_ids = [fid for fid in ids if not FARMER_ID_RE.match(fid)]
        assert not bad_ids, f"Farmer IDs not matching ^FR-[0-9]{{10}}$: {bad_ids}"
        dup_fids = int(
            psql(
                "SELECT count(*) FROM ("
                "SELECT functional_record_id FROM public.g2p_register_farmers "
                "GROUP BY functional_record_id HAVING count(*) > 1) d"
            ).strip()
        )
        dup_fans = int(
            psql(
                "SELECT count(*) FROM ("
                "SELECT foundational_id FROM public.g2p_register_farmers "
                "WHERE foundational_id IS NOT NULL "
                "GROUP BY foundational_id HAVING count(*) > 1) d"
            ).strip()
        )
        assert dup_fids == 0, f"Duplicate functional_record_id count: {dup_fids}"
        assert dup_fans == 0, f"Duplicate foundational_id count: {dup_fans}"
        return {
            "total_farmers": total,
            "all_ids_10_digits": True,
            "duplicate_farmer_ids": dup_fids,
            "duplicate_foundational_ids": dup_fans,
        }

    # --- Part B: clean load with samples on ---
    standin_request("/__reset_stats__", method="POST")
    part_b_summary = run_loader()
    part_b_stats = standin_request("/__stats__")
    assert part_b_summary["status"] == "OK", part_b_summary
    assert part_b_summary["registered"] == expected_farmers, part_b_summary
    assert part_b_summary["resumed"] == 0 and part_b_summary["skipped"] == 0, part_b_summary
    assert part_b_summary["failed"] == 0, part_b_summary
    assert part_b_stats["form_integrity_checks"] > 0, (
        f"Expected form_integrity checks to run in part B, got {part_b_stats}"
    )
    part_b_ids = assert_farmer_ids_and_uniqueness(expected_farmers)
    household_count = int(psql("SELECT count(*) FROM public.g2p_register_households").strip())
    assert household_count == expected_households, (
        f"Expected {expected_households} households, found {household_count}"
    )
    print(
        json.dumps(
            {
                "part_b_samples_on": "PASS",
                "pack_counts": pack_counts,
                "summary": part_b_summary["line"],
                "farmers": part_b_ids,
                "households": household_count,
                "standin_stats": part_b_stats,
                "standin_used": True,
                "not_proven": list(NOT_PROVEN),
            }
        ),
        flush=True,
    )

    # --- Part C1: second run on the exact same database ---
    checksums_before_c1, no_pk_c1 = _row_checksums(psql)
    standin_request("/__reset_stats__", method="POST")
    c1_summary = run_loader()
    c1_stats = standin_request("/__stats__")
    checksums_after_c1, _ = _row_checksums(psql)
    c1_diffs = _diff_checksums(checksums_before_c1, checksums_after_c1)
    assert c1_summary["status"] == "OK", c1_summary
    assert c1_summary["registered"] == 0 and c1_summary["resumed"] == 0, c1_summary
    assert c1_summary["skipped"] == expected_farmers and c1_summary["failed"] == 0, c1_summary
    assert c1_stats["save_calls"] == 0 and c1_stats["finalize_calls"] == 0, c1_stats
    assert c1_stats["upload_calls"] == 0 and c1_stats["decision_calls"] == 0, c1_stats
    assert not c1_diffs, f"Second load modified database rows: {c1_diffs}"
    assert_farmer_ids_and_uniqueness(expected_farmers)
    print(
        json.dumps(
            {
                "part_c1_second_load": "PASS",
                "summary": c1_summary["line"],
                "tables_checksummed": len(checksums_before_c1),
                "rows_checksummed": sum(len(v) for v in checksums_before_c1.values()),
                "tables_without_pk": no_pk_c1,
                "row_diffs": c1_diffs,
                "mutating_calls": {
                    k: c1_stats[k] for k in ("save_calls", "finalize_calls", "upload_calls", "decision_calls")
                },
            }
        ),
        flush=True,
    )

    # --- Part C2: samples + two unrelated non-sample records ---
    psql(
        """
        INSERT INTO public.g2p_register_farmers
        SELECT (jsonb_populate_record(NULL::public.g2p_register_farmers, to_jsonb(f) ||
          jsonb_build_object(
            'internal_record_id', extra.id,
            'functional_record_id', extra.fid,
            'foundational_id', extra.fan,
            'first_name', extra.fname,
            'middle_name', 'Existing',
            'last_name', 'Record',
            'record_status', 'ACTIVE',
            'search_text', extra.fid
          ))).*
        FROM (SELECT * FROM public.g2p_register_farmers ORDER BY functional_record_id LIMIT 1) f
        CROSS JOIN (VALUES
          ('00000000-0000-4000-8000-990000000001', 'FR-9000000001', '9999000000000001', 'UnrelatedOne'),
          ('00000000-0000-4000-8000-990000000002', 'FR-9000000002', '9999000000000002', 'UnrelatedTwo')
        ) AS extra(id, fid, fan, fname);
        """
    )
    checksums_before_c2, no_pk_c2 = _row_checksums(psql)
    standin_request("/__reset_stats__", method="POST")
    c2_summary = run_loader()
    c2_stats = standin_request("/__stats__")
    checksums_after_c2, _ = _row_checksums(psql)
    c2_diffs = _diff_checksums(checksums_before_c2, checksums_after_c2)
    assert c2_summary["status"] == "OK", c2_summary
    assert c2_summary["registered"] == 0 and c2_summary["resumed"] == 0, c2_summary
    assert c2_summary["skipped"] == expected_farmers and c2_summary["failed"] == 0, c2_summary
    assert c2_stats["save_calls"] == 0 and c2_stats["finalize_calls"] == 0, c2_stats
    assert c2_stats["upload_calls"] == 0 and c2_stats["decision_calls"] == 0, c2_stats
    assert not c2_diffs, f"Reload with extra records modified database rows: {c2_diffs}"
    c2_ids = assert_farmer_ids_and_uniqueness(expected_farmers + 2)
    print(
        json.dumps(
            {
                "part_c2_samples_plus_two_existing": "PASS",
                "summary": c2_summary["line"],
                "farmers": c2_ids,
                "tables_checksummed": len(checksums_before_c2),
                "rows_checksummed": sum(len(v) for v in checksums_before_c2.values()),
                "tables_without_pk": no_pk_c2,
                "row_diffs": c2_diffs,
                "mutating_calls": {
                    k: c2_stats[k] for k in ("save_calls", "finalize_calls", "upload_calls", "decision_calls")
                },
            }
        ),
        flush=True,
    )

    # --- Part C3: legacy 12-digit Fayda ID in DB + two unrelated records ---
    updated = psql(
        "WITH target AS ("
        "  SELECT internal_record_id FROM public.g2p_register_farmers "
        "  WHERE length(foundational_id) = 16 AND functional_record_id < 'FR-9000000000' "
        "  ORDER BY functional_record_id LIMIT 1"
        ") "
        "UPDATE public.g2p_register_farmers f "
        "SET foundational_id = right(f.foundational_id, 12) "
        "FROM target WHERE f.internal_record_id = target.internal_record_id "
        "RETURNING f.internal_record_id"
    ).strip()
    assert updated, "Expected at least one 16-digit sample farmer row for legacy 12-digit check"
    checksums_before_c3, no_pk_c3 = _row_checksums(psql)
    standin_request("/__reset_stats__", method="POST")
    c3_summary = run_loader()
    c3_stats = standin_request("/__stats__")
    checksums_after_c3, _ = _row_checksums(psql)
    c3_diffs = _diff_checksums(checksums_before_c3, checksums_after_c3)
    assert c3_summary["status"] == "OK", c3_summary
    assert c3_summary["registered"] == 0 and c3_summary["resumed"] == 0, c3_summary
    assert c3_summary["skipped"] == expected_farmers and c3_summary["failed"] == 0, c3_summary
    assert c3_stats["save_calls"] == 0 and c3_stats["finalize_calls"] == 0, c3_stats
    assert c3_stats["upload_calls"] == 0 and c3_stats["decision_calls"] == 0, c3_stats
    assert not c3_diffs, f"Reload with legacy 12-digit FAN modified database rows: {c3_diffs}"
    c3_ids = assert_farmer_ids_and_uniqueness(expected_farmers + 2)
    print(
        json.dumps(
            {
                "part_c3_legacy_12_digit_id": "PASS",
                "summary": c3_summary["line"],
                "farmers": c3_ids,
                "tables_checksummed": len(checksums_before_c3),
                "rows_checksummed": sum(len(v) for v in checksums_before_c3.values()),
                "tables_without_pk": no_pk_c3,
                "row_diffs": c3_diffs,
                "mutating_calls": {
                    k: c3_stats[k] for k in ("save_calls", "finalize_calls", "upload_calls", "decision_calls")
                },
            }
        ),
        flush=True,
    )

    # --- Part C4: old samples stored, Master Data serves new sample phone numbers ---
    def phones_digest() -> dict[str, int | str]:
        count = int(psql("SELECT count(*) FROM public.g2p_register_farmer_phones").strip())
        digest = psql(
            "SELECT md5(coalesce(string_agg(row, chr(10) ORDER BY row), '')) FROM "
            "(SELECT to_jsonb(t)::text AS row FROM public.g2p_register_farmer_phones t) rows"
        ).strip()
        return {"count": count, "md5": digest}

    phones_before_c4 = phones_digest()
    assert phones_before_c4["count"] > 0, "Expected stored sample phone rows before part C4"
    phone_change = standin_request("/__use_new_sample_phones__", method="POST")
    assert phone_change["phones_changed"] == pack_counts["individuals"], phone_change
    assert phone_change["phones_changed"] > 0, phone_change

    checksums_before_c4, no_pk_c4 = _row_checksums(psql)
    standin_request("/__reset_stats__", method="POST")
    c4_summary = run_loader()
    c4_stats = standin_request("/__stats__")
    checksums_after_c4, _ = _row_checksums(psql)
    c4_diffs = _diff_checksums(checksums_before_c4, checksums_after_c4)
    phones_after_c4 = phones_digest()
    assert c4_summary["status"] == "OK", c4_summary
    assert c4_summary["registered"] == 0 and c4_summary["resumed"] == 0, c4_summary
    assert c4_summary["skipped"] == expected_farmers and c4_summary["failed"] == 0, c4_summary
    assert c4_stats["save_calls"] == 0 and c4_stats["finalize_calls"] == 0, c4_stats
    assert c4_stats["upload_calls"] == 0 and c4_stats["decision_calls"] == 0, c4_stats
    assert not c4_diffs, f"Reload with changed sample phone numbers modified database rows: {c4_diffs}"
    assert phones_after_c4 == phones_before_c4, "Stored phone rows changed after reload with new sample phones"
    c4_ids = assert_farmer_ids_and_uniqueness(expected_farmers + 2)
    print(
        json.dumps(
            {
                "part_c4_new_sample_phones": "PASS",
                "summary": c4_summary["line"],
                "phones_changed_at_source": phone_change["phones_changed"],
                "stored_phone_rows_unchanged": phones_after_c4["count"],
                "farmers": c4_ids,
                "tables_checksummed": len(checksums_before_c4),
                "rows_checksummed": sum(len(v) for v in checksums_before_c4.values()),
                "tables_without_pk": no_pk_c4,
                "row_diffs": c4_diffs,
                "mutating_calls": {
                    k: c4_stats[k] for k in ("save_calls", "finalize_calls", "upload_calls", "decision_calls")
                },
            }
        ),
        flush=True,
    )

    # --- Checksum comparison self-test: one field changed must show exactly one modified row ---
    psql(
        "UPDATE public.g2p_register_farmers "
        "SET first_name = 'UnrelatedOneChanged' "
        "WHERE internal_record_id = '00000000-0000-4000-8000-990000000001'"
    )
    checksums_mutated, _ = _row_checksums(psql)
    detected_diffs = _diff_checksums(checksums_after_c4, checksums_mutated)
    assert detected_diffs == {"g2p_register_farmers": {"added": 0, "removed": 0, "modified": 1}}, (
        f"Expected exactly 1 modified row in g2p_register_farmers, got {detected_diffs}"
    )
    psql(
        "UPDATE public.g2p_register_farmers "
        "SET first_name = 'UnrelatedOne' "
        "WHERE internal_record_id = '00000000-0000-4000-8000-990000000001'"
    )
    checksums_restored, _ = _row_checksums(psql)
    restored_diffs = _diff_checksums(checksums_after_c4, checksums_restored)
    assert not restored_diffs, f"Restoring extra record left unexpected diffs: {restored_diffs}"
    print(
        json.dumps(
            {
                "part_c_checksum_sensitivity": "PASS",
                "detected_diffs": detected_diffs,
                "restored_diffs": restored_diffs,
            }
        ),
        flush=True,
    )

    return {"part_b": "PASS", "part_c": "PASS", "expected_farmers": expected_farmers}


def run(api_image: str | None = None) -> dict:
    api_image = api_image or os.environ.get("OAN_METADATA_TEST_IMAGE", "registry/staff-api:ci")
    suffix = uuid.uuid4().hex[:10]
    network = f"oan-clean-install-{suffix}"
    database = f"{network}-db"
    created_network = False
    owned: list[str] = []
    built_tags: list[str] = []

    def psql(sql: str | bytes) -> str:
        return _command(
            "docker",
            "exec",
            "-i",
            database,
            "psql",
            "-X",
            "-U",
            "postgres",
            "-d",
            DATABASE,
            "-v",
            "ON_ERROR_STOP=1",
            "-At",
            data=sql.encode() if isinstance(sql, str) else sql,
            timeout=120,
        )

    try:
        seed_image = _resolve_seed_image(built_tags)
        _command("docker", "network", "create", "--label", f"{OWNER_LABEL}={suffix}", network)
        created_network = True
        _command(
            "docker",
            "run",
            "--detach",
            "--memory=256m",
            "--name",
            database,
            "--network",
            network,
            "--label",
            f"{OWNER_LABEL}={suffix}",
            "-e",
            "POSTGRES_HOST_AUTH_METHOD=trust",
            "-e",
            f"POSTGRES_DB={DATABASE}",
            "postgres:15-alpine",
        )
        owned.append(database)
        for _ in range(120):
            ready = subprocess.run(
                [
                    "docker",
                    "exec",
                    database,
                    "psql",
                    "-X",
                    "-h",
                    "127.0.0.1",
                    "-U",
                    "postgres",
                    "-d",
                    DATABASE,
                    "-Atc",
                    "SELECT 1",
                ],
                capture_output=True,
            )
            if ready.returncode == 0:
                break
            time.sleep(0.25)
        else:
            raise RuntimeError("Disposable PostgreSQL startup timed out")

        result_a = _check_part_a(psql, api_image, seed_image, network, database, suffix, owned)
        result_bc = _check_parts_b_and_c(psql, seed_image, network, database, suffix, owned)
        return {**result_a, **result_bc}
    finally:
        for container in reversed(owned):
            actual = subprocess.run(
                [
                    "docker",
                    "inspect",
                    "--format",
                    f'{{{{index .Config.Labels "{OWNER_LABEL}"}}}}',
                    container,
                ],
                capture_output=True,
                text=True,
            )
            if actual.returncode == 0 and actual.stdout.strip() == suffix:
                subprocess.run(["docker", "rm", "--force", container], capture_output=True)
        if created_network:
            actual = subprocess.run(
                [
                    "docker",
                    "network",
                    "inspect",
                    "--format",
                    f'{{{{index .Labels "{OWNER_LABEL}"}}}}',
                    network,
                ],
                capture_output=True,
                text=True,
            )
            if actual.returncode == 0 and actual.stdout.strip() == suffix:
                subprocess.run(["docker", "network", "rm", network], capture_output=True)
        for tag in built_tags:
            subprocess.run(["docker", "image", "rm", tag], capture_output=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--probe-intake", metavar="HOST")
    args = parser.parse_args()
    if args.probe_intake:
        _probe_create_intake(args.probe_intake)
    else:
        run()
