"""Isolated PostgreSQL schema for Fayda trigger behavior tests."""

import os
from pathlib import Path
from uuid import uuid4

from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine


class NativeDbFixture:
    async def asyncSetUp(self):
        url = os.environ["FARMER_TEST_DATABASE_URL"]
        if not url.startswith("postgresql+asyncpg://"):
            raise AssertionError("Native acceptance requires PostgreSQL")
        self.schema = "oan_fayda_test_" + uuid4().hex
        control = create_async_engine(url)
        async with control.begin() as connection:
            await connection.execute(text(f'CREATE SCHEMA "{self.schema}"'))
        await control.dispose()
        self.engine = create_async_engine(
            url,
            connect_args={"server_settings": {"search_path": f"{self.schema},public"}},
        )
        async with self.engine.begin() as connection:
            for table in ("g2p_register_farmers", "g2p_intake_form_farmers"):
                await connection.execute(text(f"""
                    CREATE TABLE {table} (
                        internal_record_id text PRIMARY KEY,
                        foundational_id text,
                        fin text,
                        rid text,
                        fayda_validated boolean,
                        fayda_response text,
                        enrichment_status text,
                        enrichment_remark text,
                        foundational_id_status text,
                        foundational_id_description text,
                        foundational_id_expiry_date text,
                        fin_status text,
                        fin_description text,
                        fin_expiry_date text,
                        rid_status text,
                        rid_description text,
                        rid_expiry_date text,
                        rid_validated boolean,
                        rid_response text,
                        note text
                    )
                """))
        self.migration = (Path(__file__).resolve().parents[1]
                          / "src/openg2p_registry_farmer_extension/data_migrations/67_fayda_id_changed.sql").read_text(
                              encoding="utf-8")
        await self.apply_migration()

    async def apply_migration(self):
        async with self.engine.connect() as connection:
            raw = await connection.get_raw_connection()
            await raw.driver_connection.execute(self.migration)

    async def asyncTearDown(self):
        await self.engine.dispose()
        if not self.schema.startswith("oan_fayda_test_"):
            raise AssertionError("Unexpected native test schema")
        control = create_async_engine(os.environ["FARMER_TEST_DATABASE_URL"])
        async with control.begin() as connection:
            await connection.execute(text(f'DROP SCHEMA "{self.schema}" CASCADE'))
        await control.dispose()
