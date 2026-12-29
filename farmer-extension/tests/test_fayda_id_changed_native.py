"""Behavior of the PostgreSQL Fayda ID change trigger."""

import importlib
import os
import unittest

from sqlalchemy import text


TABLES = ("g2p_register_farmers", "g2p_intake_form_farmers")


@unittest.skipUnless(os.environ.get("FARMER_TEST_DATABASE_URL"), "Requires isolated PostgreSQL")
class FaydaIdChangedNativeTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.fixture = importlib.import_module("native_db_fixture").NativeDbFixture()
        await self.fixture.asyncSetUp()

    async def asyncTearDown(self):
        await self.fixture.asyncTearDown()

    async def insert(self, table, record, **values):
        columns = {"internal_record_id": record, **values}
        names = ", ".join(columns)
        params = ", ".join(f":{name}" for name in columns)
        async with self.fixture.engine.begin() as connection:
            await connection.execute(text(f"INSERT INTO {table} ({names}) VALUES ({params})"), columns)

    async def row(self, table, record):
        async with self.fixture.engine.connect() as connection:
            result = await connection.execute(
                text(f"SELECT * FROM {table} WHERE internal_record_id = :record"), {"record": record}
            )
            return dict(result.mappings().one())

    async def update(self, table, record, **values):
        setters = ", ".join(f"{name} = :{name}" for name in values)
        async with self.fixture.engine.begin() as connection:
            await connection.execute(
                text(f"UPDATE {table} SET {setters} WHERE internal_record_id = :record"),
                {"record": record, **values},
            )

    async def test_removing_last_id_clears_validation_and_matches_no_id_outcome(self):
        for table in TABLES:
            record = f"remove-{table}"
            await self.insert(
                table,
                record,
                foundational_id="1111111111111111",
                fayda_validated=True,
                fayda_response="PROCESSED",
                enrichment_status="COMPLETED",
                enrichment_remark="Fayda: verified",
                foundational_id_status="valid",
                foundational_id_description="synthetic",
            )
            await self.update(
                table,
                record,
                foundational_id=None,
                fayda_validated=False,
                fayda_response="FAILED",
                enrichment_remark="temporary update message",
            )
            result = await self.row(table, record)
            self.assertIsNone(result["fayda_validated"])
            self.assertIsNone(result["fayda_response"])
            self.assertIsNone(result["enrichment_status"])
            self.assertEqual(result["enrichment_remark"], "Fayda: no ID to check")
            self.assertIsNone(result["foundational_id_status"])
            self.assertIsNone(result["foundational_id_description"])

    async def test_draft_id_typed_then_removed_clears_the_temporary_changed_status(self):
        for table in TABLES:
            record = f"draft-id-removed-{table}"
            await self.insert(table, record, enrichment_remark="Fayda: no ID to check")
            await self.update(table, record, foundational_id="1111111111111111")
            pending = await self.row(table, record)
            self.assertEqual(pending["fayda_response"], "ID_CHANGED")
            self.assertEqual(pending["enrichment_status"], "PENDING")
            await self.update(table, record, foundational_id=None)
            final = await self.row(table, record)
            self.assertIsNone(final["fayda_validated"])
            self.assertIsNone(final["fayda_response"])
            self.assertIsNone(final["enrichment_status"])
            self.assertEqual(final["enrichment_remark"], "Fayda: no ID to check")

    async def test_rid_only_and_fan_changes_still_request_recheck(self):
        cases = (
            ("rid", "11111111111111111111111111111", "22222222222222222222222222222"),
            ("foundational_id", "1111111111111111", "2222222222222222"),
        )
        for table in TABLES:
            for column, old, new in cases:
                record = f"{column}-{table}"
                await self.insert(
                    table,
                    record,
                    **{column: old},
                    fayda_validated=True,
                    fayda_response="PROCESSED",
                    enrichment_status="COMPLETED",
                    enrichment_remark="Fayda: verified",
                    rid_status="valid" if column == "rid" else None,
                    rid_validated=True if column == "rid" else None,
                )
                await self.update(table, record, **{column: new})
                result = await self.row(table, record)
                self.assertIsNone(result["fayda_validated"])
                self.assertEqual(result["fayda_response"], "ID_CHANGED")
                self.assertEqual(result["enrichment_status"], "PENDING")
                self.assertEqual(result["enrichment_remark"], "Fayda: ID changed, to be checked")
                if column == "rid":
                    self.assertIsNone(result["rid_status"])
                    self.assertIsNone(result["rid_validated"])

    async def test_new_farmer_without_id_saved_twice_keeps_empty_status(self):
        for table in TABLES:
            record = f"no-id-{table}"
            await self.insert(
                table,
                record,
                enrichment_status=None,
                enrichment_remark="Fayda: no ID to check",
            )
            await self.update(table, record, foundational_id="", note="first draft save")
            await self.update(table, record, foundational_id=None, note="second draft save")
            result = await self.row(table, record)
            self.assertIsNone(result["fayda_validated"])
            self.assertIsNone(result["fayda_response"])
            self.assertIsNone(result["enrichment_status"])
            self.assertEqual(result["enrichment_remark"], "Fayda: no ID to check")

    async def test_rerun_cleans_only_legacy_rows_with_no_ids(self):
        for table in TABLES:
            empty_record = f"legacy-empty-{table}"
            rid_record = f"legacy-rid-{table}"
            await self.insert(
                table,
                empty_record,
                fayda_response="ID_CHANGED",
                enrichment_status="PENDING",
                enrichment_remark="Fayda: ID changed, to be checked",
            )
            await self.insert(
                table,
                rid_record,
                rid="11111111111111111111111111111",
                fayda_response="ID_CHANGED",
                enrichment_status="PENDING",
                enrichment_remark="Fayda: ID changed, to be checked",
            )
        await self.fixture.apply_migration()
        for table in TABLES:
            empty = await self.row(table, f"legacy-empty-{table}")
            with_id = await self.row(table, f"legacy-rid-{table}")
            self.assertIsNone(empty["fayda_response"])
            self.assertIsNone(empty["enrichment_status"])
            self.assertEqual(empty["enrichment_remark"], "Fayda: no ID to check")
            self.assertEqual(with_id["fayda_response"], "ID_CHANGED")
            self.assertEqual(with_id["enrichment_status"], "PENDING")
