"""SQLite privée et redémarrages HTTP, données synthétiques sans IMAP/LLM réel."""

import asyncio
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

import httpx
from aiohttp.test_utils import TestClient, TestServer

from support_e2 import ROOT
from support_domain import SupportStore
from support_storage import StateDB, StorageError, restore_store
from test_mail_runtime import settings
from test_web_app import FakeCollector
from web_app import STATE, create_app
from openrouter_provider import make_client
from support_provider import SupportProvider
from test_support_workflow import rich


class StorageTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(dir='/tmp/opencode')
        self.path = Path(self.temp.name) / 'tmp' / 'state.sqlite3'

    def tearDown(self):
        self.temp.cleanup()

    def test_roundtrip_keeps_versions_and_effects_without_reapplying(self):
        store = SupportStore()
        store.receive('alice@client.example', 'Fictif', 'Texte', '', ('test', 'INBOX', '1', '1'))
        proposal = store.propose('M-1', {'resume': 'Fictif'})
        store.revise(proposal['id'], 1, {'resume': 'Correction'}, 'nouveau')
        store.apply(proposal['id'], 2, 'action-fixture')
        db = StateDB(self.path)
        try:
            self.assertIsNone(db.load())
            db.save(store.snapshot())
        finally:
            db.close()
        db = StateDB(self.path)
        try:
            restored = restore_store(db.load())
            self.assertEqual(json.dumps(restored.snapshot()), json.dumps(store.snapshot()))
            self.assertEqual(restored.receive('alice@client.example', '', '', '',
                                             ('test', 'INBOX', '1', '1'))['id'], 'M-1')
            self.assertEqual(len(restored.snapshot()['effects']), 1)
            self.assertEqual(self.path.stat().st_mode & 0o777, 0o600)
        finally:
            db.close()

    def test_single_writer_and_corruption_never_reset_silently(self):
        db = StateDB(self.path)
        try:
            with self.assertRaises(StorageError):
                StateDB(self.path)
            db.save({'fixture': True})
            with db.connection:
                db.connection.execute("UPDATE snapshot SET payload='not-json secret-fixture'")
            with self.assertRaises(StorageError) as caught:
                db.load()
            self.assertNotIn('secret-fixture', str(caught.exception))
            self.assertEqual(db.connection.execute('SELECT payload FROM snapshot').fetchone()[0],
                             'not-json secret-fixture')
        finally:
            db.close()

    def test_symlink_and_invalid_store_are_rejected(self):
        self.path.parent.mkdir()
        target = Path(self.temp.name) / 'keep'
        target.write_text('fixture')
        self.path.symlink_to(target)
        with self.assertRaises(StorageError):
            StateDB(self.path)
        self.assertEqual(target.read_text(), 'fixture')
        for bad in ({}, {'clients': [], 'messages': [], 'tickets': [None],
                         'proposals': [], 'effects': []}):
            with self.assertRaises(StorageError):
                restore_store(bad)

    def test_sqlite_commit_failure_preserves_previous_snapshot(self):
        db = StateDB(self.path)
        try:
            db.save({'fixture': 1})
            db.connection.execute(
                "CREATE TRIGGER fail_update BEFORE UPDATE ON snapshot "
                "BEGIN SELECT RAISE(ABORT, 'secret-fixture'); END")
            with self.assertRaises(StorageError) as caught:
                db.save({'fixture': 2})
            self.assertEqual(str(caught.exception), 'storage_failed')
            self.assertEqual(db.load(), {'fixture': 1})
        finally:
            db.close()


class CursorCollector(FakeCollector):
    def __init__(self):
        super().__init__()
        self.cursor, self.validity = 0, None

    async def collect(self, limit=8):
        if self.cursor:
            return dict(messages=[], rejected=0, scanned=0)
        self.cursor, self.validity = 1, 1
        return await super().collect(limit)


class PersistentWebTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp = tempfile.TemporaryDirectory(dir='/tmp/opencode')
        self.path = Path(self.temp.name) / 'tmp' / 'state.sqlite3'
        self.clients = []
        self.databases = []

    async def asyncTearDown(self):
        for client in self.clients:
            await client.close()
        for db in self.databases:
            db.close()
        self.temp.cleanup()

    async def start(self, config=None, provider=None):
        db = StateDB(self.path)
        self.databases.append(db)
        app = create_app(config or settings(), collector=CursorCollector(), provider=provider, database=db)
        client = TestClient(TestServer(app))
        await client.start_server()
        self.clients.append(client)
        return client

    async def post(self, client, path, payload):
        origin = str(client.make_url('/')).rstrip('/')
        return await client.post(path, json=payload, headers={'Origin': origin})

    async def test_messages_decisions_and_cursor_survive_restart_without_replay(self):
        client = await self.start()
        self.assertEqual((await self.post(client, '/api/sync', {})).status, 200)
        response = await self.post(client, '/api/proposals', {'message_id': 'M-1', 'mode': 'manuel'})
        self.assertEqual(response.status, 201)
        response = await self.post(client, '/api/proposals/P-1/apply', {'version': 1, 'action_id': 'fixture'})
        self.assertEqual(response.status, 200)
        before = await (await client.get('/api/state')).json()
        await client.close()
        self.databases[-1].close()
        restarted = await self.start()
        after = await (await restarted.get('/api/state')).json()
        for key in ('messages', 'tickets', 'proposals', 'effects'):
            self.assertEqual(after[key], before[key])
        self.assertFalse(after['runtime']['memory_only'])
        result = await (await self.post(restarted, '/api/sync', {})).json()
        self.assertEqual(result, {'imported': 0, 'rejected': 0, 'scanned': 0})
        self.assertEqual(restarted.app[STATE].collector.cursor, 1)
        raw = sqlite3.connect(self.path)
        try:
            text = raw.execute('SELECT payload FROM snapshot').fetchone()[0]
            self.assertNotIn('local-test', text)
            self.assertNotIn('imap_password', text)
        finally:
            raw.close()

    async def test_write_failure_returns_503_and_blocks_further_operations(self):
        client = await self.start()
        db = self.databases[-1]
        with patch.object(db, 'save', side_effect=StorageError()):
            response = await self.post(client, '/api/sync', {})
        self.assertEqual(response.status, 503)
        self.assertEqual(await response.json(), {'error': 'storage_failed'})
        self.assertEqual((await client.get('/api/state')).status, 503)
        saved = db.load()
        self.assertEqual(saved['store']['messages'], [])
        self.assertEqual(saved['mail']['cursor'], 0)

    async def test_budget_is_saved_before_network_and_survives_disabled_provider_restart(self):
        seen = []

        def handler(request):
            seen.append(request)
            saved = self.databases[-1].load()
            self.assertEqual(saved['inference']['calls'], len(seen))
            self.assertTrue(any(outcome['status'] == 'en_attente'
                                for outcome in saved['inference']['outcomes'].values()))
            return httpx.Response(503) if len(seen) == 1 else httpx.Response(200, json=rich())

        async with make_client(httpx.MockTransport(handler)) as transport:
            config = settings(openrouter_enabled=True, openrouter_key='secret-fixture')
            client = await self.start(config, SupportProvider(transport, 'secret-fixture', source='double'))
            await self.post(client, '/api/sync', {})
            response = await self.post(client, '/api/proposals', {'message_id': 'M-1', 'mode': 'llm'})
            self.assertEqual(response.status, 502)
            await client.close()
            self.databases[-1].close()
            disabled = await self.start()
            state = await (await disabled.get('/api/state')).json()
            self.assertEqual(state['runtime']['calls'], 1)
            await disabled.close()
            self.databases[-1].close()
            restarted = await self.start(config, SupportProvider(transport, 'secret-fixture', source='double'))
            for _ in range(3):
                response = await self.post(restarted, '/api/proposals', {'message_id': 'M-1', 'mode': 'llm'})
                self.assertEqual(response.status, 201)
            response = await self.post(restarted, '/api/proposals', {'message_id': 'M-1', 'mode': 'llm'})
            self.assertEqual(response.status, 429)
            self.assertEqual(len(seen), 4)
            self.assertNotIn('secret-fixture', json.dumps(self.databases[-1].load()))

    async def test_disconnected_sync_is_saved_by_background_task(self):
        client = await self.start()
        entered, release = asyncio.Event(), asyncio.Event()

        class BlockingCollector(CursorCollector):
            async def collect(self, limit):
                entered.set()
                await release.wait()
                return await super().collect(limit)

        client.app[STATE].collector = BlockingCollector()
        task = asyncio.create_task(self.post(client, '/api/sync', {}))
        try:
            await asyncio.wait_for(entered.wait(), 2)
            task.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await task
            release.set()
            await asyncio.wait_for(client.app[STATE].mail_task, 2)
            data = self.databases[-1].load()
            self.assertEqual(len(data['store']['messages']), 1)
            self.assertEqual(data['mail']['cursor'], 1)
        finally:
            release.set()
