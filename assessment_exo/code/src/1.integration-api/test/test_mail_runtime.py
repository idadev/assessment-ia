"""Tests de configuration et IMAP sur doubles, aucun serveur de mail."""

from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from unittest.mock import Mock
import io

from support_e2 import ROOT
from support_config import ConfigError, Settings, load_settings
from support_mail import BoundedReads, MailCollector, MailError, SafeIMAP, connect, parse_mail
from fixtures_mail import MESSAGES, email_bytes, mail_variants


def settings(**overrides):
    values = dict(imap_enabled=True, imap_local_test=True, imap_host='127.0.0.1',
                  imap_port=2993, imap_user='support', imap_password='local-test')
    values.update(overrides)
    return Settings(**values)


class FakeIMAP:
    def __init__(self, messages=None, validity=1):
        self.messages = messages if messages is not None else {1: email_bytes(MESSAGES[0])}
        self.validity = validity
        self.commands = []
        self.fail_uid = None

    def login(self, user, password):
        self.commands.append(('login', user))
        return 'OK', []

    def select(self, mailbox, readonly):
        self.commands.append(('select', mailbox, readonly))
        return 'OK', [str(len(self.messages)).encode()]

    def response(self, key):
        value = self.validity if key == 'UIDVALIDITY' else max(self.messages, default=0) + 1
        return key, [str(value).encode()]

    def uid(self, command, uid_range, parts):
        self.commands.append((command, uid_range, parts))
        if parts == '(UID RFC822.SIZE)':
            low, high = map(int, uid_range.split(':'))
            return 'OK', [f'{uid} (UID {uid} RFC822.SIZE {len(raw)})'.encode()
                          for uid, raw in self.messages.items() if low <= uid <= high]
        uid = int(uid_range)
        if self.fail_uid == uid:
            raise OSError('Untrusted server error including password-like material')
        raw = self.messages[uid]
        if 'HEADER' in parts:
            raw = raw.split(b'\r\n\r\n', 1)[0] + b'\r\n\r\n'
            raw = raw[:8193]
        return 'OK', [(f'{uid} (UID {uid} BODY[] {{{len(raw)}}}'.encode(), raw), b')']

    def logout(self):
        self.commands.append(('logout',))


class MailRuntimeTests(unittest.TestCase):
    def test_known_unknown_and_ambiguous_addresses(self):
        variants = mail_variants()
        self.assertEqual(parse_mail(variants['MAIL-CONNU'])['email'], 'alice@client.example')
        self.assertEqual(parse_mail(variants['MAIL-IDENTITE'])['email'], 'alice@client.example')
        for key in ('MAIL-INCONNU', 'MAIL-AMBIGU', 'MAIL-MALFORME', 'MAIL-SANS-FROM'):
            with self.subTest(key=key), self.assertRaises(MailError):
                parse_mail(variants[key])

    def test_mime_selects_body_and_ignores_attachment_and_html_alternative(self):
        result = parse_mail(mail_variants()['MAIL-HTML'])
        self.assertIn('EXEMPLE FICTIF', result['text'])
        self.assertNotIn('<script>', result['text'])
        self.assertNotIn('piece.txt', result['text'])

    def test_size_bounds(self):
        for raw in (b'x' * 65537, b'From: ' + b'x' * 8193 + b'\r\n\r\nbody'):
            with self.assertRaises(MailError):
                parse_mail(raw)
        client = object.__new__(SafeIMAP)
        with self.assertRaises(MailError):
            client.read(65537)

    def test_literal_and_line_reads_enforce_absolute_deadline_and_budget(self):
        client = object.__new__(SafeIMAP)
        client.file = io.BufferedReader(io.BytesIO(b'OK\r\nliteral'))
        client.sock = Mock()
        client.remaining = 32
        client.deadline = 30
        with patch('support_mail.monotonic', return_value=0):
            self.assertEqual(client.readline(), b'OK\r\n')
            self.assertEqual(client.read(7), b'literal')
        self.assertEqual(client.remaining, 21)
        with patch('support_mail.monotonic', return_value=31):
            with self.assertRaisesRegex(MailError, '^imap_deadline$'):
                client.readline()

    def test_collect_readonly_peek_and_resume(self):
        fake = FakeIMAP()
        collector = MailCollector(settings(), lambda _: fake)
        first = collector.collect()
        self.assertEqual(len(first['messages']), 1)
        self.assertEqual(first['messages'][0]['transport'][2:], ('1', '1'))
        self.assertEqual(collector.collect()['messages'], [])
        fake.validity = 2
        self.assertEqual(collector.collect()['messages'][0]['transport'][2], '2')
        self.assertIn(('select', 'INBOX', True), fake.commands)
        self.assertTrue(all('PEEK' in row[2] or row[2] == '(UID RFC822.SIZE)'
                            for row in fake.commands if row[0] == 'FETCH'))
        self.assertEqual(fake.commands[-1], ('logout',))

    def test_logout_already_closed_socket_does_not_mask_success(self):
        class ClosingIMAP(FakeIMAP, BoundedReads):
            closes = 0

            def logout(self):
                super().logout()
                self.shutdown()

            def shutdown(self):
                self.closes += 1
                if self.closes > 1:
                    raise OSError(9, 'Bad file descriptor')

        fake = ClosingIMAP()
        result = MailCollector(settings(), lambda _: fake).collect()
        self.assertEqual(len(result['messages']), 1)
        self.assertEqual(fake.closes, 2)
        self.assertEqual(fake.commands[-1], ('logout',))

    def test_bounded_uid_ranges_and_rejected_mail(self):
        fake = FakeIMAP({uid: email_bytes(MESSAGES[0]) for uid in range(1, 12)})
        collector = MailCollector(settings(), lambda _: fake)
        self.assertEqual(collector.collect(limit=2)['scanned'], 2)
        self.assertEqual(collector.cursor, 2)
        fake.messages[3] = mail_variants()['MAIL-INCONNU']
        result = collector.collect()
        self.assertEqual(result['rejected'], 1)
        self.assertEqual(result['scanned'], 8)
        self.assertEqual(len(result['messages']), 7)

    def test_partial_error_rolls_back_cursor_and_closes(self):
        fake = FakeIMAP({1: email_bytes(MESSAGES[0]), 2: email_bytes(MESSAGES[1])})
        collector = MailCollector(settings(), lambda _: fake)
        fake.fail_uid = 2
        with self.assertRaisesRegex(MailError, '^imap_connection_failed$'):
            collector.collect()
        self.assertEqual(collector.cursor, 0)
        self.assertIsNone(collector.validity)
        self.assertEqual(fake.commands[-1], ('logout',))
        fake.fail_uid = None
        self.assertEqual(len(collector.collect()['messages']), 2)

    def test_disabled_mail_does_not_connect(self):
        collector = MailCollector(Settings(), lambda _: self.fail('network not permitted'))
        with self.assertRaises(MailError):
            collector.collect()

    def test_deadline_and_invalid_uid_metadata_close_connection(self):
        fake = FakeIMAP()
        collector = MailCollector(settings(), lambda _: fake)
        with patch('support_mail.monotonic', side_effect=[0, 31]):
            with self.assertRaises(MailError):
                collector.collect()
        self.assertEqual(fake.commands[-1], ('logout',))
        fake.response = lambda key: (key, [b'0'])
        with self.assertRaises(MailError):
            collector.collect()
        self.assertEqual(collector.cursor, 0)

    def test_local_cleartext_is_explicit_and_remote_uses_tls(self):
        with self.assertRaises(ConfigError):
            settings(imap_host='remote.example')
        with patch('support_mail.SafeIMAP') as local, patch('support_mail.SafeIMAPSSL') as tls:
            connect(settings())
            local.assert_called_once_with('127.0.0.1', 2993, timeout=5)
            tls.assert_not_called()
            connect(settings(imap_local_test=False, imap_host='mail.example', imap_port=993))
            self.assertTrue(tls.call_args.kwargs['ssl_context'].check_hostname)

    def test_config_explicit_loading_and_secret_repr(self):
        with tempfile.TemporaryDirectory(dir='/tmp/opencode') as temp:
            path = Path(temp) / '.env'
            self.assertFalse(load_settings(path).imap_enabled)
            path.write_text('IMAP_ENABLED=1\nIMAP_LOCAL_TEST=1\nIMAP_HOST=127.0.0.1\n'
                            'IMAP_USER=support\nIMAP_PASSWORD=secret-fixture\n'
                            'OPENROUTER_API_KEY=fixture-key\n')
            loaded = load_settings(path)
            self.assertEqual(loaded.imap_port, 2993)
            self.assertFalse(loaded.openrouter_enabled)
            self.assertNotIn('secret-fixture', repr(loaded))
            self.assertNotIn('fixture-key', repr(loaded))
            for content in ('IMAP_ENABLED=yes', 'UNKNOWN=secret-fixture', 'WEB_PORT=8080\nWEB_PORT=8081',
                            'IMAP_PASSWORD="secret-fixture', 'x' * 16385):
                path.write_text(content)
                with self.assertRaises(ConfigError) as error:
                    load_settings(path)
                self.assertNotIn('secret-fixture', str(error.exception))


if __name__ == '__main__':
    unittest.main()
