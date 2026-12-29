import json
from pathlib import Path

import pytest
from jinja2 import Environment


TEMPLATE = Path(__file__).resolve().parents[1] / "src/openg2p_registry_farmer_extension/templates/dci_to_openg2p_farmer.json.j2"


def render(expanded):
    return json.loads(Environment().from_string(TEMPLATE.read_text(encoding="utf-8")).render(expanded=expanded))


@pytest.mark.parametrize("value,expected", [
    (None, None), ("", None), ("   ", None), ("broken", None), ("nan", None),
    ("inf", None), (True, None), (False, None), (0, 0.0), ("0", 0.0),
    (" 9.01 ", 9.01), (9.01, 9.01), (-1.2, -1.2), ("1.2.3", None), ("²", None),
])
def test_partner_coordinates_are_json_numbers_or_null(value, expected):
    out = render({"farm_details": [{"land_size": value, "place": {"geo": {"latitude": value, "longitude": value}}}]})
    location = out["farmer_location"][0]
    land = out["farmer_land"][0]
    assert location["latitude"] == location["longitude"] == expected
    assert land["latitude"] == land["longitude"] == expected
    assert land["land_size"] is None  # not taken from the message
