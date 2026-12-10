"""Contrat riche et frontières hors réseau."""

import asyncio
from copy import deepcopy
import json
import unittest
from unittest.mock import patch

import httpx

from support_e2 import ROOT
from api_bench import BoundaryError
from openrouter_provider import OpenRouterProvider, ProviderError, make_client
from support_domain import SupportStore, checked_technical
from support_provider import SUPPORT_SCHEMA, SupportProvider
from support_workflow import SupportService
from test_openrouter_provider import completion


def fiche(action='nouveau'):
    return dict(schema_version='support-v1', action=action, fields=dict(
        titre='Accès Achats', resume='Connexion refusée', application='Achats',
        symptome='Erreur', impact='Un poste', categorie='accès/authentification',
        priorite='courant', questions=['Depuis quand ?'],
        sources=[dict(message_id='M-1', extrait='Connexion refusée')]))


def rich(output=None, reason='stop'):
    return completion(reason, json.dumps(output if output is not None else fiche()))


def store():
    value = SupportStore()
    value.receive('alice@client.example', 'Achats', 'Connexion refusée', '',
                  ('test', 'INBOX', '1', '1'))
    return value


class SupportWorkflowTests(unittest.IsolatedAsyncioTestCase):
    def test_each_contract_decodes_content_once(self):
        providers = (OpenRouterProvider(None, 'fixture-key'),
                     SupportProvider(None, 'fixture-key', source='double'))
        for provider, accepted, rejected in (
                (providers[0], completion(), rich()),
                (providers[1], rich(), completion())):
            for body, status in ((accepted, 'complet'), (rejected, 'invalide'),
                                 (completion(content='not JSON'), 'invalide')):
                with self.subTest(contract=provider.schema_name, status=status):
                    with patch('openrouter_provider.json.loads', wraps=json.loads) as loads:
                        result = provider.decode_result(body)
                    self.assertEqual(loads.call_count, 1)
                    self.assertEqual(result['status'], status)
            for reason, status in (('length', 'incomplet'), ('content_filter', 'refus'),
                                   ('tool_calls', 'invalide')):
                with patch('openrouter_provider.json.loads', wraps=json.loads) as loads:
                    result = provider.decode_result(completion(reason))
                loads.assert_not_called()
                self.assertEqual(result['status'], status)
                self.assertIsNone(result['output'])

    async def test_nominal_schema_provenance_and_no_implicit_effect(self):
        seen = []
        def handler(request):
            seen.append(json.loads(request.content))
            return httpx.Response(200, json=rich())
        async with make_client(httpx.MockTransport(handler)) as client:
            provider = SupportProvider(client, 'fixture-key', source='double')
            data = store()
            proposal = await SupportService(data, provider).prepare('M-1')
        schema = seen[0]['response_format']['json_schema']
        self.assertEqual(schema['schema'], SUPPORT_SCHEMA)
        self.assertTrue(schema['strict'])
        self.assertEqual(proposal['fields'], fiche()['fields'])
        self.assertEqual(proposal['technical']['status'], 'complet')
        self.assertEqual(proposal['technical']['fields_source'], 'model')
        self.assertEqual(proposal['provenance'], 'double')
        self.assertEqual(proposal['technical']['inference_source'], 'double')
        self.assertEqual(data.snapshot()['effects'], [])
        self.assertNotIn('fixture-key', json.dumps(proposal))

    def test_decoder_rejects_legacy_version_tools_and_invalid_fields(self):
        provider = SupportProvider(None, 'fixture-key', source='double')
        invalid = [completion()]
        for mutate in (
            lambda o: o.update(schema_version='support-v2'),
            lambda o: o.update(ticket_id='T-invente'),
            lambda o: o['fields'].update(inconnu='hors contrat'),
            lambda o: o['fields'].update(resume='é' * 2048),
        ):
            output = fiche()
            mutate(output)
            invalid.append(rich(output))
        tool = rich()
        tool['choices'][0]['message']['tool_calls'] = [{'id': 'unexpected'}]
        invalid.append(tool)
        for body in invalid:
            with self.subTest(body=body):
                result = provider.decode_result(body)
                self.assertEqual(result['status'], 'invalide')
                self.assertIsNone(result['output'])

    async def test_errors_do_not_create_proposals_and_limits_are_shared(self):
        async def handler(request):
            await asyncio.sleep(0)
            return httpx.Response(200, json=rich())
        async with make_client(httpx.MockTransport(handler)) as client:
            data = store()
            provider = SupportProvider(client, 'fixture-key', source='double')
            service = SupportService(data, provider)
            await asyncio.gather(*(service.prepare('M-1') for _ in range(4)))
            self.assertEqual(provider.calls, 4)
            self.assertEqual(provider.peak, 2)
            with self.assertRaisesRegex(ProviderError, '^request_budget$'):
                await service.prepare('M-1')
            self.assertEqual(len(data.snapshot()['proposals']), 4)
        async with make_client(httpx.MockTransport(
                lambda request: httpx.Response(503, text='fixture-key'))) as client:
            data = store()
            with self.assertRaisesRegex(ProviderError, '^http_503$'):
                await SupportService(data, SupportProvider(client, 'fixture-key', source='double')).prepare('M-1')
            self.assertEqual(data.snapshot()['proposals'], [])

    async def test_input_response_limits_and_target_boundary(self):
        seen = []
        def handler(request):
            seen.append(request)
            return httpx.Response(200, content=b'x' * 1048577)
        async with make_client(httpx.MockTransport(handler)) as client:
            data = store()
            provider = SupportProvider(client, 'fixture-key', source='double')
            service = SupportService(data, provider)
            with self.assertRaises(BoundaryError):
                await service.prepare('M-1', 'T-invente')
            data.receive('alice@client.example', '', 'x' * 8192, '',
                         ('test', 'INBOX', '1', '2'))
            with self.assertRaisesRegex(ProviderError, '^input_budget$'):
                await service.prepare('M-2')
            self.assertEqual(provider.calls, 0)
            self.assertEqual(seen, [])
            with self.assertRaisesRegex(ProviderError, '^response_budget$'):
                await service.prepare('M-1')
            self.assertEqual(data.snapshot()['proposals'], [])

    def test_technical_metadata_closed_bounded_copied(self):
        valid = dict(status='complet', usage=dict(cost=0.001), received_at=1.0)
        copied = checked_technical(valid)
        valid['usage']['cost'] = 5
        self.assertEqual(copied['usage']['cost'], 0.001)
        for invalid in ([], {'content': 'secret'}, {'model': 'x' * 257},
                        {'usage': {'cost': float('nan')}}, {'received_at': True},
                        {'usage': {'unexpected': 1}}):
            with self.subTest(invalid=invalid), self.assertRaises(BoundaryError):
                checked_technical(invalid)

    async def test_compressed_response_refused_before_decoding(self):
        import gzip
        raw = gzip.compress(b'x' * 1048577)
        async with make_client(httpx.MockTransport(lambda request: httpx.Response(
                200, content=raw, headers={'Content-Encoding': 'gzip'}))) as client:
            provider = SupportProvider(client, 'fixture-key', source='double')
            with self.assertRaisesRegex(ProviderError, '^response_encoding$'):
                await SupportService(store(), provider).prepare('M-1')

    async def test_cancellation_keeps_call_count_and_releases_slot_without_proposal(self):
        entered = asyncio.Event()
        async def handler(request):
            entered.set()
            await asyncio.Event().wait()
        async with make_client(httpx.MockTransport(handler)) as client:
            data = store()
            provider = SupportProvider(client, 'fixture-key', source='double')
            task = asyncio.create_task(SupportService(data, provider).prepare('M-1'))
            await entered.wait()
            task.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await task
            self.assertEqual(provider.calls, 1)
            self.assertEqual(provider.active, 0)
            self.assertEqual(provider.outcomes['Q-1']['status'], 'annule')
            self.assertEqual(data.snapshot()['proposals'], [])

    async def test_cancel_after_effect_preserves_effect_and_does_not_restart(self):
        data = store()
        p = data.propose('M-1', {})
        acquired = asyncio.Event()
        async def work():
            SupportService(data).apply(p['id'], 1, 'stable')
            acquired.set()
            await asyncio.Event().wait()
        task = asyncio.create_task(work())
        await acquired.wait()
        task.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await task
        self.assertEqual(len(data.snapshot()['effects']), 1)
        self.assertEqual(data.snapshot()['effects'][0]['action_id'], 'stable')
