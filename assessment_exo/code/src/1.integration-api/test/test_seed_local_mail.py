"""Chargement des EML sur double SMTP, sans boîte réelle ni configuration."""

from contextlib import redirect_stdout
from collections import Counter
from email import policy
from email.parser import BytesParser
import io
from pathlib import Path
import smtplib
import socketserver
import tempfile
import threading
import unittest
from unittest.mock import MagicMock, patch

from support_e2 import ROOT
from seed_local_mail import EXAMPLES, main, seed_examples


class SeedLocalMailTests(unittest.TestCase):
    def connection(self):
        smtp = MagicMock()
        smtp.__enter__.return_value = smtp
        smtp.sendmail.return_value = {}
        return smtp

    def test_all_examples_keep_headers_and_bodies_in_filename_order(self):
        smtp = self.connection()
        with patch('seed_local_mail.smtplib.SMTP', return_value=smtp) as factory:
            self.assertEqual(seed_examples(), 10)
        args, kwargs = factory.call_args
        self.assertEqual(args, ('127.0.0.1', 2025))
        self.assertTrue(0 < kwargs['timeout'] <= 5)
        self.assertEqual(kwargs['local_hostname'], 'localhost')
        smtp.login.assert_called_once_with('support', 'local-test')
        paths = sorted(EXAMPLES.glob('*.eml'))
        self.assertEqual(len(smtp.sendmail.call_args_list), len(paths))
        for path, call in zip(paths, smtp.sendmail.call_args_list):
            source = path.read_bytes().replace(b'\r\n', b'\n').replace(b'\r', b'\n')
            sender, recipients, wire = call.args
            message = BytesParser(policy=policy.default).parsebytes(wire)
            self.assertIn(sender, ('alice@client.example', 'bob@client.example'))
            self.assertEqual(recipients, ['support@service.example'])
            self.assertEqual(wire.replace(b'\r\n', b'\n'), source)
            self.assertNotIn(b'\n', wire.replace(b'\r\n', b''))
            self.assertEqual(str(message['Message-ID']), f'<neutrino-20261117-{path.name[:2]}@client.example>')
        last = BytesParser(policy=policy.default).parsebytes(smtp.sendmail.call_args.args[2])
        self.assertEqual(str(last['In-Reply-To']), '<neutrino-20261117-01@client.example>')
        self.assertEqual(str(last['References']), '<neutrino-20261117-01@client.example>')

    def test_connection_refused_is_retried_before_sending(self):
        smtp = self.connection()
        with patch('seed_local_mail.smtplib.SMTP', side_effect=[
                ConnectionRefusedError(), smtp]) as factory, patch('seed_local_mail.time.sleep'):
            self.assertEqual(seed_examples(), 10)
        self.assertEqual(factory.call_count, 2)
        self.assertEqual(smtp.sendmail.call_count, 10)

    def test_default_loads_only_preload_and_never_new(self):
        self.assertEqual(EXAMPLES, ROOT / '1.integration-api/mail_examples/preload')
        new = EXAMPLES.parent / 'new'
        smtp = self.connection()
        with patch('seed_local_mail.smtplib.SMTP', return_value=smtp):
            self.assertEqual(seed_examples(), 10)
        sent = {
            str(BytesParser(policy=policy.default).parsebytes(call.args[2])['Message-ID'])
            for call in smtp.sendmail.call_args_list
        }
        new_ids = {
            str(BytesParser(policy=policy.default).parsebytes(path.read_bytes())['Message-ID'])
            for path in new.glob('*.eml')
        }
        self.assertEqual(len(new_ids), 10)
        self.assertTrue(sent.isdisjoint(new_ids))

    def test_new_examples_valid_and_identifiers_unique_across_both_batches(self):
        new = EXAMPLES.parent / 'new'
        smtp = self.connection()
        with patch('seed_local_mail.smtplib.SMTP', return_value=smtp):
            self.assertEqual(seed_examples(new), 10)
        messages = {}
        senders = Counter()
        for folder in (EXAMPLES, new):
            paths = sorted(folder.glob('*.eml'))
            self.assertEqual(len(paths), 10)
            for path in paths:
                raw = path.read_bytes()
                self.assertLessEqual(len(raw), 65536)
                message = BytesParser(policy=policy.default).parsebytes(raw)
                self.assertFalse(message.defects)
                self.assertEqual(message.get_content_type(), 'text/plain')
                self.assertEqual(message.get_content_charset(), 'utf-8')
                self.assertFalse(message.is_multipart())
                self.assertIn('Exemple fictif', message.get_content())
                self.assertIsNotNone(message['Date'].datetime)
                message['Subject'].encode('ascii')
                identifier = str(message['Message-ID'])
                self.assertNotIn(identifier, messages)
                messages[identifier] = message
                if folder == new:
                    senders[message['From'].addresses[0].addr_spec] += 1
        self.assertEqual(senders, {'alice@client.example': 5, 'bob@client.example': 5})
        for child, parent in ((10, 1), (13, 5), (18, 6)):
            date = '20261117' if child == 10 else '20261118'
            message = messages[f'<neutrino-{date}-{child:02}@client.example>']
            expected = f'<neutrino-20261117-{parent:02}@client.example>'
            self.assertEqual(str(message['In-Reply-To']), expected)
            self.assertEqual(str(message['References']), expected)
            self.assertIn(expected, messages)

    def test_real_smtp_client_against_loopback_double(self):
        received = []

        class Handler(socketserver.StreamRequestHandler):
            def handle(self):
                self.connection.settimeout(5)
                self.wfile.write(b'220 local synthetic test\r\n')
                while line := self.rfile.readline():
                    command = line.split(b' ', 1)[0].strip().upper()
                    if command == b'EHLO':
                        response = b'250-localhost\r\n250 AUTH PLAIN\r\n'
                    elif command == b'AUTH':
                        response = b'235 accepted\r\n'
                    elif command in (b'MAIL', b'RCPT'):
                        response = b'250 accepted\r\n'
                    elif command == b'DATA':
                        self.wfile.write(b'354 data\r\n')
                        data = []
                        while (chunk := self.rfile.readline()) not in (b'.\r\n', b''):
                            data.append(chunk[1:] if chunk.startswith(b'..') else chunk)
                        received.append(b''.join(data))
                        response = b'250 accepted\r\n'
                    elif command == b'QUIT':
                        self.wfile.write(b'221 goodbye\r\n')
                        return
                    else:
                        response = b'500 unsupported\r\n'
                    self.wfile.write(response)

        with socketserver.TCPServer(('127.0.0.1', 0), Handler) as server:
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                self.assertEqual(seed_examples(port=server.server_address[1]), 10)
            finally:
                server.shutdown()
                thread.join(timeout=5)
        self.assertEqual(len(received), 10)
        for path, wire in zip(sorted(EXAMPLES.glob('*.eml')), received):
            self.assertEqual(wire.replace(b'\r\n', b'\n'), path.read_bytes())

    def test_wait_is_bounded(self):
        with patch('seed_local_mail.time.monotonic', side_effect=[0, 0, 10, 10]), \
                patch('seed_local_mail.time.sleep'), \
                patch('seed_local_mail.smtplib.SMTP', side_effect=ConnectionRefusedError()) as factory:
            with self.assertRaises(TimeoutError):
                seed_examples()
        factory.assert_called_once()

    def test_failure_during_deposit_is_not_retried(self):
        smtp = self.connection()
        smtp.sendmail.side_effect = [{}, smtplib.SMTPServerDisconnected('raw SMTP response')]
        with patch('seed_local_mail.smtplib.SMTP', return_value=smtp) as factory:
            with self.assertRaises(smtplib.SMTPServerDisconnected):
                seed_examples()
        factory.assert_called_once()
        self.assertEqual(smtp.sendmail.call_count, 2)

    def test_authentication_and_recipient_failures_abort(self):
        for stage in ('login', 'sendmail'):
            with self.subTest(stage=stage):
                smtp = self.connection()
                if stage == 'login':
                    smtp.login.side_effect = smtplib.SMTPAuthenticationError(535, b'raw')
                else:
                    smtp.sendmail.return_value = {'support@service.example': (550, b'raw')}
                with patch('seed_local_mail.smtplib.SMTP', return_value=smtp):
                    with self.assertRaises((OSError, ValueError)):
                        seed_examples()
                self.assertEqual(smtp.sendmail.call_count, 0 if stage == 'login' else 1)

    def test_invalid_batch_is_rejected_before_any_connection(self):
        original = next(EXAMPLES.glob('01-*.eml')).read_bytes()
        invalid = [
            b'', b'x' * 65537, b'\xff', original + b'\x00',
            original.replace(b'alice@client.example', b'real@example.org'),
            original.replace(b'support@service.example', b'other@example.org'),
            original.replace(b'From:', b'X-From:'),
            original.replace(b'To:', b'X-To:'),
            original.replace(b'Message-ID:', b'X-Message-ID:'),
            original.replace(b'MIME-Version:', b'Bcc: real@example.org\nMIME-Version:'),
        ]
        with tempfile.TemporaryDirectory(dir='/tmp/opencode') as directory:
            for raw in invalid:
                with self.subTest(raw_length=len(raw)):
                    (Path(directory) / '01.eml').write_bytes(original)
                    (Path(directory) / '02.eml').write_bytes(raw)
                    with patch('seed_local_mail.smtplib.SMTP') as factory:
                        with self.assertRaises((OSError, ValueError)):
                            seed_examples(directory)
                        factory.assert_not_called()

    def test_empty_missing_or_symlinked_sources_never_connect(self):
        with tempfile.TemporaryDirectory(dir='/tmp/opencode') as directory:
            with patch('seed_local_mail.smtplib.SMTP') as factory:
                for source in (directory, Path(directory) / 'absent'):
                    with self.assertRaises(ValueError):
                        seed_examples(source)
                (Path(directory) / '01.eml').symlink_to(next(EXAMPLES.glob('*.eml')))
                with self.assertRaises(ValueError):
                    seed_examples(directory)
                factory.assert_not_called()

    def test_invalid_port_never_connects(self):
        for port in (25, 65536, True):
            with patch('seed_local_mail.smtplib.SMTP') as factory:
                with self.assertRaises(ValueError):
                    seed_examples(port=port)
                factory.assert_not_called()

    def test_main_reports_fixed_error_without_raw_response(self):
        out = io.StringIO()
        with patch('seed_local_mail.seed_examples', side_effect=smtplib.SMTPDataError(550, b'private')), \
                redirect_stdout(out):
            self.assertEqual(main(), 1)
        self.assertNotIn('private', out.getvalue())
        with patch('seed_local_mail.seed_examples', return_value=10), redirect_stdout(out):
            self.assertEqual(main(), 0)
        self.assertIn('10 emails EML', out.getvalue())

    def test_procfile_orders_seed_before_web_in_the_same_process_entry(self):
        lines = (ROOT / '1.integration-api/Procfile').read_text().splitlines()
        self.assertEqual(lines[0], 'web: python -B seed_local_mail.py && exec python -B web_app.py')
        self.assertEqual(lines[1], 'mail: ./tmp/go-localmail -smtp 2025 -imap 2993')
