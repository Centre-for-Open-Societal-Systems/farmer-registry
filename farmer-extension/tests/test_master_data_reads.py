"""The extension's Master Data reads over the platform's catalogue client (register_domain/services/master_data.py)."""

import asyncio

import pytest
from openg2p_registry_core.helpers import MasterDataNotFound
from openg2p_registry_core.helpers.master_data_client import GeoChain, GeoUnitView, ListSnapshot

from openg2p_registry_farmer_extension.register_domain.services import coded_values, derivations, master_data


class _Platform:
    version, geo_reads = 1, 0

    async def list_values(self, list_code):
        if list_code != "GENDER":
            raise MasterDataNotFound("G2P-CAT-404", list_code)
        return ListSnapshot("GENDER", "GENDER", 1, ({"value_code": "MALE", "display": "Male"},))

    async def geo_version(self):
        return self.version

    async def geo_units(self, version=None):
        self.geo_reads += 1
        return [{"unit_id": "ET"}, {"unit_id": "ET14"}]

    async def geo_unit(self, unit_id):
        if unit_id != "ET14":
            return None
        return GeoChain(1, (GeoUnitView("ET", "Ethiopia", "0", "COUNTRY", None),
                            GeoUnitView("ET14", "Addis Ababa", "1", "REGION", "ET")))


@pytest.fixture
def platform(monkeypatch):
    client = _Platform()
    monkeypatch.setattr(master_data, "_platform_client", lambda: client)
    monkeypatch.setattr(master_data, "_geo_index", None)
    monkeypatch.setattr(coded_values, "_cache", {})
    monkeypatch.setattr(coded_values, "_down_until", 0.0)
    return client


def test_a_list_is_read_and_an_unknown_one_does_not_mark_master_data_down(platform):
    assert asyncio.run(coded_values.master_data_lists(["NO_SUCH_LIST", "GENDER"])) == {"GENDER": {"MALE": "Male"}}


def test_the_location_ids_are_read_once_per_geography_version(platform):
    assert asyncio.run(coded_values.known_location_ids()) == {"ET", "ET14"}
    asyncio.run(coded_values.known_location_ids())
    assert platform.geo_reads == 1
    platform.version = 2
    asyncio.run(coded_values.known_location_ids())
    assert platform.geo_reads == 2


def test_the_hierarchy_is_top_level_first(platform):
    client = derivations._geo_client()
    assert asyncio.run(client.get_geo_hierarchy("ET14")) == {"hierarchy": [
        {"level_mnemonic": "COUNTRY", "level_value_mnemonic": "Ethiopia", "level_value_id": "ET"},
        {"level_mnemonic": "REGION", "level_value_mnemonic": "Addis Ababa", "level_value_id": "ET14"}]}
    assert asyncio.run(client.get_geo_hierarchy("XX")) is None
