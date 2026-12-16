"""The published Gen 1 form sends the kebele's short name ("1"); the enricher turns it into the
Master Data kebele id, as Gen 1 showed it. Master Data is patched, so no platform is needed."""
import sys
import types
from unittest.mock import MagicMock, patch

try:
    import openg2p_registry_core  # noqa: F401
except ImportError:  # run without the platform: stand in for the two modules the enricher imports
    core = types.ModuleType("openg2p_registry_core")
    interfaces = types.ModuleType("openg2p_registry_core.interfaces")
    interfaces.G2PPayloadEnricherInterface = object
    helpers = types.ModuleType("openg2p_registry_core.helpers")
    master_data = types.ModuleType("openg2p_registry_core.helpers.master_data")
    master_data.MasterDataClient = type("MasterDataClient", (), {"get_component": staticmethod(lambda: None)})
    core.interfaces, core.helpers, helpers.master_data = interfaces, helpers, master_data
    sys.modules.update({"openg2p_registry_core": core, "openg2p_registry_core.interfaces": interfaces,
                        "openg2p_registry_core.helpers": helpers,
                        "openg2p_registry_core.helpers.master_data": master_data})

from openg2p_registry_farmer_extension.odk import enricher  # noqa: E402


def unit(level, parent, name):
    return {"level_mnemonic": level, "level_value_mnemonic": name, "parent_level_value_id": parent}


UNITS = {
    "ET14": unit("region", None, "Addis Ababa"), "ET1401": unit("zone", "ET14", "Gulele Subcity"),
    "140101": unit("woreda", "ET1401", "Wereda 01"), "140102": unit("woreda", "ET1401", "Wereda 02"),
    "140101101001": unit("kebele", "140101", "1"),
    "140102101001": unit("kebele", "140102", "Ketena"), "140102101002": unit("kebele", "140102", "Ketena"),
    "120201101002": unit("kebele", "120201", "1"),
}
GULELE = {"region": "ET14", "zone": "ET1401", "woreda": "140101", "kebele": "1",
          "woreda_code_pick": "Gulele Sub City", "woreda_code": "Gulele Sub City"}


def test_the_short_name_under_the_woreda_is_its_master_data_id():
    assert enricher.kebele_id(GULELE, UNITS) == "140101101001"


def test_the_same_name_under_another_woreda_is_that_woredas_kebele():
    assert enricher.kebele_id(GULELE | {"woreda": "120201"}, UNITS) == "120201101002"


def test_an_ambiguous_or_unknown_name_stays_as_sent():
    assert enricher.kebele_id(GULELE | {"woreda": "140102", "kebele": "Ketena"}, UNITS) == "Ketena"
    assert enricher.kebele_id(GULELE | {"kebele": "Abo"}, UNITS) == "Abo"
    assert enricher.kebele_id(GULELE | {"woreda": "999999"}, UNITS) == "1"


def test_a_full_id_passes_through():
    assert enricher.kebele_id(GULELE | {"kebele": "140101101001"}, UNITS) == "140101101001"


def test_the_forms_own_code_is_preferred_when_master_data_has_it():
    assert enricher.kebele_id(GULELE | {"kebele_code": "140102101001"}, UNITS) == "140102101001"
    assert enricher.kebele_id(GULELE | {"kebele_code": "none", "kebele_code_auto": "140102101001"}, UNITS) == "140102101001"


def test_nothing_is_resolved_when_master_data_cannot_be_read():
    assert enricher.kebele_id(GULELE, {}) == "1"
    with patch("openg2p_registry_core.helpers.master_data.MasterDataClient.get_component",
               side_effect=RuntimeError("down"), create=True):
        assert enricher.geo_units() == {}


def test_the_enricher_sends_the_gulele_kebele_as_its_id():
    data = {"meta": {"instanceID": "uuid:k"}, "basic_info": {"locale_info": dict(GULELE)}}
    models = types.SimpleNamespace(G2PRegisterFarmer=MagicMock())  # the platform's tables are not needed here
    with patch.object(enricher, "geo_units", return_value=UNITS), patch.object(enricher, "already_received", return_value=None), \
            patch.dict(sys.modules, {"openg2p_registry_farmer_extension.register_domain.models": models}):
        out = enricher.OdkToFarmerIntakeEnricher().enrich(data, MagicMock())
    row = out["oan_intake_sections"]["farmer_location"][0]
    assert row["geo_lowest_level_value_id"] == "140101101001"
    assert data["basic_info"]["locale_info"]["kebele"] == "1"  # the submission itself is not changed
