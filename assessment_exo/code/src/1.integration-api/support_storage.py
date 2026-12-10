"""Un instantané JSON versionné dans SQLite ; données synthétiques uniquement."""

from copy import deepcopy
import fcntl
import json
import os
from pathlib import Path
import sqlite3

from api_bench import BoundaryError
from support_domain import ACTIONS, CLIENTS, SupportStore, bounded_text, checked_fields


MAX_SNAPSHOT = 16777216


class StorageError(ValueError):
    """Erreur fixe : ne jamais exposer le chemin ou le contenu de la base."""

    def __init__(self):
        super().__init__('storage_failed')


class StateDB:
    """Un seul processus écrivain ; commit SQLite avant tout succès HTTP."""

    def __init__(self, path):
        self.connection = None
        self.fd = None
        path = Path(path)
        try:
            if path.parent.is_symlink() or path.is_symlink():
                raise StorageError()
            path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            self.fd = os.open(path, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
            if os.fstat(self.fd).st_nlink != 1:
                raise StorageError()
            fcntl.flock(self.fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            os.fchmod(self.fd, 0o600)
            self.connection = sqlite3.connect(path, timeout=0.2, isolation_level='DEFERRED')
            self.connection.execute('PRAGMA journal_mode=DELETE')
            self.connection.execute('PRAGMA synchronous=FULL')
            self.connection.execute(
                'CREATE TABLE IF NOT EXISTS snapshot '
                '(id INTEGER PRIMARY KEY CHECK(id=1), version INTEGER NOT NULL, payload TEXT NOT NULL)')
        except (OSError, sqlite3.Error, StorageError):
            self.close()
            raise StorageError() from None

    def load(self):
        try:
            row = self.connection.execute('SELECT version, length(payload) FROM snapshot WHERE id=1').fetchone()
            if row is None:
                return None
            if row[0] != 1 or not 0 < row[1] <= MAX_SNAPSHOT:
                raise StorageError()
            raw = self.connection.execute('SELECT payload FROM snapshot WHERE id=1').fetchone()[0]
            if len(raw.encode('utf-8')) > MAX_SNAPSHOT:
                raise StorageError()
            return json.loads(raw)
        except (sqlite3.Error, ValueError, TypeError, RecursionError):
            raise StorageError() from None

    def save(self, payload):
        try:
            raw = json.dumps(payload, ensure_ascii=False, allow_nan=False)
            if len(raw.encode('utf-8')) > MAX_SNAPSHOT:
                raise StorageError()
            with self.connection:
                self.connection.execute(
                    'INSERT INTO snapshot VALUES (1, 1, ?) '
                    'ON CONFLICT(id) DO UPDATE SET version=1, payload=excluded.payload', (raw,))
        except (sqlite3.Error, ValueError, TypeError, RecursionError):
            raise StorageError() from None

    def close(self):
        if self.connection is not None:
            self.connection.close()
            self.connection = None
        if self.fd is not None:
            os.close(self.fd)
            self.fd = None


def restore_store(data):
    """Reconstituer sans réappliquer les décisions ni leurs effets."""
    try:
        if not isinstance(data, dict) or set(data) != {'clients', 'messages', 'tickets', 'proposals', 'effects'}:
            raise StorageError()
        store = SupportStore()
        if data['clients'] != sorted(CLIENTS):
            raise StorageError()
        for key, limit in (('messages', store.MAX_MESSAGES), ('tickets', store.MAX_TICKETS),
                           ('proposals', store.MAX_PROPOSALS), ('effects', store.MAX_EFFECTS)):
            if not isinstance(data[key], list) or len(data[key]) > limit:
                raise StorageError()
        for index, message in enumerate(data['messages'], 1):
            values = dict(message)
            mid = values.pop('id')
            if not isinstance(values['transport'], list):
                raise StorageError()
            values['transport'] = tuple(values['transport'])
            restored = store.receive(**values)
            if mid != f'M-{index}' or restored['id'] != mid:
                raise StorageError()

        def ticket(value):
            if value is None:
                return
            if (not isinstance(value, dict) or set(value) != {
                    'id', 'email', 'status', 'version', 'message_ids', 'fields'}
                    or value['email'] not in CLIENTS or value['status'] not in ('ouvert', 'ferme')
                    or type(value['version']) is not int or value['version'] < 1
                    or not isinstance(value['message_ids'], list) or len(value['message_ids']) > store.MAX_MESSAGES):
                raise StorageError()
            checked_fields(value['fields'])
            for mid in value['message_ids']:
                if store.message(mid)['email'] != value['email']:
                    raise StorageError()

        for index, value in enumerate(data['tickets'], 1):
            ticket(value)
            if value['id'] != f'T-{index}':
                raise StorageError()
            store._tickets[value['id']] = deepcopy(value)
        for index, value in enumerate(data['proposals'], 1):
            if (not isinstance(value, dict) or set(value) != {
                    'id', 'version', 'message_id', 'ticket_id', 'email', 'fields',
                    'action', 'provenance', 'status', 'technical'}
                    or value['id'] != f'P-{index}' or type(value['version']) is not int
                    or value['version'] < 1 or value['status'] not in ('preparee', 'corrigee', 'appliquee')):
                raise StorageError()
            restored = store.propose(value['message_id'], value['fields'], value['action'],
                                     value['ticket_id'], value['provenance'], value['technical'])
            if value['email'] != restored['email']:
                raise StorageError()
            store._proposals[value['id']] = deepcopy(value)
        for index, value in enumerate(data['effects'], 1):
            if (not isinstance(value, dict) or set(value) != {
                    'id', 'action_id', 'attempt_id', 'proposal_id', 'proposal_version',
                    'action', 'ticket_id', 'before', 'after'}
                    or value['id'] != f'E-{index}' or value['attempt_id'] != f'ATT-{index}'
                    or value['action'] not in ACTIONS or type(value['proposal_version']) is not int
                    or value['proposal_version'] < 1):
                raise StorageError()
            bounded_text(value['action_id'], 64)
            store.proposal(value['proposal_id'])
            ticket(value['before'])
            ticket(value['after'])
            if value['ticket_id'] is not None and value['ticket_id'] not in store._tickets:
                raise StorageError()
            store._effects.append(deepcopy(value))
        return store
    except (ValueError, TypeError, KeyError, BoundaryError, RecursionError):
        raise StorageError() from None
