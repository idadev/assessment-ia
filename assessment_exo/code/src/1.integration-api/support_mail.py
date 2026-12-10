"""Réception IMAP bornée et parsing MIME ; aucun SMTP ou appel LLM."""

import imaplib
import hashlib
import re
import ssl
from email import policy
from email.parser import BytesParser
from time import monotonic

from api_bench import BoundaryError
from support_domain import CLIENTS


MAIL_ERROR_CODES = frozenset({
    'imap_sync_failed', 'imap_connection_failed', 'imap_tls_failed',
    'imap_auth_failed', 'imap_mailbox_failed', 'imap_protocol_failed',
    'imap_socket_timeout', 'imap_deadline', 'imap_response_budget',
    'imap_disabled', 'imap_batch_budget', 'imap_config_budget',
    'imap_uid_metadata', 'imap_metadata', 'imap_body', 'imap_command',
    'imap_worker_start_failed', 'imap_worker_failed', 'imap_worker_result',
    'imap_cleanup_failed', 'local_host_required',
    'message_size', 'headers_size', 'sender_invalid', 'sender_unknown',
    'mime_parts', 'text_size', 'mime_invalid',
})
MAIL_ERROR_STAGES = frozenset({
    'unknown', 'config', 'connect', 'login', 'select', 'metadata',
    'fetch_headers', 'fetch_body', 'collect', 'worker_start', 'worker_result', 'cleanup',
})


class MailError(ValueError):
    """Seuls des codes/étapes fixes franchissent la frontière collecteur → HTTP."""

    def __init__(self, code='imap_sync_failed', *, stage='unknown'):
        self.code = code if type(code) is str and code in MAIL_ERROR_CODES else 'imap_sync_failed'
        self.stage = stage if type(stage) is str and stage in MAIL_ERROR_STAGES else 'unknown'
        super().__init__(self.code)

    def diagnostic(self):
        return {'error': self.code, 'stage': self.stage}


class BoundedReads:
    """Limiter aussi les littéraux annoncés par le serveur avant allocation."""
    remaining = 1048576

    def __init__(self, *args, **kwargs):
        self.deadline = monotonic() + 30
        try:
            super().__init__(*args, **kwargs)
        except (OSError, ValueError, imaplib.IMAP4.error, EOFError):
            try:
                self.shutdown()
            except (AttributeError, OSError):
                pass
            raise

    def _chunk(self, size):
        left = self.deadline - monotonic()
        if left <= 0:
            raise MailError('imap_deadline')
        self.sock.settimeout(min(5, left))
        return self.file.read1(size)

    def read(self, size):
        if size < 0 or size > 65536 or size > self.remaining:
            raise MailError('imap_response_budget')
        parts = []
        left = size
        while left:
            chunk = self._chunk(min(left, 8192))
            if not chunk:
                break
            parts.append(chunk)
            left -= len(chunk)
        data = b''.join(parts)
        self.remaining -= len(data)
        return data

    def readline(self):
        data = bytearray()
        while len(data) < min(8193, self.remaining + 1):
            chunk = self._chunk(1)
            if not chunk:
                break
            data.extend(chunk)
            if chunk == b'\n':
                break
        if len(data) > 8192 or len(data) > self.remaining:
            raise MailError('imap_response_budget')
        self.remaining -= len(data)
        return bytes(data)


class SafeIMAP(BoundedReads, imaplib.IMAP4):
    pass


class SafeIMAPSSL(BoundedReads, imaplib.IMAP4_SSL):
    pass


def connect(settings):
    if settings.imap_local_test:
        if settings.imap_host != '127.0.0.1':
            raise MailError('local_host_required')
        return SafeIMAP('127.0.0.1', settings.imap_port, timeout=5)
    return SafeIMAPSSL(settings.imap_host, settings.imap_port,
                       ssl_context=ssl.create_default_context(), timeout=5)


def parse_mail(raw):
    if not isinstance(raw, bytes) or len(raw) > 65536:
        raise MailError('message_size')
    separator = raw.find(b'\r\n\r\n')
    if separator < 0:
        separator = raw.find(b'\n\n')
    if separator < 0 or separator > 8192:
        raise MailError('headers_size')
    try:
        parsed = BytesParser(policy=policy.default).parsebytes(raw)
        headers = parsed.get_all('From', [])
        if len(headers) != 1 or headers[0].defects:
            raise MailError('sender_invalid')
        addresses = headers[0].addresses
        if len(addresses) != 1 or addresses[0].addr_spec not in CLIENTS:
            raise MailError('sender_unknown')
        for index, _ in enumerate(parsed.walk()):
            if index >= 32:
                raise MailError('mime_parts')
        body = parsed.get_body(preferencelist=('plain', 'html'))
        text = body.get_content() if body is not None else None
        if not isinstance(text, str) or len(text.encode('utf-8')) > 8192:
            raise MailError('text_size')
        subject, date = str(parsed.get('Subject', '')), str(parsed.get('Date', ''))
        if len(subject.encode('utf-8')) > 512 or len(date.encode('utf-8')) > 128:
            raise MailError('headers_size')
        return dict(email=addresses[0].addr_spec, subject=subject, text=text, date=date)
    except MailError:
        raise
    except (ValueError, TypeError, LookupError, UnicodeError, RecursionError):
        raise MailError('mime_invalid') from None


def checked(result):
    status, data = result
    if status != 'OK':
        raise MailError('imap_command')
    return data


class MailCollector:
    """Adaptateur bloquant interne : utiliser MailProcess depuis le serveur.

    Les délais socket/lecture sont coopératifs ; seule la borne du processus
    superviseur couvre aussi DNS, fabrique de connexion et fermeture bloqués.
    """
    def __init__(self, settings, factory=connect):
        self.settings = settings
        self.factory = factory
        self.cursor = 0
        self.validity = None

    def collect(self, limit=8):
        """Retourner au plus huit messages ; aucun magasin partagé écrit ici."""
        if not self.settings.imap_enabled:
            raise MailError('imap_disabled', stage='config')
        if type(limit) is not int or not 1 <= limit <= 8:
            raise MailError('imap_batch_budget', stage='config')
        previous_cursor, previous_validity = self.cursor, self.validity
        started = monotonic()
        client = None
        received = []
        rejected = 0
        scanned = 0
        total = 0
        stage = 'connect'
        try:
            client = self.factory(self.settings)
            if isinstance(client, BoundedReads):
                client.deadline = started + 30

            def step(method, *args, **kwargs):
                left = 30 - (monotonic() - started)
                if left <= 0:
                    raise MailError('imap_deadline')
                sock = getattr(client, 'sock', None)
                if sock is not None:
                    sock.settimeout(min(5, left))
                return method(*args, **kwargs)

            stage = 'login'
            checked(step(client.login, self.settings.imap_user, self.settings.imap_password))
            stage = 'select'
            checked(step(client.select, self.settings.imap_mailbox, readonly=True))
            stage = 'metadata'
            validity_data = client.response('UIDVALIDITY')[1]
            next_data = client.response('UIDNEXT')[1]
            if (not validity_data or not next_data
                    or len(validity_data) != 1 or len(next_data) != 1
                    or any(not isinstance(value, bytes) or not value.isdigit()
                           for value in (validity_data[0], next_data[0]))):
                raise MailError('imap_uid_metadata')
            validity, next_uid = int(validity_data[0]), int(next_data[0])
            if not 1 <= validity <= 4294967295 or not 1 <= next_uid <= 4294967295:
                raise MailError('imap_uid_metadata')
            if self.validity != validity:
                self.cursor = 0
                self.validity = validity
            stop = min(next_uid - 1, self.cursor + limit)
            if stop <= self.cursor:
                return dict(messages=[], rejected=0, scanned=0)
            data = checked(step(client.uid, 'FETCH', f'{self.cursor + 1}:{stop}', '(UID RFC822.SIZE)'))
            sizes = {}
            for row in data:
                if row is None:
                    continue
                if not isinstance(row, bytes) or len(row) > 8192:
                    raise MailError('imap_metadata')
                match = re.search(rb'UID (\d+).*RFC822.SIZE (\d+)', row)
                if match is None:
                    match = re.search(rb'RFC822.SIZE (\d+).*UID (\d+)', row)
                    if match is None:
                        raise MailError('imap_metadata')
                    size, uid = map(int, match.groups())
                else:
                    uid, size = map(int, match.groups())
                if not self.cursor < uid <= stop or uid in sizes:
                    raise MailError('imap_metadata')
                sizes[uid] = size
            for uid in range(self.cursor + 1, stop + 1):
                if monotonic() - started >= 30:
                    raise MailError('imap_deadline')
                scanned += 1
                if uid not in sizes:
                    self.cursor = uid
                    continue
                if sizes[uid] > 65536:
                    rejected += 1
                    self.cursor = uid
                    continue
                stage = 'fetch_headers'
                headers = checked(step(client.uid, 'FETCH', str(uid),
                                       '(UID BODY.PEEK[HEADER]<0.8193>)'))
                head = self._literal(headers, uid)
                total += len(head)
                if len(head) > 8192:
                    rejected += 1
                    self.cursor = uid
                    continue
                stage = 'fetch_body'
                body = checked(step(client.uid, 'FETCH', str(uid), '(UID BODY.PEEK[]<0.65537>)'))
                raw = self._literal(body, uid)
                total += len(raw)
                if total > 1048576:
                    raise MailError('imap_response_budget')
                try:
                    message = parse_mail(raw)
                    account = hashlib.sha256(
                        f'{self.settings.imap_host}:{self.settings.imap_port}/{self.settings.imap_user}'.encode()
                    ).hexdigest()
                    message['transport'] = (
                        account,
                        self.settings.imap_mailbox, str(validity), str(uid))
                    received.append(message)
                except MailError:
                    rejected += 1
                self.cursor = uid
            return dict(messages=received, rejected=rejected, scanned=scanned)
        except (OSError, imaplib.IMAP4.error, ValueError, TypeError, IndexError, EOFError) as error:
            # Ne pas exposer les réponses libres du serveur ou les identifiants.
            self.cursor, self.validity = previous_cursor, previous_validity
            if isinstance(error, MailError):
                code = error.code
                if code == 'imap_command':
                    code = {'login': 'imap_auth_failed', 'select': 'imap_mailbox_failed'}.get(
                        stage, 'imap_protocol_failed')
            elif isinstance(error, TimeoutError):
                code = 'imap_socket_timeout'
            elif isinstance(error, ssl.SSLError):
                code = 'imap_tls_failed'
            elif isinstance(error, (imaplib.IMAP4.abort, EOFError)):
                code = 'imap_protocol_failed'
            elif isinstance(error, imaplib.IMAP4.error):
                code = {'login': 'imap_auth_failed', 'select': 'imap_mailbox_failed'}.get(
                    stage, 'imap_protocol_failed')
            elif isinstance(error, OSError):
                code = 'imap_connection_failed'
            else:
                code = 'imap_protocol_failed'
            raise MailError(code, stage=stage) from None
        finally:
            if client is not None:
                try:
                    sock = getattr(client, 'sock', None)
                    if sock is not None:
                        sock.settimeout(max(0.1, min(5, 30 - (monotonic() - started))))
                    client.logout()
                except (OSError, imaplib.IMAP4.error, MailError):
                    pass
                finally:
                    if isinstance(client, BoundedReads):
                        try:
                            client.shutdown()
                        except OSError:
                            # logout() a déjà fermé le socket ; le second shutdown
                            # ne doit pas masquer une réception ou son erreur initiale.
                            pass

    @staticmethod
    def _literal(data, uid):
        chunks = [row for row in data if isinstance(row, tuple)]
        if len(chunks) != 1 or len(chunks[0]) != 2:
            raise MailError('imap_body')
        header, raw = chunks[0]
        if (not isinstance(header, bytes) or not isinstance(raw, bytes)
                or re.search(rb'\bUID ' + str(uid).encode() + rb'\b', header) is None):
            raise MailError('imap_body')
        return raw
