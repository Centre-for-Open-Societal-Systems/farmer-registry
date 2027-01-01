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
  - Verifies no column or widget/column-key named ``farmer_reference`` exists,
    and prints any remaining ``farmer_reference*`` metadata entries (for
    example the detached ODK section or the outgestion event model).
  - Verifies the registry-side approval policy bindings in
    ``g2p_registry_awe_policy_configurations`` and records whether the AWE
    policy tables live in this database or in the separate AWE database.
  - Verifies a synthetic farmer intake submission and farmer intake row can be
    created via the staff-api image's ORM models (rolled back).

Does not connect to any existing environment, cluster, or database.
"""
from __future__ import annotations

import argparse
import importlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import uuid

ROOT = Path(__file__).resolve().parents[2]
DATABASE = "clean_install"
OWNER_LABEL = "oan.farmer.clean-install.owner"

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

        return _check_part_a(psql, api_image, seed_image, network, database, suffix, owned)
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
