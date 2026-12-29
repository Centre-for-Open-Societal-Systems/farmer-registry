"""A disposable PostgreSQL schema with the native tables, for the metadata replay tests.

Not a test module (no test_ prefix). The tests that replay the register metadata build it with
``importlib.import_module("native_db_fixture").NativeDbFixture()`` and call asyncSetUp / asyncTearDown.
"""
import importlib
import os
import sys
import unittest
from uuid import uuid4

from sqlalchemy import text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

PACKAGE = os.environ.get("REGISTRY_EXTENSION_MODULE", "openg2p_registry_farmer_extension")
if os.environ.get("FARMER_TEST_DATABASE_URL"):
    # Standalone integration runner: don't initialize a second domain alias
    # merely because ordinary CI discovers this dependency-gated module.
    sys.modules["openg2p_registry_extensions"] = importlib.import_module(PACKAGE)
    importlib.import_module("openg2p_registry_staff_api.config").Settings.get_config()
    importlib.import_module("openg2p_registry_extensions.app").Initializer()
    from openg2p_fastapi_common.models import BaseORMModel
    from openg2p_registry_core.models import (G2PRegisterDefinition, G2PRegisterSection, G2PRegisterUITab,
                                             G2PRegisterUITabSection)


def drop_duplicate_indexes(metadata):
    """Keep one Index per name on each table before create_all.

    openg2p_registry_core's G2PRegister.__declare_last__ attaches its search_text and
    export_active indexes every time SQLAlchemy configures mappers, so a suite that maps
    its own classes would otherwise emit the same CREATE INDEX twice.
    """
    for table in metadata.tables.values():
        seen = set()
        for index in list(table.indexes):
            if index.name in seen:
                table.indexes.discard(index)
            else:
                seen.add(index.name)


@unittest.skipUnless(os.environ.get("FARMER_TEST_DATABASE_URL"), "Requires isolated PostgreSQL")
class NativeDbFixture(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        url = os.environ["FARMER_TEST_DATABASE_URL"]
        if not url.startswith("postgresql+asyncpg://"):
            self.fail("Native acceptance requires PostgreSQL")
        self.schema = "oan_ref_test_" + uuid4().hex
        control = create_async_engine(url)
        async with control.begin() as connection:
            await connection.execute(text("CREATE EXTENSION IF NOT EXISTS pg_trgm WITH SCHEMA public"))
            await connection.execute(text('CREATE SCHEMA "' + self.schema + '"'))
        await control.dispose()
        self.engine = create_async_engine(url, connect_args={"server_settings": {"search_path": self.schema + ",public"}},
                                          execution_options={"schema_translate_map": {None: self.schema}})
        self.sessions = async_sessionmaker(self.engine, expire_on_commit=False, autoflush=False)
        async with self.engine.begin() as connection:
            drop_duplicate_indexes(BaseORMModel.metadata)
            await connection.run_sync(BaseORMModel.metadata.create_all)
        self.farmer_id = "a1a4d25a-1cd4-4356-abac-985a0b3c6bcd"
        self.section_id = "test_farmer_identity_section_01"
        async with self.sessions.begin() as session:
            definition = G2PRegisterDefinition(register_id=self.farmer_id, register_mnemonic="Farmer",
                register_subject="Farmers", register_description="Synthetic Farmers",
                register_purpose="REGISTER", register_rank=1, functional_id_generation_required=False,
                outgest_applicable=False, dedup_is_enabled=False, completion_score_required=False,
                has_image=False, requires_registrant_authentication=False)
            section = G2PRegisterSection(register_id=self.farmer_id, section_id=self.section_id,
                section_register_id=self.farmer_id, section_mnemonic="test_farmer_identity",
                section_ui_schema={"panels": []}, no_of_verifications_required=0)
            tab = G2PRegisterUITab(tab_id="test_farmer_tab", register_id=self.farmer_id, tab_label="farmer",
                                   tab_order=1, is_active=True)
            binding = G2PRegisterUITabSection(tab_section_id="test-farmer-binding", register_id=self.farmer_id,
                tab_id=tab.tab_id, section_id=self.section_id, section_order=1)
            session.add_all([definition, section, tab, binding])
            await session.flush()

    async def asyncTearDown(self):
        await self.engine.dispose()
        # The only recursive drop target is the schema generated above, never
        # public or an environment-owned database/schema.
        self.assertRegex(self.schema, r"^oan_ref_test_[0-9a-f]{32}$")
        control = create_async_engine(os.environ["FARMER_TEST_DATABASE_URL"])
        async with control.begin() as connection:
            await connection.execute(text('DROP SCHEMA "' + self.schema + '" CASCADE'))
        await control.dispose()
