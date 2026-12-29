"""PostgreSQL acceptance for rendered DCI coordinates through native intake save."""
import importlib
import json
import os
import unittest
from pathlib import Path

from jinja2 import Environment
from sqlalchemy import select


@unittest.skipUnless(os.environ.get("FARMER_TEST_DATABASE_URL"), "Requires isolated PostgreSQL")
class PartnerMessageCoordinatesNativeTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.fixture = importlib.import_module("native_db_fixture").NativeDbFixture()
        await self.fixture.asyncSetUp()
        from openg2p_fastapi_common.context import dbengine
        native = importlib.import_module("openg2p_registry_extensions.awe_proxy")
        self.service = native.G2PIntakeFormDataService.get_component()
        self.previous_engine = dbengine.get()
        dbengine.set(self.fixture.engine)

    async def asyncTearDown(self):
        from openg2p_fastapi_common.context import dbengine
        dbengine.set(self.previous_engine)
        await self.fixture.asyncTearDown()

    async def test_rendered_partner_coordinates_save(self):
        models = importlib.import_module("openg2p_registry_extensions.register_domain.models")
        template_path = Path(__file__).resolve().parents[1] / "src/openg2p_registry_farmer_extension/templates/dci_to_openg2p_farmer.json.j2"
        template = Environment().from_string(template_path.read_text(encoding="utf-8"))
        cases = [({}, None), ({"latitude": None, "longitude": None}, None),
                 ({"latitude": 9.01, "longitude": 38.74}, (9.01, 38.74)),
                 ({"latitude": "9.01", "longitude": "38.74"}, (9.01, 38.74)),
                 ({"latitude": 0, "longitude": 0}, (0, 0))]
        for geo, expected in cases:
            expanded = {"farm_details": [{"place": {"geo": geo}}]} if geo else {}
            rendered = json.loads(template.render(expanded=expanded))["farmer_location"]
            async with self.fixture.sessions.begin() as session:
                saved = await self.service.save_intake_form_submission_with_session(
                    submission_id=None, section_id=self.fixture.section_id, section_payload=rendered,
                    section_register_id=self.fixture.farmer_id, form_id="form", register_id=self.fixture.farmer_id,
                    created_by="tester", session=session)
                row = (await session.execute(select(models.G2PIntakeFormFarmer).where(
                    models.G2PIntakeFormFarmer.submission_id == saved.submission_id))).scalar_one()
                if expected is None:
                    self.assertIsNone(row.latitude)
                    self.assertIsNone(row.longitude)
                else:
                    self.assertEqual((row.latitude, row.longitude), expected)
