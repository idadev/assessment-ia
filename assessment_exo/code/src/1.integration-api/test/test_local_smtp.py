"""Utilitaire local testé uniquement sur double SMTP ; aucun envoi réel."""

from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from support_e2 import ROOT
from send_local_mail import main, send_file


class LocalSMTPTests(unittest.TestCase):
    def test_file_content_and_fixed_local_transport(self):
        with tempfile.TemporaryDirectory(dir='/tmp/opencode') as directory:
            path = Path(directory) / 'mail.txt'
            path.write_text('EXEMPLE FICTIF — accès refusé', encoding='utf-8')
            with patch('send_local_mail.smtplib.SMTP') as smtp:
                smtp.return_value.__enter__.return_value.send_message.return_value = {}
                send_file(path, subject='Accès')
                smtp.assert_called_once_with('127.0.0.1', 2025, timeout=5, local_hostname='localhost')
                connection = smtp.return_value.__enter__.return_value
                connection.login.assert_called_once_with('support', 'local-test')
                message = connection.send_message.call_args.args[0]
                self.assertEqual(message['Subject'], 'Accès')
                self.assertIn('accès refusé', message.get_content())

    def test_invalid_files_addresses_and_remote_target_never_connect(self):
        with tempfile.TemporaryDirectory(dir='/tmp/opencode') as directory:
            path = Path(directory) / 'mail.txt'
            for content in (b'', b'\xff', b'x' * 8193, b'\x00'):
                path.write_bytes(content)
                with patch('send_local_mail.smtplib.SMTP') as smtp:
                    with self.assertRaises((ValueError, UnicodeError)):
                        send_file(path)
                    smtp.assert_not_called()
            path.write_text('EXEMPLE FICTIF')
            for kwargs in ({'host': 'example.com'}, {'host': 'localhost'}, {'port': 25},
                           {'sender': 'real@example.com'}, {'recipient': 'elsewhere@example.com'},
                           {'subject': 'x\nBcc: other'}):
                with patch('send_local_mail.smtplib.SMTP') as smtp:
                    with self.assertRaises(ValueError):
                        send_file(path, **kwargs)
                    smtp.assert_not_called()
            self.assertEqual(main([str(path.parent / 'absent')]), 1)
            with self.assertRaises(ValueError):
                send_file(path.parent)
