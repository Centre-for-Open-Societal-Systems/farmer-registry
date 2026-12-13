"""Check dependencies in the platform seed runner's lexical file order."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "farmer-extension/tests"))
import definitions  # noqa: E402


EXTENSION = (
    Path(__file__).resolve().parents[2]
    / "farmer-extension/src/openg2p_registry_farmer_extension"
)


def test_site_configuration_runs_after_base_metadata():
    root = EXTENSION / "meta_data"
    paths = sorted(path.relative_to(root).as_posix() for path in root.rglob("*.sql"))
    base = [path for path in paths if not path.startswith("site-configuration/")]
    site = [path for path in paths if path.startswith("site-configuration/")]

    assert base and site
    assert paths == base + site
    assert site.index("site-configuration/87_zz_codelist_codes.sql") < site.index(
        "site-configuration/88_readable_text_checks.sql"
    )


def test_the_normal_and_migration_intake_forms_show_the_same_sections():
    """The migration form is the normal one plus the data migration related fields; both are rows."""
    normal = definitions.attached("a1a4d25a-1cd4-4356-abac-72482721")
    migration = definitions.attached("b447ab26-cef8-4fee-b7d6-b9165c066da3")
    assert migration == normal + ["farmer_data_migration"] and "farmer_data_migration" not in normal


def test_approval_seed_runs_in_dependency_order():
    root = EXTENSION / "awe_meta_data"
    paths = sorted(path.relative_to(root).as_posix() for path in root.rglob("*.sql"))

    assert paths == [
        "10_approval_policy.sql",
        "20_approval_stage.sql",
        "30_approver_rule.sql",
        "50_either_officer_or_admin.sql",
        "60_pula_approver.sql",
        "61_nrlais_approver.sql",
        "62_nidp_approver.sql",
        "70_staff_role_approvers.sql",
    ]
    assert (root / "40_callback_secret.sql.tpl").is_file()
