"""Contrats API en HTTP de boucle locale ; IMAP et fournisseur remplacés."""

import asyncio
import json
from pathlib import Path
import tempfile
import unittest
import httpx

from aiohttp.test_utils import TestClient, TestServer

from support_e2 import ROOT
from support_config import Settings
from support_domain import SupportStore
from openrouter_provider import make_client
from support_provider import SupportProvider
from support_workflow import SupportService
from test_support_workflow import rich
from web_app import STATE, create_app
from test_mail_runtime import settings
from support_mail import MailError
from test_mail_process import ScriptedMailProcess


class FakeCollector:
    def __init__(self):
        self.calls = 0

    async def collect(self, limit=8):
        self.calls += 1
        return dict(messages=[dict(email='alice@client.example', subject='Accès Achats',
                                   text='<script>test</script> EXEMPLE FICTIF',
                                   date='2026-11-17', transport=('test', 'INBOX', '1', '1'))],
                    rejected=0, scanned=1)


class WebTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp = tempfile.TemporaryDirectory(dir='/tmp/opencode')
        assets = Path(self.temp.name)
        (assets / 'index.html').write_text('<!doctype html><p>Test</p>')
        (assets / 'assets').mkdir()
        (assets / 'assets/app-fixture.js').write_text('console.log("test")')
        self.collector = FakeCollector()
        self.app = create_app(settings(), collector=self.collector, assets=assets)
        self.client = TestClient(TestServer(self.app))
        await self.client.start_server()
        self.origin = str(self.client.make_url('/')).rstrip('/')

    async def asyncTearDown(self):
        await self.client.close()
        self.temp.cleanup()

    async def write(self, path, body, method='POST'):
        return await self.client.request(method, path, json=body, headers={'Origin': self.origin})

    async def test_start_read_refresh_have_no_mail_or_llm_effects(self):
        for path in ('/', '/assets/app-fixture.js', '/api/state', '/api/state'):
            response = await self.client.get(path)
            self.assertEqual(response.status, 200)
        self.assertEqual(self.collector.calls, 0)
        self.assertIsNone(self.app[STATE].provider)
        self.assertEqual(self.app[STATE].store.snapshot()['effects'], [])

    async def test_manual_web_workflow_with_versioned_correction(self):
        response = await self.write('/api/sync', {})
        self.assertEqual((await response.json())['imported'], 1)
        response = await self.write('/api/sync', {})
        self.assertEqual((await response.json())['imported'], 0)
        response = await self.write('/api/proposals', {'message_id': 'M-1', 'mode': 'manuel'})
        proposal = await response.json()
        self.assertEqual(response.status, 201)
        fields = dict(proposal['fields'], resume='Correction opérateur', questions=['Quel périmètre ?'])
        response = await self.write(f"/api/proposals/{proposal['id']}", {
            'version': 1, 'fields': fields, 'action': 'nouveau'}, 'PATCH')
        self.assertEqual((await response.json())['version'], 2)
        response = await self.write(f"/api/proposals/{proposal['id']}/apply", {
            'version': 1, 'action_id': 'A-1'})
        self.assertEqual(response.status, 409)
        response = await self.write(f"/api/proposals/{proposal['id']}/apply", {
            'version': 2, 'action_id': 'A-1'})
        self.assertEqual((await response.json())['effect']['after']['fields']['resume'],
                         'Correction opérateur')
        state = await (await self.client.get('/api/state')).json()
        self.assertEqual(len(state['tickets']), 1)
        self.assertEqual(state['runtime']['calls'], 0)

    async def test_no_implicit_llm_fallback(self):
        await self.write('/api/sync', {})
        response = await self.write('/api/proposals', {'message_id': 'M-1', 'mode': 'llm'})
        self.assertEqual(response.status, 503)
        self.assertEqual(self.app[STATE].store.snapshot()['proposals'], [])

    async def test_explicit_llm_workflow_shared_budget_and_batch(self):
        await self.write('/api/sync', {})
        seen = []
        def handler(request):
            seen.append(request)
            return httpx.Response(200, json=rich())
        async with make_client(httpx.MockTransport(handler)) as client:
            state = self.app[STATE]
            state.settings = settings(openrouter_enabled=True, openrouter_key='fixture-key')
            state.provider = SupportProvider(client, 'fixture-key', source='double')
            state.service = SupportService(state.store, state.provider)
            await self.client.get('/api/state')
            await self.write('/api/sync', {})
            self.assertEqual(seen, [])
            proposals = []
            for _ in range(4):
                response = await self.write('/api/proposals', {'message_id': 'M-1', 'mode': 'llm'})
                self.assertEqual(response.status, 201)
                proposals.append(await response.json())
            response = await self.write('/api/proposals', {'message_id': 'M-1', 'mode': 'llm'})
            self.assertEqual(response.status, 429)
            self.assertEqual(len(seen), 4)
            response = await self.write('/api/batch/apply', {'items': [
                dict(proposal_id=p['id'], version=1, action_id=p['id']) for p in proposals[:2]]})
            result = await response.json()
            self.assertEqual(response.status, 200)
            self.assertEqual(len(result['results']), 2)
            self.assertEqual(len(state.store.snapshot()['effects']), 2)
            self.assertNotIn('fixture-key', json.dumps(state.store.snapshot()))

    async def test_origin_host_and_payload_bounds(self):
        response = await self.client.post('/api/sync', json={})
        self.assertEqual(response.status, 403)
        response = await self.client.get('/api/state', headers={'Host': 'attacker.example'})
        self.assertEqual(response.status, 403)
        response = await self.write('/api/sync', {'unexpected': True})
        self.assertEqual(response.status, 400)
        response = await self.client.post('/api/sync', data='x' * 32769,
                                          headers={'Origin': self.origin, 'Content-Type': 'application/json'})
        self.assertEqual(response.status, 413)

    async def test_private_paths_and_symlink_are_not_served(self):
        private = Path(self.temp.name) / '.env'
        private.write_text('SECRET_FIXTURE=value')
        (Path(self.temp.name) / 'assets' / 'link-fixture.js').symlink_to(private)
        for path in ('/.env', '/support_config.py', '/test/test_web_app.py', '/test/README.md',
                     '/assets/../../.env',
                     '/assets/link-fixture.js', '/assets/app-fixture.js.map'):
            response = await self.client.get(path)
            self.assertEqual(response.status, 404, path)
            self.assertNotIn('SECRET_FIXTURE', await response.text())

    async def test_no_secret_configuration_in_state(self):
        response = await self.client.get('/api/state')
        text = await response.text()
        self.assertNotIn('local-test', text)
        self.assertNotIn('imap_password', text)
        self.assertIn("frame-ancestors 'none'", response.headers['Content-Security-Policy'])

    async def test_imap_auth_diagnostic_reaches_http_from_real_worker_and_can_retry(self):
        worker = ScriptedMailProcess(settings(), 'auth', Path(self.temp.name) / 'unused')
        self.app[STATE].collector = worker
        for _ in range(2):
            response = await self.write('/api/sync', {})
            self.assertEqual(response.status, 502)
            self.assertEqual(await response.json(), {'error': 'imap_auth_failed', 'stage': 'login'})
            self.assertFalse(worker.busy)
            self.assertIsNotNone(worker.process.returncode)
        self.assertEqual(self.app[STATE].store.snapshot()['messages'], [])
        self.assertEqual((worker.cursor, worker.validity), (0, None))
        self.assertIsNone(self.app[STATE].provider)
        worker.mode = 'success'
        response = await self.write('/api/sync', {})
        self.assertEqual(await response.json(), {'imported': 1, 'rejected': 0, 'scanned': 1})
        response = await self.write('/api/sync', {})
        self.assertEqual(await response.json(), {'imported': 0, 'rejected': 0, 'scanned': 0})

    async def test_unknown_imap_error_is_sanitized_at_http_boundary(self):
        class FailedCollector:
            async def collect(self, limit):
                raise MailError('secret-fixture', stage='secret-fixture')
        self.app[STATE].collector = FailedCollector()
        response = await self.write('/api/sync', {})
        self.assertEqual(await response.json(), {'error': 'imap_sync_failed', 'stage': 'unknown'})

    async def test_priority_is_local_and_authorizes_no_action(self):
        await self.write('/api/sync', {})
        response = await self.write('/api/classification', {'message_id': 'M-1'})
        self.assertEqual(response.status, 200)
        self.assertFalse((await response.json())['authorizes_action'])
        self.assertEqual(self.app[STATE].store.snapshot()['effects'], [])
        self.assertIsNone(self.app[STATE].provider)

    async def test_memory_capacity_prevents_collection(self):
        store = self.app[STATE].store
        for index in range(32):
            store.receive('alice@client.example', '', '', '', ('test', 'INBOX', '1', str(index)))
        response = await self.write('/api/sync', {})
        self.assertEqual(response.status, 429)
        self.assertEqual(self.collector.calls, 0)

    async def test_cancelled_request_does_not_release_mail_worker(self):
        entered = asyncio.Event()
        release = asyncio.Event()

        class BlockingCollector:
            async def collect(self, limit):
                entered.set()
                await asyncio.wait_for(release.wait(), timeout=5)
                return await FakeCollector().collect(limit)

        self.app[STATE].collector = BlockingCollector()
        request = asyncio.create_task(self.write('/api/sync', {}))
        try:
            await asyncio.wait_for(entered.wait(), 2)
            request.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await request
            response = await self.write('/api/sync', {})
            self.assertEqual(response.status, 429)
            release.set()
            await self.app[STATE].mail_task
            self.assertEqual(len(self.app[STATE].store.snapshot()['messages']), 1)
        finally:
            release.set()

    async def test_api_concurrency_limit_is_explicit(self):
        self.app[STATE].active = 4
        response = await self.client.get('/api/state')
        self.assertEqual(response.status, 429)
        self.app[STATE].active = 0

    async def test_missing_build_and_disabled_imap_are_explicit(self):
        (Path(self.temp.name) / 'index.html').unlink()
        self.assertEqual((await self.client.get('/')).status, 503)
        self.app[STATE].settings = Settings()
        response = await self.write('/api/sync', {})
        self.assertEqual(response.status, 503)


if __name__ == '__main__':
    unittest.main()
