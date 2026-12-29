"""The seeded definitions (meta_data/register-metadata and registry_languages.sql), read
from the SQL so tests can check them without a database."""
import json
import re
from contextlib import contextmanager
from functools import cache
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

META = Path(__file__).resolve().parents[1] / "src/openg2p_registry_farmer_extension/meta_data"
JSON_COLUMNS = {"section_ui_schema", "deduplicate_schema", "search_result_schema", "filter_schema",
                "core_translation", "domain_translation"}
_VALUE = re.compile(r"\s*('(?:[^']|'')*'|[^,()']+)\s*([,)])", re.S)


@cache
def _rows(name: str) -> tuple:
    folder = "registry-configurations" if name == "registry_languages" else "register-metadata"
    sql = (META / folder / f"{name}.sql").read_text(encoding="utf-8")
    head = re.search(r"INSERT INTO [^(]*\(([^)]*)\) VALUES\n", sql)
    columns = [column.strip().strip('"') for column in head.group(1).split(",")]
    rows, at = [], head.end()
    while at < len(sql) and sql[at] == "(":
        at, values = at + 1, []
        while True:
            found = _VALUE.match(sql, at)
            text, end, at = found.group(1).strip(), found.group(2), found.end()
            if text.startswith("'"):
                text = text[1:-1].replace("''", "'")
            values.append(None if found.group(1).strip() == "NULL" else text)
            if end == ")":
                break
        rows.append(dict(zip(columns, values, strict=True)))
        at += len(",\n") if sql.startswith(",\n", at) else 0
    return tuple(rows)


def rows(name: str) -> list[dict]:
    """The rows of one definition table, JSON columns parsed (a fresh copy each call)."""
    return [{key: json.loads(value) if key in JSON_COLUMNS and value else value for key, value in row.items()}
            for row in _rows(name)]


def sections() -> dict[str, dict]:
    return {row["section_id"]: row for row in rows("g2p_register_sections")}


def section(section_id: str) -> dict:
    return sections()[section_id]


def register(register_id: str, table: str = "g2p_register_definitions") -> dict:
    return next(row for row in rows(table) if row["register_id"] == register_id)


def translations() -> dict[str, str]:
    return next(row for row in rows("registry_languages") if row["language_code"] == "en")["domain_translation"]


def attached(tab_id: str, table: str = "g2p_intake_form_ui_tab_sections") -> list[str]:
    """The section ids of a tab, in the order shown."""
    found = [row for row in rows(table) if row["tab_id"] == tab_id]
    return [row["section_id"] for row in sorted(found, key=lambda row: int(row["section_order"]))]


def widgets(node):
    """Every widget and table column under a section schema."""
    if isinstance(node, dict):
        if "widget-id" in node or "column-key" in node:
            yield node
        node = node.values()
    if not isinstance(node, (str, int, float, type(None))):
        for item in node:
            yield from widgets(item)


class FakeMasterData:
    """The two reads of the platform's Master Data client that the extension makes.
    `lists` is {list: {code: text}}; `units` the ids of the places in use."""

    def __init__(self, lists=None, units=()):
        self.lists, self.units, self.calls = lists or {}, set(units), 0

    async def list_values(self, list_code):
        from openg2p_registry_core.helpers import MasterDataNotFound

        self.calls += 1
        if list_code not in self.lists:
            raise MasterDataNotFound("G2P-CAT-404", f"list not found: {list_code}")
        return SimpleNamespace(values=[{"value_code": code, "display": text}
                                       for code, text in self.lists[list_code].items()])

    async def geo_unit(self, unit_id):
        return SimpleNamespace(active=True) if unit_id in self.units else None

    async def _post(self, path, payload=None, pagination=None):
        from openg2p_registry_core.helpers import MasterDataNotFound

        if path != "/attributes/get_attribute_values":
            raise ValueError(f"Unsupported Master Data read: {path}")
        try:
            values = await self.list_values(payload["attribute_id"])
        except MasterDataNotFound:
            return {"attribute_values": []}
        return {"attribute_values": [
            {"value_code": value["value_code"], "value_display": value["display"]}
            for value in values.values
        ]}

    async def _load_geo_index(self):
        return {unit: {"level": "kebele"} for unit in self.units}


@contextmanager
def master_data_places(derivations, places):
    """Master Data holding one chain of places, (level, id, name) top down, read through the
    platform's own hierarchy of a unit."""
    from openg2p_registry_core.helpers import set_master_data_client
    from openg2p_registry_core.services.g2p_geo_hierarchy_service import G2PGeoHierarchyService

    ids = [unit for _, unit, _ in places]

    class Client:
        async def geo_unit(self, unit_id):
            if unit_id not in ids:
                return None
            units = [SimpleNamespace(unit_id=unit, name=name, level_mnemonic=level)
                     for level, unit, name in places[:ids.index(unit_id) + 1]]
            return SimpleNamespace(active=True, units=units)

    # The service's cache needs a running application; its read of the catalogue does not.
    service = SimpleNamespace(get_geo_hierarchy=G2PGeoHierarchyService._hierarchy_from_api)
    previous = set_master_data_client(Client())
    try:
        with patch.object(derivations, "_geo_service", lambda: service):
            yield
    finally:
        set_master_data_client(previous)
