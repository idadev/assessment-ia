"""Diagnostics fermés et vrai parseur imaplib sur flux synthétique, sans réseau."""

import imaplib
import io
import json
import ssl
import unittest
from unittest.mock import Mock, patch

from support_e2 import ROOT
from support_mail import MailCollector, MailError
from test_mail_runtime import FakeIMAP, settings


class MailDiagnosticTests(unittest.TestCase):
    def diagnostic(self, collector):
        with self.assertRaises(MailError) as caught:
            collector.collect()
        result = caught.exception.diagnostic()
        self.assertNotIn('secret-fixture', json.dumps(result))
        self.assertEqual((collector.cursor, collector.validity), (0, None))
        return result

    def test_connection_tls_and_socket_timeout_are_distinct(self):
        for exception, code in (
            (ConnectionRefusedError('secret-fixture'), 'imap_connection_failed'),
            (ssl.SSLError('secret-fixture'), 'imap_tls_failed'),
            (TimeoutError('secret-fixture'), 'imap_socket_timeout'),
        ):
            with self.subTest(code=code):
                collector = MailCollector(settings(), Mock(side_effect=exception))
                self.assertEqual(self.diagnostic(collector), {'error': code, 'stage': 'connect'})

    def test_auth_mailbox_protocol_and_budgets_survive_collector(self):
        cases = (
            ('login', imaplib.IMAP4.error('secret-fixture'), 'imap_auth_failed', 'login'),
            ('select', imaplib.IMAP4.error('secret-fixture'), 'imap_mailbox_failed', 'select'),
            ('uid', imaplib.IMAP4.abort('secret-fixture'), 'imap_protocol_failed', 'metadata'),
            ('uid', MailError('imap_response_budget'), 'imap_response_budget', 'metadata'),
        )
        for method, exception, code, stage in cases:
            with self.subTest(method=method, code=code):
                fake = FakeIMAP()
                setattr(fake, method, Mock(side_effect=exception))
                collector = MailCollector(settings(), lambda _: fake)
                self.assertEqual(self.diagnostic(collector), {'error': code, 'stage': stage})
                self.assertEqual(fake.commands[-1], ('logout',))

    def test_bad_uid_metadata_is_not_reported_as_connection_failure(self):
        fake = FakeIMAP()
        fake.response = lambda _: ('UID', [None])
        collector = MailCollector(settings(), lambda _: fake)
        self.assertEqual(self.diagnostic(collector),
                         {'error': 'imap_uid_metadata', 'stage': 'metadata'})

    def test_unknown_exception_text_cannot_become_diagnostic(self):
        self.assertEqual(MailError('secret-fixture', stage='secret-fixture').diagnostic(),
                         {'error': 'imap_sync_failed', 'stage': 'unknown'})
        for value in (None, False, 1, [], {}, 'secret-fixture\nLOGIN'):
            with self.subTest(type=type(value).__name__):
                self.assertEqual(MailError(value, stage=value).diagnostic(),
                                 {'error': 'imap_sync_failed', 'stage': 'unknown'})

    def test_metadata_order_variation_and_mismatched_literal_uid(self):
        fake = FakeIMAP()
        original = fake.uid

        def reverse_metadata(command, uid_range, parts):
            if parts == '(UID RFC822.SIZE)':
                return 'OK', [f'1 (RFC822.SIZE {len(fake.messages[1])} UID 1)'.encode()]
            return original(command, uid_range, parts)

        fake.uid = reverse_metadata
        self.assertEqual(len(MailCollector(settings(), lambda _: fake).collect()['messages']), 1)
        for result in ([], [(b'1 (UID 2 BODY[] {1}', b'x'), b')'],
                       [(b'1 (UID 1 BODY[] {1}', 'not-bytes')]):
            with self.subTest(result_type=type(result).__name__), self.assertRaises(MailError):
                MailCollector._literal(result, 1)

    def test_real_imaplib_parses_synthetic_go_imap_style_responses(self):
        # go-imap v1.0.3 préserve l'ordre des champs demandés. Pas de serveur,
        # pas de boîte ni de .env : seule la socket est remplacée par un flux.
        raw = b'From: alice@client.example\r\nSubject: EXEMPLE FICTIF\r\n\r\nTexte fictif'
        head = raw.split(b'\r\n\r\n')[0] + b'\r\n\r\n'
        wire = (
            b'* OK IMAP4rev1 fixture\r\n'
            b'* CAPABILITY IMAP4rev1\r\nTEST0 OK CAPABILITY\r\n'
            b'TEST1 OK LOGIN\r\n'
            b'* FLAGS (\\Seen)\r\n* 1 EXISTS\r\n* 0 RECENT\r\n'
            b'* OK [UIDVALIDITY 1] fixture\r\n* OK [UIDNEXT 2] fixture\r\n'
            b'TEST2 OK [READ-ONLY] EXAMINE\r\n'
            + f'* 1 FETCH (UID 1 RFC822.SIZE {len(raw)})\r\n'.encode()
            + b'TEST3 OK FETCH\r\n'
            + f'* 1 FETCH (UID 1 BODY[HEADER]<0> {{{len(head)}}}\r\n'.encode()
            + head + b')\r\nTEST4 OK FETCH\r\n'
            + f'* 1 FETCH (UID 1 BODY[]<0> {{{len(raw)}}}\r\n'.encode()
            + raw + b')\r\nTEST5 OK FETCH\r\n'
            + b'* BYE fixture\r\nTEST6 OK LOGOUT\r\n'
        )
        sock = Mock()
        sock.makefile.return_value = io.BufferedReader(io.BytesIO(wire))
        with patch('imaplib.Int2AP', return_value=b'TEST'), \
                patch('socket.create_connection', return_value=sock) as connect:
            collector = MailCollector(settings())
            result = collector.collect()
        self.assertEqual(len(result['messages']), 1)
        self.assertEqual((collector.cursor, collector.validity), (1, 1))
        self.assertEqual(connect.call_args.args[0], ('127.0.0.1', 2993))
        commands = b''.join(call.args[0] for call in sock.sendall.call_args_list)
        self.assertIn(b'EXAMINE INBOX', commands)
        self.assertIn(b'BODY.PEEK[]<0.65537>', commands)
        self.assertNotIn(b' STORE ', commands)


if __name__ == '__main__':
    unittest.main()
