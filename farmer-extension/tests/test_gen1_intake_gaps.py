"""Gen 1 intake gaps: is_farmer, the joiner's relationship to the head, the land's
kebele name and no invented crop end use."""

import asyncio

from openg2p_registry_farmer_extension.odk.transform import intake_sections

from definitions import master_data_places
from test_odk_mapping import example


def test_an_odk_farmer_is_a_farmer_so_the_farming_type_shows():
    assert intake_sections(example())["farmer_socio_economic_health"][0]["is_farmer"] is True


def test_no_crop_end_use_is_made_up():
    data = example()
    data["crop_information"] = {"crop_repeat": [{"crop_name_rep": "maize"}]}
    assert "end_use" not in intake_sections(data)["farmer_crops_intake"][0]


def test_a_farmer_joining_a_household_keeps_their_relationship_to_the_head():
    data = example()
    data["household_questions"] = {"household_head": "no", "head_registered": "yes",
                                   "relationship_with_head": "Wife"}
    data["matched_household_id"] = "household-1"
    lookup = intake_sections(data)["farmer_household_lookup"][0]
    assert lookup["relationship_to_head"] == "Wife - Head"
    assert lookup["link_internal_record_id"] == "household-1"


def test_a_head_has_no_relationship_to_the_head():
    data = example()
    data["household_questions"] = {"household_head": "yes", "relationship_with_head": "Wife"}
    assert "relationship_to_head" not in intake_sections(data)["farmer_household_lookup"][0]


def test_the_relationship_is_a_farmer_field_checked_against_its_list():
    from openg2p_registry_farmer_extension.register_domain.models import G2PIntakeFormFarmer
    from openg2p_registry_farmer_extension.register_domain.services.coded_values import CHOICES

    assert "relationship_to_head" in G2PIntakeFormFarmer.__table__.columns
    assert CHOICES["relationship_to_head"][0] == "RELATIONSHIP_TO_HEAD"


def test_the_gps_accuracy_is_kept_with_the_farmer():
    from openg2p_registry_farmer_extension.register_domain.models import G2PIntakeFormFarmer, G2PRegisterFarmer

    data = example()
    data["farmer_location"] = {"location": "9.03 38.74 2350 4.5"}
    location = intake_sections(data)["farmer_location"][0]
    assert (location["latitude"], location["altitude"], location["accuracy"]) == (9.03, 2350.0, 4.5)
    assert "accuracy" in G2PIntakeFormFarmer.__table__.columns
    assert "accuracy" in G2PRegisterFarmer.__table__.columns


def _land(kebele):
    from openg2p_registry_farmer_extension.register_domain.services import derivations

    record = {"land_kebele": kebele}
    with master_data_places(derivations, [("kebele", "140101101001", "Kebele Ten")]):
        asyncio.run(derivations.LandDerivations().derive([record]))
    return record["land_kebele"]


def test_a_land_kebele_code_is_saved_as_its_name():
    assert _land("140101101001") == "Kebele Ten"


def test_a_typed_or_unknown_kebele_is_left_as_sent():
    assert [_land(value) for value in ("Abo", "1", "999999999999", None)] == ["Abo", "1", "999999999999", None]
