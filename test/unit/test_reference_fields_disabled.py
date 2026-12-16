"""The ODK survey ID and the import source are shown only when set, and then cannot be typed in.

The staff UI's widget library (@openg2p/registry-widgets, the version the staff-ui image builds: 1.1.9-dev.17)
disables a text input when its `widget-readonly` is true or when a `disable` rule matches
(`disabled: !isEnabled || widget-readonly`, `evaluateWidgetConditions`). New Dev showed both inputs editable on an
ODK-made intake, so the rule is carried as well: `show` and `disable` decide different things (visible and enabled),
so they do not override each other.
"""

import test_sample_required_fields as seeded

REGISTER = "a1a4d25a-1cd4-4356-abac-985a0b3c6bcd"


def widgets(node):
    if isinstance(node, dict):
        if "widget-id" in node:
            yield node
        for value in node.values():
            yield from widgets(value)
    elif isinstance(node, list):
        for value in node:
            yield from widgets(value)


def test_reference_fields_show_and_disable_when_set():
    row = next(r for r in seeded.insert_rows("g2p_register_sections") if r[1] == "farmer_reference_id")
    found = {w["widget-id"]: w for w in widgets(row[10])}
    assert set(found) == {"odk_farmer_id", "import_source"}
    for field, widget in found.items():
        condition = {"field": f"{REGISTER}.{field}", "operator": "notEmpty"}
        assert widget["widget-readonly"] is True and not widget.get("widget-required")
        assert widget["widget-data-options"]["actions"] == [
            {"action": "show", "condition": condition}, {"action": "disable", "condition": condition}]
