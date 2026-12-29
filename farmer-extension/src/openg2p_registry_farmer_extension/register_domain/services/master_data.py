"""The Master Data reads of this extension, through the platform's client.

Platform 1.3 replaced `helpers.master_data.MasterDataClient` with a client of Master Data's
/catalogue API (`helpers.master_data_client`). This class gives the same answers as the old
client did, so the checks in coded_values.py and derivations.py stay as they are.
"""


def _platform_client():
    from openg2p_registry_core.helpers import get_master_data_client

    return get_master_data_client()


class MasterDataReads:
    async def _post(self, path, payload=None, pagination=None) -> dict:
        """The active values of one list. The platform client reads every page and caches them."""
        if path != "/attributes/get_attribute_values":
            raise ValueError(f"Unsupported Master Data read: {path}")
        from openg2p_registry_core.helpers import MasterDataNotFound

        attribute = payload["attribute_id"]
        try:
            snapshot = await _platform_client().list_values(attribute)
        except MasterDataNotFound:
            return {"attribute_values": []}
        return {"attribute_values": [
            {"attribute_id": attribute, "value_code": value.get("value_code"), "value_display": value.get("display")}
            for value in snapshot.values]}

    async def geo_unit(self, unit_id: str):
        """The place with its ancestors, cached by the platform client; None when Master Data does not know it."""
        return await _platform_client().geo_unit(unit_id)

    async def get_geo_hierarchy(self, level_value_id: str) -> dict | None:
        """The unit and its ancestors, top level first; None when Master Data does not know it."""
        chain = await _platform_client().geo_unit(level_value_id)
        if chain is None:
            return None
        return {"hierarchy": [
            {"level_mnemonic": unit.level_mnemonic or "", "level_value_mnemonic": unit.name or "",
             "level_value_id": unit.unit_id}
            for unit in chain.units]}
