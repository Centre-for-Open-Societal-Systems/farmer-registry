"""The farmer photo's URL is added to the results of the platform's partner search step."""
import asyncio
import sys
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

pytest.importorskip("openg2p_registry_partner_api")

import openg2p_registry_farmer_extension

# As the platform does at start-up: the partner API imports the extension by this name.
sys.modules.setdefault("openg2p_registry_extensions", openg2p_registry_farmer_extension)

from openg2p_registry_core.services.g2p_document_service import G2PDocumentService
from openg2p_registry_partner_api.search.dci.services.g2p_dci_service import G2PDciService

from openg2p_fastapi_common import context
from openg2p_registry_farmer_extension.register_domain.services import dci_photo


def test_a_search_result_gets_the_photo_url(monkeypatch):
    record = {"record_image_document_id": "doc-1"}
    page = SimpleNamespace(records=[record])
    asked = []

    async def search(self, criteria):
        asked.append(criteria)
        return page

    monkeypatch.setattr(G2PDciService, "_register_search", search)
    session = MagicMock(__aenter__=AsyncMock(), __aexit__=AsyncMock(return_value=False))
    monkeypatch.setattr(context, "get_async_session_maker", lambda: lambda: session)
    documents = SimpleNamespace(get_document_urls=AsyncMock(return_value={"doc-1": "http://store/documents/a"}))
    monkeypatch.setattr(G2PDocumentService, "get_component", classmethod(lambda cls: documents))

    assert dci_photo.install_search_image_urls() is G2PDciService
    assert asyncio.run(G2PDciService._register_search(None, "criteria")) is page
    assert asked == ["criteria"]
    assert record["record_image_url"] == "http://store/documents/a"
