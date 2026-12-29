from pathlib import Path


EXTENSION = Path(__file__).resolve().parents[1] / "src" / "openg2p_registry_farmer_extension"


def test_id_changed_code_has_a_readable_translation():
    sql = (EXTENSION / "meta_data" / "registry-configurations" / "registry_languages.sql").read_text(
        encoding="utf-8"
    )

    assert '"ID_CHANGED": "The national ID changed and needs to be checked again."' in sql


def test_read_only_fayda_response_uses_a_code_label_widget():
    metadata = (EXTENSION / "meta_data" / "register-metadata" / "g2p_register_sections.sql").read_text(
        encoding="utf-8"
    )
    start = metadata.index('"widget-id": "national_id_fayda_response"')
    widget_start = metadata.rfind('"widget": "', 0, start)
    widget_end = metadata.index('"widget-id":', start + len('"widget-id": "national_id_fayda_response"'))
    widget = metadata[widget_start:widget_end]

    assert '"widget": "select"' in widget
    assert '"label": "ID_CHANGED", "value": "ID_CHANGED"' in widget
    assert '"widget-readonly": true' in widget
    languages = (EXTENSION / "meta_data" / "registry-configurations" / "registry_languages.sql").read_text(
        encoding="utf-8"
    )
    for code in ("BAD_FORMAT", "NIDP_ERROR", "NO_STATUS", "PROCESSING", "PROCESSED", "REJECTED", "FAILED"):
        label = f"fayda_response_{code}"
        assert f'"label": "{label}", "value": "{code}"' in widget
        assert f'"{label}": "{code}"' in languages
