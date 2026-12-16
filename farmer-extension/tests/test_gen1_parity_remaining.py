"""Gen 1 parity: family counts per farmer, empty member entries, location names
from Master Data, one household for a submission's farmers and the reason a
draft was held."""

import asyncio
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from openg2p_registry_farmer_extension.odk.transform import intake_sections

from test_odk_mapping import example


def test_every_farmer_keeps_their_own_family_counts():
    data = example()
    data["socio_economic_data"] |= {"size_of_family": "6", "number_of_males_in_family": "3",
                                    "number_of_females_in_family": "3", "number_of_children_in_family": "2"}
    socio = intake_sections(data)["farmer_socio_economic_health"][0]
    assert (socio["family_size"], socio["family_male_members"], socio["family_female_members"],
            socio["family_children"]) == (6, 3, 3, 2)


def test_an_empty_member_entry_is_not_a_member():
    data = example()
    data["household_questions"] = {}
    data["other_hh_members"] = {"other_hh_members_repeat": [{"name": None, "member_gender": None}]}
    assert intake_sections(data)["hh_members"] == []


_UNITS = (("COUNTRY", "ET", "Ethiopia"), ("REGION", "ET14", "Addis Ababa"), ("ZONE", "ET1401", "Gulele Subcity"),
          ("WOREDA", "140101", "Wereda 01"), ("KEBELE", "140101101001", "1"))
_INDEX = {unit: {"level_mnemonic": level, "level_value_id": unit, "level_value_mnemonic": name,
                 "parent_level_value_id": _UNITS[position - 1][1] if position else None}
          for position, (level, unit, name) in enumerate(_UNITS)}


def _derive(record):
    """Through the platform's own Master Data client; only its read is replaced."""
    from openg2p_registry_core.helpers.master_data import MasterDataClient

    from openg2p_registry_farmer_extension.register_domain.services import derivations

    with patch.object(MasterDataClient, "_load_geo_index", AsyncMock(return_value=_INDEX)):
        asyncio.run(derivations.FarmerDerivations().derive([record]))
    return record


def test_location_names_and_parents_come_from_master_data():
    record = _derive({"geo_lowest_level_value_id": "140101101001", "geo_code_hierarchy_json": json.dumps(
        {"hierarchy": [{"level_mnemonic": "WOREDA", "level_value_id": "999999",
                        "level_value_mnemonic": "999999"}]})})
    assert (record["region_name"], record["zone_name"], record["woreda_name"], record["kebele_name"]) == (
        "Addis Ababa", "Gulele Subcity", "Wereda 01", "1")
    assert [u["level_value_id"] for u in json.loads(record["geo_code_hierarchy_json"])["hierarchy"]] == [
        "ET", "ET14", "ET1401", "140101", "140101101001"]


def test_an_unknown_location_is_left_as_sent():
    sent = {"hierarchy": [{"level_mnemonic": "REGION", "level_value_id": "X", "level_value_mnemonic": "X"}]}
    record = _derive({"geo_lowest_level_value_id": "X", "geo_code_hierarchy_json": sent})
    assert record["geo_code_hierarchy_json"] == sent and record["region_name"] == "X"


def test_a_submission_response_carries_the_reason_it_was_held():
    from openg2p_registry_core.schemas import intake_form, register_payload

    from openg2p_registry_farmer_extension.register_domain.services.review_reason import install

    install()
    for module in (intake_form, register_payload):
        assert "remarks" in module.SubmissionResponsePayload.model_fields
    built = register_payload.SubmissionResponsePayload.model_construct(remarks="Phone number: 12")
    assert built.remarks == "Phone number: 12"


def test_the_reason_reaches_the_response_envelope():
    from openg2p_registry_core.schemas import register_payload, register_response

    from openg2p_registry_farmer_extension.register_domain.services.review_reason import install

    install()
    envelope = [value for value in vars(register_response).values() if isinstance(value, type)
                and getattr(value, "model_fields", {}).get("response_payload") is not None
                and "Optional[openg2p_registry_core.schemas.register_payload.SubmissionResponsePayload]"
                in str(value.model_fields["response_payload"].annotation).replace("typing.", "")]
    payload = register_payload.SubmissionResponsePayload.model_construct(remarks="Phone number: 12")
    for model in envelope:
        dumped = model.model_construct(response_payload=payload).model_dump(warnings=False)
        assert dumped["response_payload"]["remarks"] == "Phone number: 12"
    assert "remarks" in register_payload.SubmissionResponsePayload.model_json_schema()["properties"]


def test_the_reason_is_returned_only_while_the_form_is_a_draft():
    from openg2p_registry_farmer_extension.register_domain.services.review_reason import reason_to_return

    assert reason_to_return(SimpleNamespace(draft_status="DRAFT", remarks="why")) == "why"
    assert reason_to_return(SimpleNamespace(draft_status="FINAL", remarks="why")) is None


def test_the_reason_is_in_the_response_the_api_serves():
    from openg2p_registry_core.schemas import intake_form

    from openg2p_registry_farmer_extension.register_domain.services.review_reason import install

    install()
    payload = intake_form.SubmissionResponsePayload.model_construct(remarks="Phone number: 12")
    body = intake_form.SubmissionResponseBody.model_construct(response_payload=payload)
    served = intake_form.SubmissionResponse.model_construct(response_body=body).model_dump(warnings=False)
    assert served["response_body"]["response_payload"]["remarks"] == "Phone number: 12"
    schema = intake_form.SubmissionResponse.model_json_schema()
    assert "remarks" in schema["$defs"]["SubmissionResponsePayload"]["properties"]
