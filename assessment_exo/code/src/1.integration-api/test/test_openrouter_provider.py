import asyncio
import json
import os
import subprocess
import sys
import unittest
from unittest.mock import patch

from support_e2 import ROOT
import api_case as live_api
import openrouter_provider
from openrouter_provider import MODEL, URL, OpenRouterProvider, ProviderError, make_client
import httpx


def completion(reason='stop', content=None):
    if content is None:
        content = json.dumps({'action': 'traiter', 'justification': 'Analyse requise',
                              'preuve_resolution': None})
    return {'id': 'gen-test', 'model': MODEL, 'choices': [{
        'finish_reason': reason, 'message': {'content': content}}],
        'usage': {'total_tokens': 42, 'cost': 0.001, 'unknown': 'excluded'}}


class ProviderTests(unittest.IsolatedAsyncioTestCase):
    async def test_request_contract_and_resources(self):
        seen = []
        def handler(request):
            seen.append(request)
            return httpx.Response(200, json=completion())
        async with make_client(httpx.MockTransport(handler)) as client:
            provider = OpenRouterProvider(client, 'test-key')
            result = await provider.extract({'reference': 'R-1', 'texte': 'FICTIF',
                                             'preuve_resolution': None, 'secret': 'excluded'})
        self.assertTrue(client.is_closed)
        self.assertEqual(len(seen), 1)
        self.assertEqual(str(seen[0].url), URL)
        self.assertEqual(seen[0].headers['Authorization'], 'Bearer test-key')
        payload = json.loads(seen[0].content)
        self.assertEqual(payload['model'], MODEL)
        self.assertTrue(payload['provider']['require_parameters'])
        self.assertFalse(payload['provider']['allow_fallbacks'])
        self.assertEqual(payload['response_format']['type'], 'json_schema')
        self.assertNotIn('secret', payload['messages'][1]['content'])
        self.assertNotIn('test-key', json.dumps(result))
        self.assertNotIn('unknown', result['usage'])
        self.assertEqual(result['status'], 'complet')

    async def test_response_states(self):
        refusal = completion('content_filter')
        refusal['choices'][0]['message']['refusal'] = 'Refus explicite'
        cases = [
            (completion(), 'complet'),
            (completion('length', ''), 'incomplet'),
            (refusal, 'refus'),
            (completion(content='not JSON'), 'invalide'),
            (completion(content='{"action":"shell"}'), 'invalide'),
            (completion('tool_calls'), 'invalide'),
        ]
        for body, expected in cases:
            with self.subTest(expected=expected, body=body):
                async with make_client(httpx.MockTransport(
                        lambda request: httpx.Response(200, json=body))) as client:
                    result = await OpenRouterProvider(client, 'test-key').extract(
                        {'reference': 'R-1', 'texte': 'FICTIF'})
                self.assertEqual(result['status'], expected)

    async def test_errors_never_become_fake_completions(self):
        responses = [
            httpx.Response(401, text='test-key'),
            httpx.Response(429, headers={'Retry-After': '10'}),
            httpx.Response(302, headers={'Location': 'https://example.invalid'}),
            httpx.Response(200, json={'error': {'message': 'test-key'}}),
            httpx.Response(200, json={'choices': []}),
            httpx.Response(200, text='invalid JSON'),
        ]
        for response in responses:
            calls = []
            def handler(request):
                calls.append(request)
                return response
            async with make_client(httpx.MockTransport(handler)) as client:
                provider = OpenRouterProvider(client, 'test-key')
                with self.assertRaises(ProviderError):
                    await provider.extract({'reference': 'R-1', 'texte': 'FICTIF'})
            self.assertEqual(len(calls), 1)
            self.assertEqual(provider.outcomes['R-1']['status'], 'erreur')
            self.assertNotIn('test-key', json.dumps(provider.outcomes))

    async def test_limits_and_transport_timeout(self):
        async def handler(request):
            await asyncio.sleep(0)
            return httpx.Response(200, json=completion())
        async with make_client(httpx.MockTransport(handler)) as client:
            provider = OpenRouterProvider(client, 'test-key')
            await asyncio.gather(*(provider.extract({'reference': f'R-{i}', 'texte': 'FICTIF'})
                                   for i in range(4)))
            self.assertLessEqual(provider.peak, 2)
            with self.assertRaises(ProviderError):
                await provider.extract({'reference': 'R-5', 'texte': 'FICTIF'})
        def timeout(request):
            raise httpx.ReadTimeout('sensitive detail', request=request)
        async with make_client(httpx.MockTransport(timeout)) as client:
            provider = OpenRouterProvider(client, 'test-key')
            with self.assertRaisesRegex(ProviderError, '^transport_error$'):
                await provider.extract({'reference': 'R-1', 'texte': 'FICTIF'})

    async def test_live_runner_reports_failures_and_deadline(self):
        async def slow(request):
            await asyncio.sleep(10)
            return httpx.Response(200, json=completion())
        client = make_client(httpx.MockTransport(slow))
        with patch.object(openrouter_provider, 'make_client', return_value=client):
            result = await live_api.run_live('test-key', timeout=0.01)
        self.assertTrue(client.is_closed)
        self.assertTrue(result['deadline_exceeded'])
        self.assertFalse(result['integration_ok'])
        self.assertEqual(result['tasks'], [])

    async def test_live_runner_success_and_http_failure(self):
        for status in (200, 503):
            with self.subTest(status=status):
                seen = []
                def handler(request):
                    seen.append(request)
                    return httpx.Response(status, json=completion())
                client = make_client(httpx.MockTransport(handler))
                with patch.object(openrouter_provider, 'make_client', return_value=client):
                    result = await live_api.run_live('test-key', lot=True)
                self.assertTrue(client.is_closed)
                self.assertEqual(len(seen), 4)
                self.assertEqual(result['calls'], 4)
                self.assertEqual(result['integration_ok'], status == 200)
                self.assertEqual(len(result['tasks']), 4 if status == 200 else 0)
                self.assertLessEqual(result['peak_calls'], 2)
                self.assertNotIn('test-key', json.dumps(result))
                if status == 503:
                    self.assertTrue(all(r['status'] == 'erreur'
                                        for r in result['provider_outcomes'].values()))

    async def test_payload_and_response_size_limits(self):
        seen = []
        def handler(request):
            seen.append(request)
            return httpx.Response(200, content=b'x' * 1048577)
        async with make_client(httpx.MockTransport(handler)) as client:
            provider = OpenRouterProvider(client, 'test-key')
            with self.assertRaisesRegex(ProviderError, '^input_budget$'):
                await provider.extract({'reference': 'R-1', 'texte': 'x' * 8193})
            self.assertEqual(seen, [])
            self.assertEqual(provider.calls, 0)
            with self.assertRaisesRegex(ProviderError, '^response_budget$'):
                await provider.extract({'reference': 'R-1', 'texte': 'FICTIF'})
            self.assertEqual(provider.outcomes['R-1']['error'], 'response_budget')
        self.assertTrue(client.is_closed)

    async def test_invalid_metadata_is_sanitized(self):
        body = completion()
        body['usage'] = {'cost': float('nan'), 'total_tokens': True,
                         'prompt_tokens': -1, 'completion_tokens': 10}
        async with make_client(httpx.MockTransport(
                lambda request: httpx.Response(200, content=json.dumps(body).encode()))) as client:
            result = await OpenRouterProvider(client, 'test-key').extract(
                {'reference': 'R-1', 'texte': 'FICTIF'})
        self.assertEqual(result['usage'], {'completion_tokens': 10})
        json.dumps(result, allow_nan=False)

    def test_cli_requires_explicit_consent_and_key(self):
        env = dict(os.environ)
        env.pop('OPENROUTER_API_KEY', None)
        for args in ([], ['--live']):
            result = subprocess.run(
                [sys.executable, '-B', str(ROOT / '1.integration-api/api_case.py'), *args],
                env=env, capture_output=True, text=True, timeout=5)
            self.assertEqual(result.returncode, 2)
            self.assertEqual(result.stdout, '')
