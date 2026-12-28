"""A message signed as the Pula integration signs it, verified offline through the seeded key paths."""
import asyncio
from copy import deepcopy
import hashlib
import json
from pathlib import Path
import re
import time
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, MagicMock, patch

from fastapi import HTTPException
import httpx
import jwt
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from openg2p_registry_core.helpers import PatternMatcher
from openg2p_registry_core.services.g2p_ingest_service import G2PIngestService
from openg2p_registry_farmer_extension.ingestion_pipeline import PULA_DATA_MODEL
from openg2p_registry_farmer_extension.ingestion_pipeline import signed_ingest

from openg2p_registry_farmer_extension.ingestion_pipeline.signature import (
    InvalidPartnerSignature,
    verify_partner_signature,
)

SQL = (Path(__file__).resolve().parents[1]
       / 'src/openg2p_registry_farmer_extension/meta_data/registry-inbound-message-rules/incoming_model_key_paths.sql')
PM_URL = 'http://pm.test/v1'
SENDER = 'pula-partner'
KID = 'pula-key-1'
KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
PUBLIC_PEM = KEY.public_key().public_bytes(
    serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo).decode()


def key_paths():
    """The Pula key path row as the seed writes it."""
    row = re.search(r"\('pula_to_farmer_intake_key_path','pula_to_farmer_intake',"
                    r"'([^']*)','([^']*)','([^']*)','([^']*)'", SQL.read_text(encoding='utf-8')).groups()
    return SimpleNamespace(key_path_for_message_id=row[0], key_path_for_sender=row[1],
                           key_path_for_signature=row[2], key_path_for_signature_payload=row[3])


def pula_envelope(record, message_id='pula:ET-1:head:0:abc:1', sender=SENDER, key=KEY, expired=False):
    """What the Pula integration posts, wrapped in {"body": ...} as the Partner API stores it."""
    message = {'search_response': [{'data': {
        'reg_type': 'Farmer', 'reg_record_type': 'Farmer', 'reg_records': [deepcopy(record)]}}]}
    canonical = json.dumps(message, sort_keys=True, separators=(',', ':'), allow_nan=False).encode()
    now = int(time.time())
    signature = jwt.encode({'iss': sender, 'iat': now, 'exp': now - 1 if expired else now + 300,
                            'message_id': message_id,
                            'body_sha256': hashlib.sha256(canonical).hexdigest()},
                           key, algorithm='RS256', headers={'kid': KID})
    return {'body': {'signature': signature,
                     'header': {'message_id': message_id, 'sender_id': sender, 'signature_algorithm': 'RS256'},
                     'message': message}}


def key_api(request):
    if request.url.path != f'/v1/keys/{SENDER}/{KID}':
        return httpx.Response(404)
    return httpx.Response(200, json={'partner_id': SENDER, 'kid': KID, 'algorithm': 'RS256',
                                     'public_key': PUBLIC_PEM})


def verify(envelope, partner=SENDER):
    """Read the envelope by the seeded key paths, then verify it as the Partner API does."""
    sender, signature, payload = PatternMatcher().get_signature_pattern_path(key_paths(), envelope)
    assert sender == envelope['body']['header']['sender_id']
    client = httpx.AsyncClient
    with patch.object(httpx, 'AsyncClient',
                      lambda **kwargs: client(transport=httpx.MockTransport(key_api), **kwargs)):
        asyncio.run(verify_partner_signature(partner, signature, payload, envelope, PM_URL))


class PulaSignatureTests(unittest.TestCase):
    record = {'pula_id': 'ET-1', 'sections': {'farmer_identity': [{'pula_id': 'ET-1', 'import_source': 'PULA'}]}}

    def test_a_message_signed_as_pula_signs_it_is_accepted(self):
        verify(pula_envelope(self.record))

    def through_override(self, envelope, on_partner=None):
        _, signature, payload = PatternMatcher().get_signature_pattern_path(key_paths(), envelope)
        matched = (SimpleNamespace(partner_id=SENDER), signature, payload, key_paths())
        service = object.__new__(signed_ingest.SignedIngestService)
        transport_client = httpx.AsyncClient
        with patch.object(G2PIngestService, '_match_model_signature_pattern',
                          AsyncMock(return_value=matched)), \
                patch.object(signed_ingest, 'get_partner_mgmt_settings',
                             lambda: SimpleNamespace(partner_mgmt_api_url=PM_URL)), \
                patch.object(httpx, 'AsyncClient',
                             lambda **kwargs: transport_client(
                                 transport=httpx.MockTransport(key_api), **kwargs)):
            return asyncio.run(service._match_model_signature_pattern(
                PULA_DATA_MODEL, envelope, MagicMock(), verify_signature=True,
                signature_verifier=AsyncMock(side_effect=AssertionError('detached verifier was used')),
                on_partner=on_partner))

    def test_the_sender_token_is_accepted_through_the_override_with_platform_check_enabled(self):
        callback = MagicMock()
        self.through_override(pula_envelope(self.record), callback)
        callback.assert_called_once_with(SENDER)

    def test_wrong_missing_expired_and_foreign_tokens_are_refused_through_the_override(self):
        wrong = pula_envelope(self.record)
        wrong['body']['message']['search_response'][0]['data']['reg_records'][0]['pula_id'] = 'ET-2'
        missing = pula_envelope(self.record)
        del missing['body']['signature']
        cases = (('wrong', wrong), ('missing', missing), ('expired', pula_envelope(self.record, expired=True)),
                 ('foreign', pula_envelope(self.record, sender='other-partner')))
        for name, envelope in cases:
            with self.subTest(name=name), self.assertRaises(HTTPException):
                self.through_override(envelope)

    def test_a_changed_record_is_refused(self):
        envelope = pula_envelope(self.record)
        envelope['body']['message']['search_response'][0]['data']['reg_records'][0]['pula_id'] = 'ET-2'
        with self.assertRaisesRegex(InvalidPartnerSignature, 'Invalid Farmer partner message signature'):
            verify(envelope)

    def test_a_signature_for_another_message_id_is_refused(self):
        envelope = pula_envelope(self.record)
        envelope['body']['header']['message_id'] = 'pula:ET-1:head:0:abc:2'
        with self.assertRaises(InvalidPartnerSignature):
            verify(envelope)

    def test_a_dci_header_without_the_signature_algorithm_is_refused(self):
        envelope = pula_envelope(self.record)
        del envelope['body']['header']['signature_algorithm']
        with self.assertRaises(InvalidPartnerSignature):
            verify(envelope)

    def test_another_key_or_sender_is_refused(self):
        other = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        for envelope, partner in ((pula_envelope(self.record, key=other), SENDER),
                                  (pula_envelope(self.record, sender='other-partner'), 'other-partner')):
            with self.subTest(partner=partner), self.assertRaises(InvalidPartnerSignature):
                verify(envelope, partner)


if __name__ == '__main__':
    unittest.main()
