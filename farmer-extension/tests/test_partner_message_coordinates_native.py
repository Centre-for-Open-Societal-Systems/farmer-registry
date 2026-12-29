"""PostgreSQL acceptance for rendered DCI coordinates through native intake save."""
import importlib
import json
import os
import unittest
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from jinja2 import Environment
from sqlalchemy import select


@unittest.skipUnless(os.environ.get("FARMER_TEST_DATABASE_URL"), "Requires isolated PostgreSQL")
class PartnerMessageCoordinatesNativeTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.fixture = importlib.import_module("native_db_fixture").NativeDbFixture()
        await self.fixture.asyncSetUp()
        from openg2p_fastapi_common.context import async_session_maker, dbengine
        from openg2p_registry_core.models import G2PIntakeFormDefinition, G2PIntakeFormUITab, G2PIntakeFormUITabSection
        from openg2p_registry_core.services.intake_form_data_service import G2PIntakeFormDataService
        self.service = G2PIntakeFormDataService.get_component() or G2PIntakeFormDataService()
        self.previous_engine = dbengine.get()
        dbengine.set(self.fixture.engine)
        # The platform keeps its session factory; without this it would still use the previous test's database.
        async_session_maker.set(None)
        # The default reference can repeat for drafts saved in the same second.
        references = patch("openg2p_registry_core.helpers.application_reference_generator.generate_application_reference",
                           side_effect=lambda now=None: "TEST-" + uuid4().hex[:12].upper())
        references.start()
        self.addCleanup(references.stop)
        async with self.fixture.sessions.begin() as session:
            session.add_all([
                G2PIntakeFormDefinition(form_id="form", register_id=self.fixture.farmer_id, form_mnemonic="synthetic",
                                        number_of_verifications=0, used_only_in_ingestion_pipeline=False),
                G2PIntakeFormUITab(tab_id="tab", form_id="form", tab_label="Synthetic", tab_order=1)])
            await session.flush()
            session.add(G2PIntakeFormUITabSection(tab_section_id="b1", tab_id="tab",
                                                  section_id=self.fixture.section_id, section_order=1))

    async def asyncTearDown(self):
        from openg2p_fastapi_common.context import async_session_maker, dbengine
        dbengine.set(self.previous_engine)
        async_session_maker.set(None)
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

    async def test_location_hierarchy_and_languages_save_and_read(self):
        from openg2p_registry_core.services import G2PGeoHierarchyService
        models = importlib.import_module("openg2p_registry_extensions.register_domain.models")
        hierarchy = {"hierarchy": [
            {"level_mnemonic": level, "level_value_mnemonic": name, "level_value_id": level + "-test"}
            for level, name in (("region", "Oromia"), ("zone", "East Shewa"),
                                ("woreda", "Ada"), ("kebele", "Dire 01"))]}
        with patch.object(G2PGeoHierarchyService, "get_geo_hierarchy_sync", return_value=hierarchy):
            async with self.fixture.sessions.begin() as session:
                saved = await self.service.save_intake_form_submission_with_session(
                    submission_id=None, section_id=self.fixture.section_id,
                    section_payload=[{"latitude": 0, "longitude": 38.7469,
                                      "language_spoken": "Amharic", "local_language": "Afaan Oromoo",
                                      "geo_lowest_level_value_id": "kebele-test"}],
                    section_register_id=self.fixture.farmer_id, form_id="form", register_id=self.fixture.farmer_id,
                    created_by="tester", session=session)
                row = (await session.execute(select(models.G2PIntakeFormFarmer).where(
                    models.G2PIntakeFormFarmer.submission_id == saved.submission_id))).scalar_one()
                record_id = row.internal_record_id
                self.assertEqual(row.geo_code_hierarchy_json, hierarchy)
                self.assertEqual((row.region_name, row.zone_name, row.woreda_name, row.kebele_name),
                                 ("Oromia", "East Shewa", "Ada", "Dire 01"))
                self.assertEqual((row.language_spoken, row.local_language), ("Amharic", "Afaan Oromoo"))
                self.assertEqual((row.latitude, row.longitude), (0, 38.7469))

                await self.service.save_intake_form_submission_with_session(
                    submission_id=saved.submission_id, section_id=self.fixture.section_id,
                    section_payload=[{"internal_record_id": record_id, "first_name": "Synthetic"}],
                    section_register_id=self.fixture.farmer_id, form_id="form", register_id=self.fixture.farmer_id,
                    created_by="tester", session=session)
                submission_id = saved.submission_id
        submission = await self.service.get_intake_form_submission(submission_id)
        location = next(record for section in submission.section_payloads for record in section.records
                        if section.section_register_id == self.fixture.farmer_id)
        self.assertEqual(location["geo_code_hierarchy_json"], hierarchy)
        self.assertEqual((location["region_name"], location["zone_name"],
                          location["woreda_name"], location["kebele_name"]),
                         ("Oromia", "East Shewa", "Ada", "Dire 01"))
        self.assertEqual((location["language_spoken"], location["local_language"]),
                         ("Amharic", "Afaan Oromoo"))
        self.assertEqual((location["latitude"], location["longitude"]), (0, 38.7469))
