"""Run the Master Data code migration against an explicitly named disposable database.

python test/runtime/test_codelist_migration.py
Requires psycopg2 and PG* pointing to a database named oan_seed_test_*.

meta_data/site-configuration/87_zz_codelist_codes.sql moves stored codes to the ETH-OAN pack's
codes. This checks every shape a coded column holds (a text column, a JSON list and a JSON
string from before the column became a list), the change request payloads and the display
text, and that a second run (the seed replays it on every deploy) changes nothing.
"""
import json
import os
import unittest
from pathlib import Path

import psycopg2

SQL = (Path(__file__).resolve().parents[2] / "farmer-extension/src/openg2p_registry_farmer_extension"
       / "meta_data/site-configuration/87_zz_codelist_codes.sql")

SCHEMA = """
CREATE TABLE g2p_register_farmers (id int PRIMARY KEY, gender text, income_sources json, search_text text);
CREATE TABLE g2p_intake_form_farmers (id int PRIMARY KEY, gender text, income_sources jsonb, search_text text);
CREATE TABLE g2p_register_change_request_payloads (id int PRIMARY KEY, change_payload json);
CREATE TABLE registry_languages (language_id int PRIMARY KEY, domain_translation json, core_translation json);
-- Raw inserts write search_text, as test/unit/test_search_text.py asks of every raw register insert.
INSERT INTO g2p_register_farmers (id, gender, income_sources, search_text) VALUES
  (1, 'MALE', '["SOI_GOVERNMENT_NGO_SUPPORT", "crop"]', 'farmer one'),
  (2, 'Female', '"SOI_OTHERS"', 'farmer two'),
  (3, 'OTHER', 'null', 'farmer three');
INSERT INTO g2p_intake_form_farmers (id, gender, income_sources, search_text) VALUES (1, 'FEMALE', '"SOI_OTHERS"', 'farmer one');
INSERT INTO g2p_register_change_request_payloads VALUES
  (1, '[{"gender": "MALE", "income_sources": ["SOI_OTHERS"], "note": "MALE"}]');
INSERT INTO registry_languages VALUES (1, '{"MALE": "Male", "Female": "Female (kept)", "FEMALE": "Female"}', '{}');
"""


class CodelistMigration(unittest.TestCase):
    def setUp(self):
        if not os.environ.get("PGDATABASE", "").startswith("oan_seed_test_"):
            raise RuntimeError("Disposable seed test database required (PGDATABASE=oan_seed_test_*)")
        self.conn = psycopg2.connect("")
        self.conn.autocommit = True
        self.addCleanup(self.conn.close)
        with self.conn.cursor() as cur:
            cur.execute("DROP SCHEMA public CASCADE; CREATE SCHEMA public;")
            cur.execute(SCHEMA)

    def run_migration(self):
        with self.conn.cursor() as cur:
            cur.execute("BEGIN")
            cur.execute(SQL.read_text(encoding="utf-8"))
            cur.execute("COMMIT")

    def rows(self, sql):
        with self.conn.cursor() as cur:
            cur.execute(sql)
            return cur.fetchall()

    def snapshot(self):
        return (self.rows("SELECT id, gender, income_sources::text FROM g2p_register_farmers ORDER BY id"),
                self.rows("SELECT id, gender, income_sources::text FROM g2p_intake_form_farmers ORDER BY id"),
                self.rows("SELECT change_payload::text FROM g2p_register_change_request_payloads"),
                self.rows("SELECT domain_translation::text FROM registry_languages"))

    def test_every_shape_moves_and_a_replay_changes_nothing(self):
        self.run_migration()
        farmers = {i: (g, json.loads(s)) for i, g, s in self.snapshot()[0]}
        self.assertEqual(farmers[1], ("Male", ["gov_ngo", "crop"]))      # text column and JSON list
        self.assertEqual(farmers[2], ("Female", "other"))               # JSON string
        self.assertEqual(farmers[3], ("OTHER", None))                   # not an old code: untouched
        intake = self.snapshot()[1]
        self.assertEqual((intake[0][1], json.loads(intake[0][2])), ("Female", "other"))  # jsonb string
        payload = json.loads(self.snapshot()[2][0][0])[0]
        self.assertEqual((payload["gender"], payload["income_sources"], payload["note"]),
                         ("Male", ["other"], "MALE"))                   # only coded fields move
        labels = json.loads(self.snapshot()[3][0][0])
        self.assertEqual((labels["Male"], labels["Female"]), ("Male", "Female (kept)"))
        before = self.snapshot()
        self.run_migration()
        self.assertEqual(self.snapshot(), before)


if __name__ == "__main__":
    unittest.main()
