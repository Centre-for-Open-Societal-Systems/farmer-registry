from pathlib import Path


EXTENSION = Path(__file__).resolve().parents[1] / "src" / "openg2p_registry_farmer_extension"


def test_changed_id_trigger_skips_farmer_without_a_national_id():
    sql = (EXTENSION / "data_migrations" / "67_fayda_id_changed.sql").read_text(encoding="utf-8")
    trigger = sql.split("CREATE OR REPLACE FUNCTION public.oan_fayda_id_changed()", 1)[1].split("END $$;", 1)[0]

    no_national_id_guard = (
        "IF regexp_replace(coalesce(NEW.foundational_id, ''), '\\s', '', 'g') = ''\n"
        "     AND regexp_replace(coalesce(NEW.fin, ''), '\\s', '', 'g') = '' THEN\n"
        "    RETURN NEW;\n  END IF;"
    )
    assert no_national_id_guard in trigger
    assert trigger.index(no_national_id_guard) < trigger.index("NEW.fayda_response := 'ID_CHANGED'")


def test_id_changed_code_has_a_readable_translation():
    sql = (EXTENSION / "meta_data" / "registry-configurations" / "registry_languages.sql").read_text(
        encoding="utf-8"
    )

    assert '"ID_CHANGED": "The national ID changed and needs to be checked again."' in sql
