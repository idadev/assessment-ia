"""Borne externe IMAP : connexion, lecture et fermeture dans un enfant tuable."""

import asyncio
import json
from pathlib import Path
import sys

from support_mail import MAIL_ERROR_CODES, MAIL_ERROR_STAGES, MailError
from api_bench import BoundaryError
from support_domain import CLIENTS, bounded_text


IMAP_TIMEOUT = 30
REAP_TIMEOUT = 2
STOP_TIMEOUT = 3
# Huit textes de 8 Kio peuvent grossir six fois par échappement JSON.
MAX_RESULT = 524288


class MailProcess:
    def __init__(self, settings, *, timeout=IMAP_TIMEOUT, reap_timeout=REAP_TIMEOUT):
        # Les valeurs réduites ne servent qu'aux tests privés, jamais à étendre la borne.
        if not 0 < reap_timeout < timeout <= IMAP_TIMEOUT or reap_timeout > REAP_TIMEOUT:
            raise ValueError('Délais IMAP hors contrat')
        self.settings = settings
        self.timeout = timeout
        self.reap_timeout = reap_timeout
        self.cursor = 0
        self.validity = None
        self.process = None
        self.busy = False

    async def _start(self):
        return await asyncio.create_subprocess_exec(
            sys.executable, '-I', '-B', str(Path(__file__).with_name('support_mail_worker.py')),
            stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL, limit=16384, env={})

    async def _reap(self, process):
        if process.returncode is None:
            try:
                process.kill()
            except ProcessLookupError:
                pass
        try:
            # Drainer aussi stdout : wait() seul peut bloquer sur un pipe plein.
            await asyncio.wait_for(process.communicate(), timeout=self.reap_timeout)
        except TimeoutError:
            raise MailError('imap_cleanup_failed', stage='cleanup') from None

    async def collect(self, limit=8):
        if not self.settings.imap_enabled:
            raise MailError('imap_disabled', stage='config')
        if type(limit) is not int or not 1 <= limit <= 8 or self.busy:
            raise MailError('imap_batch_budget', stage='config')
        config = {key: getattr(self.settings, key) for key in (
            'imap_enabled', 'imap_local_test', 'imap_host', 'imap_port',
            'imap_user', 'imap_password', 'imap_mailbox')}
        payload = json.dumps(dict(settings=config, cursor=self.cursor,
                                  validity=self.validity, limit=limit)).encode('utf-8')
        if len(payload) > 8192:
            raise MailError('imap_config_budget', stage='config')
        process = None
        self.busy = True
        stage = 'worker_start'
        try:
            # Réserver deux secondes à SIGKILL + collecte du statut. Le compteur
            # commence AVANT l'établissement : DNS, TLS et LOGIN sont inclus.
            async with asyncio.timeout(self.timeout - self.reap_timeout):
                process = await self._start()
                self.process = process
                stage = 'worker_result'
                process.stdin.write(payload)
                await process.stdin.drain()
                process.stdin.close()
                raw = bytearray()
                while chunk := await process.stdout.read(min(8192, MAX_RESULT + 1 - len(raw))):
                    raw.extend(chunk)
                    if len(raw) > MAX_RESULT:
                        raise MailError('imap_response_budget', stage=stage)
                await process.wait()
                if process.returncode not in (0, 1):
                    raise MailError('imap_worker_failed', stage=stage)
                try:
                    data = json.loads(raw)
                except (ValueError, UnicodeError, RecursionError):
                    raise MailError('imap_worker_result', stage=stage) from None
                if process.returncode == 1:
                    if (not isinstance(data, dict) or set(data) != {'error', 'stage'}
                            or type(data['error']) is not str or data['error'] not in MAIL_ERROR_CODES
                            or type(data['stage']) is not str or data['stage'] not in MAIL_ERROR_STAGES):
                        raise MailError('imap_worker_result', stage=stage)
                    raise MailError(data['error'], stage=data['stage'])
                if (not isinstance(data, dict) or set(data) != {'result', 'cursor', 'validity'}
                        or type(data['cursor']) is not int or not 0 <= data['cursor'] <= 4294967295
                        or type(data['validity']) is not int or not 1 <= data['validity'] <= 4294967295):
                    raise MailError('imap_worker_result', stage=stage)
                result = data['result']
                base_cursor = self.cursor if self.validity == data['validity'] else 0
                if (not isinstance(result, dict) or set(result) != {'messages', 'rejected', 'scanned'}
                        or not isinstance(result['messages'], list) or len(result['messages']) > limit
                        or any(type(result[k]) is not int or not 0 <= result[k] <= limit
                               for k in ('rejected', 'scanned'))
                        or result['rejected'] + len(result['messages']) > result['scanned']
                        or data['cursor'] - base_cursor != result['scanned']):
                    raise MailError('imap_worker_result', stage=stage)
                for message in result['messages']:
                    if (not isinstance(message, dict) or set(message) != {
                            'email', 'subject', 'text', 'date', 'transport'}
                            or not isinstance(message['email'], str) or message['email'] not in CLIENTS
                            or not isinstance(message['transport'], list) or len(message['transport']) != 4
                            or not all(isinstance(x, str) and x and len(x) <= 256
                                       for x in message['transport'])):
                        raise MailError('imap_worker_result', stage=stage)
                    bounded_text(message['subject'], 512)
                    bounded_text(message['text'])
                    bounded_text(message['date'], 128)
                    message['transport'] = tuple(message['transport'])
        except TimeoutError:
            raise MailError('imap_deadline', stage='collect') from None
        except MailError:
            raise
        except (OSError, ValueError, KeyError, TypeError, BoundaryError):
            code = 'imap_worker_start_failed' if stage == 'worker_start' else 'imap_worker_result'
            raise MailError(code, stage=stage) from None
        finally:
            try:
                if process is not None:
                    await self._reap(process)
            finally:
                # Une libération échouée ne permet pas un second enfant vivant.
                self.busy = process is not None and process.returncode is None
        # Échec, échéance et annulation n'avancent jamais le curseur du parent.
        self.cursor, self.validity = data['cursor'], data['validity']
        return result
