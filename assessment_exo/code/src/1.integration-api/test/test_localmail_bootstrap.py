"""Installation sur archives synthétiques, sans réseau ni exécution du binaire."""

from contextlib import redirect_stderr, redirect_stdout
import hashlib
import io
import os
from pathlib import Path
import subprocess
import tarfile
import tempfile
import unittest
from unittest.mock import call, patch

from support_e2 import ROOT
import ensure_localmail as installer


BINARY = b'Synthetic executable fixture, never executed.'


def make_archive(*, name=installer.MEMBER, content=BINARY, link=False):
    output = io.BytesIO()
    with tarfile.open(fileobj=output, mode='w:gz') as archive:
        member = tarfile.TarInfo(name)
        if link:
            member.type = tarfile.SYMTYPE
            member.linkname = '/outside'
            archive.addfile(member)
        else:
            member.size = len(content)
            archive.addfile(member, io.BytesIO(content))
    return output.getvalue()


class LocalmailBootstrapTests(unittest.TestCase):
    def setUp(self):
        work = self.enterContext(tempfile.TemporaryDirectory(
            prefix='localmail-test-', dir='/tmp/opencode'
        ))
        self.root = Path(work)
        self.directory = self.root / 'tmp'
        self.target = self.directory / 'go-localmail'
        self.archive = make_archive()
        self.enterContext(patch.multiple(
            installer,
            DIRECTORY=self.directory,
            ARCHIVE_SHA256=hashlib.sha256(self.archive).hexdigest(),
            BINARY_SHA256=hashlib.sha256(BINARY).hexdigest(),
        ))
        self.enterContext(patch.object(installer.platform, 'system', return_value='Linux'))
        self.enterContext(patch.object(installer.platform, 'machine', return_value='x86_64'))
        self.download = self.enterContext(patch.object(
            installer, 'download', side_effect=AssertionError('Réseau inattendu')
        ))
        self.enterContext(redirect_stdout(io.StringIO()))

    def allow_download(self, archive=None):
        archive = self.archive if archive is None else archive
        self.download.side_effect = None
        self.download.return_value = archive
        installer.ARCHIVE_SHA256 = hashlib.sha256(archive).hexdigest()

    def test_install_then_reuse_without_download(self):
        self.allow_download()
        installer.ensure_localmail()
        self.assertEqual(self.target.read_bytes(), BINARY)
        self.assertEqual(self.target.stat().st_mode & 0o777, 0o700)
        self.download.assert_called_once_with()
        self.download.reset_mock()
        self.download.side_effect = AssertionError('Réseau inattendu')
        installer.ensure_localmail()
        self.download.assert_not_called()
        self.assertEqual(list(self.directory.iterdir()), [self.target])

    def test_unsupported_platform_precedes_files_and_network(self):
        for system, machine in (
            ('Darwin', 'x86_64'), ('Linux', 'aarch64'), ('Windows', 'AMD64')
        ):
            with self.subTest(system=system, machine=machine), \
                    patch.object(installer.platform, 'system', return_value=system), \
                    patch.object(installer.platform, 'machine', return_value=machine):
                with self.assertRaises(installer.LocalmailError):
                    installer.ensure_localmail()
                self.download.assert_not_called()
                self.assertFalse(self.directory.exists())

    def test_invalid_existing_binary_is_not_downloaded_or_replaced(self):
        self.directory.mkdir()
        self.target.write_bytes(b'corrupt')
        with self.assertRaises(installer.LocalmailError):
            installer.ensure_localmail()
        self.download.assert_not_called()
        self.assertEqual(self.target.read_bytes(), b'corrupt')

    def test_non_executable_cache_is_not_downloaded(self):
        self.directory.mkdir()
        self.target.write_bytes(BINARY)
        self.target.chmod(0o600)
        with patch.object(installer.os, 'access', return_value=False):
            with self.assertRaises(installer.LocalmailError):
                installer.ensure_localmail()
        self.download.assert_not_called()
        self.assertEqual(self.target.stat().st_mode & 0o777, 0o600)

    def test_symbolic_paths_are_refused(self):
        outside = self.root / 'outside'
        outside.mkdir()
        self.directory.symlink_to(outside, target_is_directory=True)
        with self.assertRaises(installer.LocalmailError):
            installer.ensure_localmail()
        self.directory.unlink()
        self.directory.mkdir()
        self.target.symlink_to(outside / 'missing')
        with self.assertRaises(installer.LocalmailError):
            installer.ensure_localmail()
        self.download.assert_not_called()
        self.assertEqual(list(outside.iterdir()), [])

    def test_download_failure_preserves_sqlite_and_cleans_staging(self):
        self.directory.mkdir()
        state = self.directory / 'state.sqlite3'
        state.write_bytes(b'synthetic state')
        for error in (OSError('offline'), TimeoutError()):
            self.download.side_effect = error
            with self.subTest(error=type(error).__name__):
                with self.assertRaises(OSError):
                    installer.ensure_localmail()
                self.assertEqual(state.read_bytes(), b'synthetic state')
                self.assertEqual(list(self.directory.iterdir()), [state])

    def test_incorrect_archive_digest_does_not_publish(self):
        self.allow_download()
        self.download.return_value = b'truncated archive'
        with self.assertRaises(installer.LocalmailError):
            installer.ensure_localmail()
        self.assertEqual(list(self.directory.iterdir()), [])

    def test_oversized_archive_does_not_publish(self):
        self.allow_download()
        with patch.object(installer, 'MAX_BYTES', len(self.archive) - 1):
            with self.assertRaises(installer.LocalmailError):
                installer.ensure_localmail()
        self.assertEqual(list(self.directory.iterdir()), [])

    def test_invalid_members_or_binary_are_not_published(self):
        for archive in (
            make_archive(name='../outside'),
            make_archive(link=True),
            make_archive(content=b'wrong binary'),
        ):
            with self.subTest(digest=hashlib.sha256(archive).hexdigest()):
                self.allow_download(archive)
                with self.assertRaises(installer.LocalmailError):
                    installer.ensure_localmail()
                self.assertEqual(list(self.directory.iterdir()), [])
                self.assertFalse((self.root / 'outside').exists())

    def test_existing_valid_binary_wins_publication_race(self):
        self.allow_download()

        def concurrent_install(source, target):
            self.target.write_bytes(BINARY)
            self.target.chmod(0o700)
            raise FileExistsError()

        with patch.object(installer.os, 'link', side_effect=concurrent_install):
            installer.ensure_localmail()
        self.assertEqual(self.target.read_bytes(), BINARY)
        self.assertEqual(list(self.directory.iterdir()), [self.target])

    def test_existing_invalid_binary_is_preserved_during_publication_race(self):
        self.allow_download()

        def concurrent_file(source, target):
            self.target.write_bytes(b'other content')
            raise FileExistsError()

        with patch.object(installer.os, 'link', side_effect=concurrent_file):
            with self.assertRaises(installer.LocalmailError):
                installer.ensure_localmail()
        self.assertEqual(self.target.read_bytes(), b'other content')
        self.assertEqual(list(self.directory.iterdir()), [self.target])

    def test_http_redirect_is_refused(self):
        with self.assertRaises(installer.LocalmailError):
            installer.HTTPSOnly().redirect_request(
                None, None, 302, '', {}, 'http://example.invalid/archive'
            )
        self.download.assert_not_called()

    def test_main_hides_raw_transport_error_and_returns_failure(self):
        self.download.side_effect = OSError('sensitive transport detail')
        error = io.StringIO()
        with redirect_stderr(error):
            self.assertEqual(installer.main(), 1)
        self.assertIn('OSError', error.getvalue())
        self.assertNotIn('sensitive transport detail', error.getvalue())
        self.assertFalse(self.target.exists())

    def test_procfile_uses_local_binary_and_preserves_web_command(self):
        lines = (ROOT / '1.integration-api' / 'Procfile').read_text().splitlines()
        self.assertIn(
            'mail: ./tmp/go-localmail -smtp 2025 -imap 2993', lines
        )
        self.assertIn(
            'web: python -B seed_local_mail.py && exec python -B web_app.py', lines
        )

    def test_runner_stops_before_setup_when_installer_fails(self):
        project = self.root / 'project with spaces'
        project.mkdir()
        runner = project / 'run.sh'
        runner.write_text((ROOT / '1.integration-api' / 'run.sh').read_text())
        binaries = self.root / 'bin'
        binaries.mkdir()
        for name in ('python3', 'node', 'npm'):
            command = binaries / name
            command.write_text(
                '#!/bin/sh\nprintf "%s\\n" "$*" >> calls\nexit 17\n'
            )
            command.chmod(0o700)
        result = subprocess.run(
            ['/bin/sh', str(runner)],
            cwd=self.root,
            env={'PATH': str(binaries) + os.pathsep + os.defpath},
            capture_output=True, text=True, timeout=5,
        )
        self.assertEqual(result.returncode, 17, result.stderr)
        self.assertEqual(
            (project / 'calls').read_text().splitlines(),
            ['-B ensure_localmail.py'],
        )
        self.assertFalse((project / '.venv').exists())

    def test_runner_uses_current_interpreter_with_relocated_honcho_script(self):
        project = self.root / '1.integration-api with spaces'
        project.mkdir()
        (project / 'frontend').mkdir()
        (project / 'run.sh').write_text(
            (ROOT / '1.integration-api/run.sh').read_text()
        )
        binaries = project / '.venv/bin'
        binaries.mkdir(parents=True)
        for name in ('python3', 'python', 'node', 'npm'):
            command = binaries / name
            command.write_text(
                '#!/bin/sh\nprintf "%s\\n" "$*" >> "$CALLS"\nexit 0\n'
            )
            command.chmod(0o700)
        # Un script installé conserve son ancien shebang après déplacement.
        honcho = binaries / 'honcho'
        honcho.write_text('#!/nonexistent/old-project/.venv/bin/python\n')
        honcho.chmod(0o700)
        (binaries / 'activate').write_text(
            'PATH="$PWD/.venv/bin:$PATH"\nexport PATH\n'
        )
        calls = self.root / 'runner-calls'
        result = subprocess.run(
            ['/bin/sh', str(project / 'run.sh')],
            cwd=self.root,
            env={'PATH': str(binaries) + os.pathsep + os.defpath,
                 'CALLS': str(calls)},
            capture_output=True, text=True, timeout=5,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(calls.read_text().splitlines(), [
            '-B ensure_localmail.py',
            '-m venv .venv',
            '-m pip install -r requirements.txt',
            'ci --ignore-scripts --no-audit --no-fund',
            'run build',
            '.venv/bin/honcho -e /dev/null start',
        ])


class DownloadTests(unittest.TestCase):
    def test_https_request_has_size_and_time_bounds(self):
        with patch.object(installer, 'build_opener') as opener, \
                patch.object(installer.signal, 'signal') as handler, \
                patch.object(installer.signal, 'alarm') as alarm:
            response = opener.return_value.open.return_value.__enter__.return_value
            response.read.return_value = b'archive'
            self.assertEqual(installer.download(), b'archive')
        opener.return_value.open.assert_called_once_with(installer.URL, timeout=10)
        response.read.assert_called_once_with(installer.MAX_BYTES + 1)
        self.assertEqual(alarm.call_args_list, [call(60), call(0)])
        self.assertEqual(handler.call_args_list[-1], call(
            installer.signal.SIGALRM, handler.return_value
        ))

    def test_download_error_cancels_alarm_and_restores_handler(self):
        with patch.object(installer, 'build_opener') as opener, \
                patch.object(installer.signal, 'signal') as handler, \
                patch.object(installer.signal, 'alarm') as alarm:
            opener.return_value.open.side_effect = TimeoutError()
            with self.assertRaises(TimeoutError):
                installer.download()
        self.assertEqual(alarm.call_args_list, [call(60), call(0)])
        self.assertEqual(handler.call_args_list[-1], call(
            installer.signal.SIGALRM, handler.return_value
        ))


if __name__ == '__main__':
    unittest.main()
