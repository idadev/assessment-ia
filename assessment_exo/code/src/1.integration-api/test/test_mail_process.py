"""Vraies échéances/processus, fausses connexions IMAP : aucun serveur mail."""

import asyncio
import json
import os
from pathlib import Path
import sys
import tempfile
from time import monotonic
import unittest

from aiohttp.test_utils import TestClient, TestServer

from support_e2 import ROOT, TESTS
from support_mail import MailError
from support_mail_process import MailProcess, STOP_TIMEOUT
from test_mail_runtime import settings
from web_app import STATE, create_app


WORKER = r'''
import os, sys, threading
from pathlib import Path
sys.path[:0] = [sys.argv[1], sys.argv[2]]
from support_mail import MailCollector
from support_mail_worker import main
from test_mail_runtime import FakeIMAP
mode, marker = sys.argv[3], Path(sys.argv[4])
if mode == 'oversize':
    sys.stdout.buffer.write(b'x' * 524289)
    sys.stdout.buffer.flush()
    threading.Event().wait()
def block():
    marker.write_text(str(os.getpid()))
    threading.Event().wait()
def collector_factory(settings):
    def connect(settings):
        if mode == 'connect':
            block()
        fake = FakeIMAP()
        if mode == 'auth':
            import imaplib
            def refused(*args):
                raise imaplib.IMAP4.error('secret-fixture server text')
            fake.login = refused
        if mode == 'controls':
            raw = (b'From: alice@client.example\r\nSubject: EXEMPLE FICTIF\r\n\r\n'
                   + b'\x01' * 8000)
            fake.messages = {uid: raw for uid in range(1, 9)}
        if mode == 'logout':
            fake.logout = block
        return fake
    return MailCollector(settings, factory=connect)
raise SystemExit(main(collector_factory))
'''


class ScriptedMailProcess(MailProcess):
    """Injection privée : l'application ne choisit jamais de commande depuis le web."""

    def __init__(self, settings, mode, marker, **kwargs):
        super().__init__(settings, **kwargs)
        self.mode, self.marker = mode, marker

    async def _start(self):
        return await asyncio.create_subprocess_exec(
            sys.executable, '-I', '-B', '-c', WORKER,
            str(ROOT / '1.integration-api'), str(TESTS), self.mode, str(self.marker),
            stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL, limit=16384, env={})


class OutputMailProcess(MailProcess):
    """Sortie d'enfant synthétique, indépendante de tout serveur ou .env."""

    def __init__(self, raw, exitcode=0):
        super().__init__(settings())
        self.raw, self.exitcode = raw, exitcode

    async def _start(self):
        return await asyncio.create_subprocess_exec(
            sys.executable, '-I', '-B', '-c',
            'import sys; sys.stdin.buffer.read(); '
            'sys.stdout.buffer.write(bytes.fromhex(sys.argv[1])); sys.exit(int(sys.argv[2]))',
            self.raw.hex(), str(self.exitcode),
            stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL, env={})


async def wait_marker(path):
    async with asyncio.timeout(3):
        while not path.exists():
            await asyncio.sleep(0.01)
    return int(path.read_text())


class MailProcessTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp = tempfile.TemporaryDirectory(dir='/tmp/opencode')
        self.marker = Path(self.temp.name) / 'blocked'

    async def asyncTearDown(self):
        self.temp.cleanup()

    def assert_reaped(self, worker):
        self.assertIsNotNone(worker.process.returncode)
        self.assertFalse(worker.busy)
        with self.assertRaises(ProcessLookupError):
            os.kill(worker.process.pid, 0)

    async def test_connection_factory_and_logout_are_killed_before_global_deadline(self):
        for mode in ('connect', 'logout'):
            marker = self.marker.with_name(mode)
            worker = ScriptedMailProcess(settings(), mode, marker,
                                         timeout=1.2, reap_timeout=0.3)
            started = monotonic()
            task = asyncio.create_task(worker.collect())
            await wait_marker(marker)
            with self.assertRaisesRegex(MailError, '^imap_deadline$'):
                await task
            elapsed = monotonic() - started
            self.assertLess(elapsed, 1.8)
            self.assertEqual(worker.cursor, 0)
            self.assertIsNone(worker.validity)
            self.assert_reaped(worker)
            print(f'IMAP {mode}: délai 1.2 s, terminé en {elapsed:.3f} s, enfant récolté')

    async def test_success_commits_cursor_only_after_close_and_resumes(self):
        worker = ScriptedMailProcess(settings(), 'success', self.marker)
        result = await worker.collect()
        self.assertEqual(len(result['messages']), 1)
        self.assertIsInstance(result['messages'][0]['transport'], tuple)
        self.assertEqual((worker.cursor, worker.validity), (1, 1))
        self.assert_reaped(worker)
        self.assertEqual((await worker.collect())['messages'], [])
        self.assert_reaped(worker)

    async def test_cancel_and_reject_second_collection_until_child_is_reaped(self):
        worker = ScriptedMailProcess(settings(), 'connect', self.marker)
        task = asyncio.create_task(worker.collect())
        await wait_marker(self.marker)
        try:
            with self.assertRaises(MailError):
                await worker.collect()
        finally:
            task.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await task
        self.assertEqual(worker.cursor, 0)
        self.assert_reaped(worker)

    async def test_disabled_does_not_spawn(self):
        from support_config import Settings
        worker = MailProcess(Settings())
        with self.assertRaisesRegex(MailError, '^imap_disabled$'):
            await worker.collect()
        self.assertIsNone(worker.process)

    async def test_fixed_worker_entrypoint_rejects_disabled_mail_without_network(self):
        import json
        from support_config import Settings
        worker = MailProcess(Settings())
        process = await worker._start()
        try:
            payload = json.dumps(dict(settings=dict(imap_enabled=False,
                                                    imap_password='secret-fixture'),
                                      cursor=0, validity=None, limit=1)).encode()
            output, _ = await asyncio.wait_for(process.communicate(payload), 2)
            self.assertEqual(process.returncode, 1)
            self.assertEqual(json.loads(output), {'error': 'imap_disabled', 'stage': 'config'})
            self.assertNotIn(b'secret-fixture', output)
        finally:
            await worker._reap(process)

    async def test_auth_diagnostic_crosses_real_worker_without_secret_or_cursor_commit(self):
        worker = ScriptedMailProcess(settings(), 'auth', self.marker)
        with self.assertRaises(MailError) as caught:
            await worker.collect()
        self.assertEqual(caught.exception.diagnostic(), {'error': 'imap_auth_failed', 'stage': 'login'})
        self.assertNotIn('secret-fixture', str(caught.exception))
        self.assertEqual((worker.cursor, worker.validity), (0, None))
        self.assert_reaped(worker)

    async def test_invalid_ipc_and_unexpected_exit_never_commit_cursors(self):
        cases = [
            (b'not-json secret-fixture', 0, 'imap_worker_result'),
            (b'{}', 0, 'imap_worker_result'),
            (json.dumps({'error': 'secret-fixture', 'stage': 'login'}).encode(), 1, 'imap_worker_result'),
            (json.dumps({'error': 'imap_auth_failed', 'stage': 'secret-fixture'}).encode(), 1, 'imap_worker_result'),
            (json.dumps({'error': [], 'stage': 'login'}).encode(), 1, 'imap_worker_result'),
            (json.dumps({'error': 'imap_auth_failed', 'stage': 'login', 'extra': 'secret-fixture'}).encode(), 1, 'imap_worker_result'),
            (json.dumps({'error': 'imap_auth_failed', 'stage': 'login'}).encode(), 0, 'imap_worker_result'),
            (b'', 2, 'imap_worker_failed'),
        ]
        good = dict(result=dict(messages=[], rejected=0, scanned=1), cursor=1, validity=1)
        for change in (
            {'cursor': True}, {'cursor': 9}, {'validity': 0},
            {'result': dict(messages=[], rejected=2, scanned=1)},
            {'result': dict(messages=[{'transport': 'secret-fixture'}], rejected=0, scanned=1)},
        ):
            cases.append((json.dumps(dict(good, **change)).encode(), 0, 'imap_worker_result'))
        message = dict(email='alice@client.example', subject='Fixture', text='Fictif', date='',
                       transport=['test', 'INBOX', '1', '1'])
        for change in ({'text': []}, {'text': '\ud800'}, {'subject': 'x' * 513},
                       {'email': []}, {'transport': 'abcd'}, {'extra': 'secret-fixture'}):
            result = dict(messages=[dict(message, **change)], rejected=0, scanned=1)
            cases.append((json.dumps(dict(good, result=result)).encode(), 0, 'imap_worker_result'))
        for raw, status, code in cases:
            with self.subTest(status=status, code=code, size=len(raw)):
                worker = OutputMailProcess(raw, status)
                with self.assertRaises(MailError) as caught:
                    await worker.collect()
                self.assertEqual(caught.exception.diagnostic(), {'error': code, 'stage': 'worker_result'})
                self.assertNotIn('secret-fixture', str(caught.exception))
                self.assertEqual((worker.cursor, worker.validity), (0, None))
                self.assert_reaped(worker)

    async def test_launch_failure_is_distinct_and_allows_retry(self):
        from unittest.mock import AsyncMock, patch
        worker = MailProcess(settings())
        with patch.object(worker, '_start', AsyncMock(side_effect=OSError('secret-fixture'))):
            with self.assertRaises(MailError) as caught:
                await worker.collect()
        self.assertEqual(caught.exception.diagnostic(),
                         {'error': 'imap_worker_start_failed', 'stage': 'worker_start'})
        self.assertFalse(worker.busy)
        self.assertEqual((worker.cursor, worker.validity), (0, None))

    async def test_cleanup_failure_is_distinct(self):
        from unittest.mock import AsyncMock, Mock
        worker = MailProcess(settings())
        process = Mock(returncode=None)
        process.communicate = AsyncMock(side_effect=TimeoutError('secret-fixture'))
        with self.assertRaises(MailError) as caught:
            await worker._reap(process)
        self.assertEqual(caught.exception.diagnostic(),
                         {'error': 'imap_cleanup_failed', 'stage': 'cleanup'})
        process.kill.assert_called_once()

    async def test_ipc_budget_preserves_eight_valid_texts_with_json_escaping(self):
        from support_mail_process import MAX_RESULT
        from support_mail_worker import MAX_RESULT as WORKER_MAX_RESULT
        self.assertEqual(MAX_RESULT, WORKER_MAX_RESULT)
        worker = ScriptedMailProcess(settings(), 'controls', self.marker)
        result = await worker.collect()
        self.assertEqual(len(result['messages']), 8)
        self.assertTrue(all(len(m['text']) == 8000 for m in result['messages']))
        self.assertEqual(worker.cursor, 8)
        self.assert_reaped(worker)

    async def test_oversized_ipc_output_is_rejected_and_process_reaped(self):
        worker = ScriptedMailProcess(settings(), 'oversize', self.marker)
        with self.assertRaises(MailError):
            await worker.collect()
        self.assertEqual(worker.cursor, 0)
        self.assert_reaped(worker)

    async def test_service_shutdown_cancels_active_http_sync_and_reaps_child(self):
        worker = ScriptedMailProcess(settings(), 'connect', self.marker)
        app = create_app(settings(), collector=worker)
        client = TestClient(TestServer(app, shutdown_timeout=35))
        await client.start_server()
        origin = str(client.make_url('/')).rstrip('/')
        request = asyncio.create_task(client.post('/api/sync', json={},
                                                  headers={'Origin': origin}))
        try:
            await wait_marker(self.marker)
            started = monotonic()
            await asyncio.wait_for(client.close(), timeout=STOP_TIMEOUT + 1)
            elapsed = monotonic() - started
            self.assertLess(elapsed, STOP_TIMEOUT + 0.5)
            self.assertTrue(app[STATE].mail_task.done())
            self.assert_reaped(worker)
            self.assertEqual(app[STATE].store.snapshot()['messages'], [])
            print(f'Arrêt HTTP avec connexion IMAP bloquée : {elapsed:.3f} s, enfant récolté')
        finally:
            await client.close()
            await asyncio.gather(request, return_exceptions=True)

    async def test_server_process_exits_on_sigterm_with_blocked_connection(self):
        # Exécuter réellement web_app.main(), sans lire .env ni contacter un serveur.
        server_code = r'''
import asyncio, sys
from pathlib import Path
sys.path[:0] = [sys.argv[1], sys.argv[2]]
import web_app
from test_mail_process import ScriptedMailProcess
from test_mail_runtime import settings
original = web_app.create_app
def create_app(config, **kwargs):
    worker = ScriptedMailProcess(config, 'connect', Path(sys.argv[3]))
    app = original(config, collector=worker, **kwargs)
    async def start(app):
        task = asyncio.create_task(worker.collect())
        app[web_app.STATE].mail_task = task
        task.add_done_callback(lambda t: t.exception() if not t.cancelled() else None)
    app.on_startup.append(start)
    return app
web_app.create_app = create_app
web_app.load_settings = lambda: settings()
# Port éphémère pour ce contrôle ; même web.run_app et mêmes hooks d'arrêt.
run = web_app.web.run_app
web_app.web.run_app = lambda app, **kw: run(app, **dict(kw, port=0))
raise SystemExit(web_app.main(database_path=None))
'''
        server = await asyncio.create_subprocess_exec(
            sys.executable, '-I', '-B', '-c', server_code,
            str(ROOT / '1.integration-api'), str(TESTS), str(self.marker),
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE, env={})
        try:
            worker_pid = await wait_marker(self.marker)
            started = monotonic()
            server.terminate()
            output, errors = await asyncio.wait_for(server.communicate(), STOP_TIMEOUT + 1)
            elapsed = monotonic() - started
            self.assertEqual(server.returncode, 0, errors.decode())
            self.assertLess(elapsed, STOP_TIMEOUT + 0.5)
            self.assertNotIn(b'local-test', output + errors)
            with self.assertRaises(ProcessLookupError):
                os.kill(worker_pid, 0)
            print(f'web_app.main SIGTERM : sortie 0 en {elapsed:.3f} s, enfant récolté')
        finally:
            if server.returncode is None:
                server.kill()
                await asyncio.wait_for(server.communicate(), 2)
