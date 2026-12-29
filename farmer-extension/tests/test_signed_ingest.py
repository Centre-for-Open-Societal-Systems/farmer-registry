"""Signed partner ingest: signature check and each message id once."""
import asyncio
import inspect
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, MagicMock, patch

from fastapi import HTTPException
from openg2p_registry_core.errors import G2PRegistryException
from openg2p_registry_core.services.g2p_ingest_service import G2PIngestService

from openg2p_registry_farmer_extension.ingestion_pipeline import PULA_DATA_MODEL, signed_ingest
from openg2p_registry_farmer_extension.ingestion_pipeline.nidp_ingest import NidpIngestService
from openg2p_registry_farmer_extension.ingestion_pipeline.nrlais_ingest import NrlaisIngestService
from openg2p_registry_farmer_extension.ingestion_pipeline.pula_ingest import PulaIngestService
from openg2p_registry_farmer_extension.ingestion_pipeline.signature import InvalidPartnerSignature

# Read before a test replaces them.
SIGNED_MATCH = signed_ingest.SignedIngestService._match_model_signature_pattern
OVERRIDES = [(getattr(G2PIngestService, name), getattr(service, name))
             for name in ('ingest_data', '_match_model_signature_pattern')
             for service in (signed_ingest.SignedIngestService, NrlaisIngestService, NidpIngestService,
                             PulaIngestService)]

PARTNER = SimpleNamespace(partner_id='pula-partner')
KEY_PATH = SimpleNamespace(key_path_for_message_id='$.body.header.message_id')


def envelope(message_id='m-1', record='ET-1'):
    return {'body': {'header': {'message_id': message_id, 'sender_id': 'pula-partner'},
                     'message': {'record': record}}}


class Session:
    def __init__(self, stored=None):
        self.execute = AsyncMock()
        self.get = AsyncMock(return_value=SimpleNamespace(raw_data_json=stored))

    async def __aenter__(self):
        return self

    async def __aexit__(self, *_):
        return False


class SignedIngestTests(unittest.TestCase):
    def setUp(self):
        self.service = signed_ingest.SignedIngestService.__new__(signed_ingest.SignedIngestService)
        self.platform = AsyncMock(return_value=('correlation-new', None))
        self.data_model = SimpleNamespace(data_model_id=PULA_DATA_MODEL, data_model_mnemonic='PULA_TO_FARMER_INTAKE',
                                          response_template_document_id=None)
        for patcher in (
                patch.object(G2PIngestService, 'ingest_data', self.platform),
                patch.object(signed_ingest.SignedIngestService, '_get_data_model',
                             AsyncMock(side_effect=lambda *a: self.data_model)),
                patch.object(signed_ingest.SignedIngestService, '_match_model_signature_pattern',
                             AsyncMock(return_value=(PARTNER, 'signature', {}, KEY_PATH)))):
            patcher.start()
            self.addCleanup(patcher.stop)

    def ingest(self, data, session, first=None, **platform_options):
        with patch.object(signed_ingest, 'get_async_session_maker', lambda: lambda: session), \
                patch.object(signed_ingest.SignedIngestService, '_first_ingest', AsyncMock(return_value=first)):
            return asyncio.run(self.service.ingest_data('PULA_TO_FARMER_INTAKE', data, **platform_options))

    @staticmethod
    def locks(session):
        return [str(call.args[0]) for call in session.execute.await_args_list]

    def test_a_new_message_is_ingested_by_the_platform_under_a_lock(self):
        session = Session()
        self.assertEqual(self.ingest(envelope(), session), ('correlation-new', None))
        self.platform.assert_awaited_once()
        taken, released = self.locks(session)
        self.assertIn('pg_advisory_lock', taken)
        self.assertIn('pg_advisory_unlock', released)

    def test_a_retry_gets_the_first_correlation_id_back(self):
        session = Session(stored=envelope())
        first = SimpleNamespace(ingest_id='ingest-1', ingest_correlation_id='correlation-1')
        self.assertEqual(self.ingest(envelope(), session, first), ('correlation-1', None))
        self.platform.assert_not_awaited()
        self.assertIn('pg_advisory_unlock', self.locks(session)[-1])

    def test_a_reused_message_id_with_other_data_is_refused(self):
        session = Session(stored=envelope(record='ET-1'))
        first = SimpleNamespace(ingest_id='ingest-1', ingest_correlation_id='correlation-1')
        with self.assertRaises(G2PRegistryException) as refused:
            self.ingest(envelope(record='ET-2'), session, first)
        self.assertEqual(refused.exception.code, 'REQ-VAL-000', 'the Pula integration takes REQ- as final')
        self.assertIn('Message m-1 was already received with different data', refused.exception.message)
        self.platform.assert_not_awaited()
        self.assertIn('pg_advisory_unlock', self.locks(session)[-1])

    def test_a_message_without_an_id_is_refused(self):
        session = Session()
        for data in (envelope(message_id=''), envelope(message_id=None)):
            with self.subTest(data=data), self.assertRaisesRegex(G2PRegistryException, 'message_id is required'):
                self.ingest(data, session)
        self.platform.assert_not_awaited()

    def test_an_unsigned_data_model_is_ingested_as_the_platform_does(self):
        self.data_model = SimpleNamespace(data_model_id='farmer_file_import', response_template_document_id=None)
        session = Session()
        self.assertEqual(self.ingest(envelope(), session), ('correlation-new', None))
        session.execute.assert_not_awaited()


    def test_our_token_verifier_runs_and_the_platform_is_disabled_only_for_the_inner_call(self):
        on_partner = MagicMock()
        signature_verifier = AsyncMock()
        self.ingest(envelope(), Session(), verify_signature=True, signature_verifier=signature_verifier,
                    on_partner=on_partner)
        on_partner.assert_not_called()  # the mocked matcher owns that callback in this unit test
        signature_verifier.assert_not_awaited()
        self.assertEqual(self.platform.await_args.kwargs['register_id'], None)
        self.assertEqual(self.platform.await_args.kwargs['intake_form_id'], None)
        self.assertFalse(self.platform.await_args.kwargs['verify_signature'])
        self.assertIs(self.platform.await_args.kwargs['signature_verifier'], signature_verifier)
        self.assertIs(self.platform.await_args.kwargs['on_partner'], on_partner)

    def test_the_platform_checks_the_signature_of_an_unsigned_data_model(self):
        self.data_model = SimpleNamespace(data_model_id='farmer_file_import', response_template_document_id=None)
        options = {'verify_signature': True, 'signature_verifier': AsyncMock(), 'on_partner': MagicMock()}
        self.ingest(envelope(), Session(), **options)
        self.assertEqual(self.platform.await_args.kwargs, {'register_id': None, 'intake_form_id': None, **options})

    def test_a_non_signed_model_is_refused_by_the_platform_verifier(self):
        self.data_model = SimpleNamespace(data_model_id='farmer_file_import', response_template_document_id=None)
        refusal = HTTPException(status_code=401, detail='invalid detached signature')
        self.platform.side_effect = refusal
        with self.assertRaises(HTTPException) as caught:
            self.ingest(envelope(), Session(), verify_signature=True, signature_verifier=AsyncMock())
        self.assertIs(caught.exception, refusal)
        self.platform.assert_awaited_once()
        self.assertTrue(self.platform.await_args.kwargs['verify_signature'])

    def test_a_wrong_signature_on_a_repeated_message_is_refused_before_retry_lookup(self):
        first = SimpleNamespace(ingest_id='old-ingest', ingest_correlation_id='old-correlation')
        with patch.object(signed_ingest.SignedIngestService, '_match_model_signature_pattern', SIGNED_MATCH), \
                patch.object(G2PIngestService, '_match_model_signature_pattern',
                             AsyncMock(return_value=(PARTNER, 'wrong-token', {}, KEY_PATH))), \
                patch.object(signed_ingest, 'verify_partner_signature',
                             AsyncMock(side_effect=InvalidPartnerSignature('invalid'))), \
                patch.object(signed_ingest, 'get_partner_mgmt_settings',
                             lambda: SimpleNamespace(partner_mgmt_api_url='http://pm.test')):
            with self.assertRaises(HTTPException):
                self.ingest(envelope(), Session(), first, verify_signature=True,
                            signature_verifier=AsyncMock())

    def test_signed_retry_checks_each_token_and_stores_the_message_once(self):
        session = Session(stored=envelope())
        first = SimpleNamespace(ingest_id='ingest-1', ingest_correlation_id='correlation-1')
        signature = AsyncMock(side_effect=[None, InvalidPartnerSignature('invalid'), None])
        lookups = AsyncMock(side_effect=[None, first])
        with patch.object(G2PIngestService, '_match_model_signature_pattern',
                          AsyncMock(side_effect=[(PARTNER, 'right', {}, KEY_PATH),
                                                 (PARTNER, 'wrong', {}, KEY_PATH),
                                                 (PARTNER, 'right', {}, KEY_PATH)])), \
                patch.object(signed_ingest.SignedIngestService, '_match_model_signature_pattern', SIGNED_MATCH), \
                patch.object(signed_ingest, 'verify_partner_signature', signature), \
                patch.object(signed_ingest, 'get_partner_mgmt_settings',
                             lambda: SimpleNamespace(partner_mgmt_api_url='http://pm.test')), \
                patch.object(signed_ingest, 'get_async_session_maker', lambda: lambda: session), \
                patch.object(signed_ingest.SignedIngestService, '_first_ingest', lookups):
            accepted = asyncio.run(self.service.ingest_data('PULA_TO_FARMER_INTAKE', envelope()))
            with self.assertRaises(HTTPException):
                asyncio.run(self.service.ingest_data('PULA_TO_FARMER_INTAKE', envelope()))
            repeated = asyncio.run(self.service.ingest_data('PULA_TO_FARMER_INTAKE', envelope()))

        self.assertEqual(accepted, ('correlation-new', None))
        self.assertEqual(repeated, ('correlation-1', None))
        self.assertEqual(signature.await_count, 3)
        self.assertEqual(lookups.await_count, 2)  # the invalid token never reached the stored-row lookup
        self.platform.assert_awaited_once()  # one platform insert means one raw row was stored

    def test_every_ingest_service_takes_the_platforms_arguments(self):
        for platform, override in OVERRIDES:
            with self.subTest(override=override.__qualname__):
                inspect.signature(override).bind(**dict.fromkeys(inspect.signature(platform).parameters))


class UnsignedSectionsTests(unittest.TestCase):
    """The standard DCI model is not verified, so its messages may not build an intake."""

    DCI = 'c331ba96-ac35-4014-9d13-4ef327f6b79b'

    def ingest(self, data):
        service = signed_ingest.SignedIngestService.__new__(signed_ingest.SignedIngestService)
        platform = AsyncMock(return_value=('correlation-new', None))
        data_model = SimpleNamespace(data_model_id=self.DCI, response_template_document_id=None)
        with patch.object(G2PIngestService, 'ingest_data', platform), \
                patch.object(signed_ingest.SignedIngestService, '_get_data_model',
                             AsyncMock(return_value=data_model)), \
                patch.object(signed_ingest, 'get_async_session_maker', lambda: lambda: Session()):
            return platform, asyncio.run(service.ingest_data('DCI', data))

    @staticmethod
    def message(record):
        return {'body': {'signature': 's', 'message': {'search_response': [{'data': {'reg_records': [record]}}]}}}

    def test_sections_are_refused_before_the_platform_stores_anything(self):
        with self.assertRaises(G2PRegistryException) as refused:
            self.ingest(self.message({'sections': {'farmer_identity': [{'import_source': 'PULA'}]}}))
        self.assertEqual(refused.exception.code, 'REQ-VAL-000')
        self.assertIn('sections are taken only from a signed data model', refused.exception.message)

    def test_a_dci_person_record_is_ingested_as_before(self):
        platform, result = self.ingest(self.message({'name': {'given_name': 'Abebe'}}))
        self.assertEqual(result, ('correlation-new', None))
        platform.assert_awaited_once()


class SignatureCheckTests(unittest.TestCase):
    def check(self, data_model_id, verify):
        service = signed_ingest.SignedIngestService.__new__(signed_ingest.SignedIngestService)
        matched = (PARTNER, 'signature', {'record': 'ET-1'}, KEY_PATH)
        with patch.object(G2PIngestService, '_match_model_signature_pattern', AsyncMock(return_value=matched)), \
                patch.object(signed_ingest, 'verify_partner_signature', verify), \
                patch.object(signed_ingest, 'get_partner_mgmt_settings',
                             lambda: SimpleNamespace(partner_mgmt_api_url='http://pm.test')):
            return asyncio.run(service._match_model_signature_pattern(data_model_id, envelope(), MagicMock()))

    def test_a_pula_message_is_verified_against_its_partner(self):
        verify = AsyncMock()
        self.check(PULA_DATA_MODEL, verify)
        self.assertEqual(verify.await_args.args, ('pula-partner', 'signature', {'record': 'ET-1'}, envelope(),
                                                  'http://pm.test'))

    def test_platform_signature_option_does_not_replace_our_token_check(self):
        service = signed_ingest.SignedIngestService.__new__(signed_ingest.SignedIngestService)
        matched = (PARTNER, 'token', {'record': 'ET-1'}, KEY_PATH)
        verify = AsyncMock()
        on_partner = MagicMock()
        with patch.object(G2PIngestService, '_match_model_signature_pattern', AsyncMock(return_value=matched)), \
                patch.object(signed_ingest, 'verify_partner_signature', verify), \
                patch.object(signed_ingest, 'get_partner_mgmt_settings',
                             lambda: SimpleNamespace(partner_mgmt_api_url='http://pm.test')):
            asyncio.run(service._match_model_signature_pattern(
                PULA_DATA_MODEL, envelope(), MagicMock(), verify_signature=True,
                signature_verifier=AsyncMock(), on_partner=on_partner))
        verify.assert_awaited_once()
        on_partner.assert_called_once_with('pula-partner')

    def test_a_bad_signature_is_a_401(self):
        with self.assertRaises(HTTPException) as refused:
            self.check(PULA_DATA_MODEL, AsyncMock(side_effect=InvalidPartnerSignature('Invalid Farmer partner '
                                                                                      'message signature')))
        self.assertEqual(refused.exception.status_code, 401)

    def test_missing_and_wrong_signatures_are_refused_through_the_ingest_override(self):
        for signature in (None, 'wrong-token'):
            with self.subTest(signature=signature):
                service = signed_ingest.SignedIngestService.__new__(signed_ingest.SignedIngestService)
                session = Session()
                matcher = AsyncMock(return_value=(PARTNER, signature, {}, KEY_PATH))
                signature_verifier = AsyncMock(side_effect=HTTPException(status_code=401, detail='platform verifier called'))
                our_verifier = AsyncMock(side_effect=InvalidPartnerSignature('invalid sender token'))
                with patch.object(signed_ingest, 'get_async_session_maker', lambda: lambda: session), \
                        patch.object(signed_ingest.SignedIngestService, '_get_data_model',
                                     AsyncMock(return_value=SimpleNamespace(
                                         data_model_id=PULA_DATA_MODEL,
                                         data_model_mnemonic='PULA_TO_FARMER_INTAKE',
                                         response_template_document_id=None))), \
                        patch.object(G2PIngestService, '_match_model_signature_pattern', matcher), \
                        patch.object(signed_ingest, 'get_partner_mgmt_settings',
                                     lambda: SimpleNamespace(partner_mgmt_api_url='http://pm.test')), \
                        patch.object(signed_ingest, 'verify_partner_signature', our_verifier):
                    with self.assertRaises(HTTPException) as refused:
                        asyncio.run(service.ingest_data('PULA_TO_FARMER_INTAKE', envelope(),
                                                        verify_signature=True,
                                                        signature_verifier=signature_verifier))
                self.assertEqual(refused.exception.status_code, 401)
                self.assertIs(matcher.await_args.kwargs['require_signature'], True)
                our_verifier.assert_awaited_once()
                signature_verifier.assert_not_awaited()

    def test_an_unsigned_data_model_is_not_verified(self):
        verify = AsyncMock()
        self.check('farmer_file_import', verify)
        verify.assert_not_awaited()


if __name__ == '__main__':
    unittest.main()
