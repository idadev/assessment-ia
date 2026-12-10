"""Contrats de configuration sur fichiers fictifs ; jamais gitlab.toml réel."""

from dataclasses import replace
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from support_e3 import APP
from gitlab_config import AgentIdentity, ConfigError, MAX_CONFIG_BYTES, load_config, parse_config


SAMPLE = b'''[gitlab]
url = "https://gitlab.example"
token = "FAKE_TOKEN_NOT_A_SECRET"
projects = [1, 42]
[agent]
username = "support_bot"
name = "support"
'''


class ConfigTests(unittest.TestCase):
    def test_valid_config(self):
        config = parse_config(SAMPLE)
        self.assertEqual(config.projects, (1, 42))
        self.assertEqual(config.identity.signature, "// Signed-by: @support_bot (agent-support)")
        self.assertNotIn(config.token, repr(config))

    def test_at_least_one_project(self):
        with self.assertRaises(ConfigError):
            parse_config(SAMPLE.replace(b"[1, 42]", b"[]"))

    def test_invalid_project_lists(self):
        for projects in (b"[true]", b"[0]", b"[-1]", b"[1,1]", b'["group/repo"]', b"42"):
            with self.subTest(projects=projects):
                with self.assertRaises(ConfigError):
                    parse_config(SAMPLE.replace(b"[1, 42]", projects))

    def test_url_must_not_transport_credentials(self):
        config = parse_config(SAMPLE)
        for url in ("http://gitlab.example", "https://user:pass@gitlab.example",
                    "https://gitlab.example?token=abc", "https://gitlab.example#fragment",
                    "https://gitlab.example:bad", "https://", "https://gitlab.example\n"):
            with self.subTest(url=url):
                with self.assertRaises(ConfigError):
                    replace(config, url=url)

    def test_gitlab_subpath_and_port_supported(self):
        config = replace(parse_config(SAMPLE), url="https://gitlab.example:8443/gitlab")
        self.assertEqual(config.url, "https://gitlab.example:8443/gitlab")

    def test_identity_cannot_inject_lines(self):
        for username, name in (("@bot", "support"), ("bot\n/merge", "support"),
                               ("bot", "x) injected"), ("", ""), ("bot", "x\n")):
            with self.subTest(username=username, name=name):
                with self.assertRaises(ConfigError):
                    AgentIdentity(username, name)

    def test_token_rejected_without_echo(self):
        for token in ("", "FAKE TOKEN", "FAKE\nTOKEN"):
            with self.assertRaises(ConfigError) as raised:
                replace(parse_config(SAMPLE), token=token)
            if token:
                self.assertNotIn(token, str(raised.exception))

    def test_invalid_toml_never_echoes_source(self):
        for data in (b"FAKE_TOKEN_NOT_A_SECRET !!!", b"\xff", b"x" * (MAX_CONFIG_BYTES + 1)):
            with self.assertRaises(ConfigError) as raised:
                parse_config(data)
            self.assertNotIn("FAKE_TOKEN_NOT_A_SECRET", str(raised.exception))

    def test_missing_or_unknown_fields_refused(self):
        for data in (b"", SAMPLE.replace(b'projects = [1, 42]', b""),
                     SAMPLE + b'\nextra = "value"\n', SAMPLE.replace(b"[agent]", b"[other]")):
            with self.subTest(data=data):
                with self.assertRaises(ConfigError):
                    parse_config(data)

    def test_read_file_private_and_bounded(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "synthetic.toml"
            path.write_bytes(SAMPLE)
            path.chmod(0o600)
            self.assertEqual(load_config(path).projects, (1, 42))
            path.chmod(0o644)
            with self.assertRaises(ConfigError):
                load_config(path)
            path.chmod(0o600)
            path.write_bytes(b"x" * (MAX_CONFIG_BYTES + 1))
            with self.assertRaises(ConfigError):
                load_config(path)

    def test_symlink_directory_fifo_and_missing_refused(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            target = root / "target"
            target.write_bytes(SAMPLE)
            target.chmod(0o600)
            link = root / "link"
            link.symlink_to(target)
            fifo = root / "fifo"
            os.mkfifo(fifo, 0o600)
            for path in (link, root, fifo, root / "missing"):
                with self.subTest(path=path):
                    with self.assertRaises(ConfigError):
                        load_config(path)

    def test_cli_no_longer_exposes_check_only_and_never_echoes_token(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "synthetic.toml"
            path.write_bytes(SAMPLE)
            path.chmod(0o600)
            command = [sys.executable, "-B", str(APP / "gitlab_agent.py"),
                       "--check-config", "--config", str(path)]
            result = subprocess.run(command, capture_output=True, text=True, timeout=5,
                                    cwd=folder, env={"PATH": os.defpath})
            self.assertEqual(result.returncode, 2, result.stderr)
            self.assertIn("unrecognized arguments", result.stderr)
            self.assertNotIn("FAKE_TOKEN", result.stdout + result.stderr)
            self.assertEqual(sorted(p.name for p in Path(folder).iterdir()), ["synthetic.toml"])

    def test_cli_refuses_legacy_configuration_without_starting_network(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "synthetic.toml"
            path.write_bytes(SAMPLE.replace(b"[1, 42]", b"[]"))
            path.chmod(0o600)
            result = subprocess.run(
                [sys.executable, "-B", str(APP / "gitlab_agent.py"),
                 "--config", str(path)],
                cwd=folder, env={"PATH": os.defpath}, capture_output=True, text=True, timeout=5)
            self.assertEqual(result.returncode, 2)
            self.assertNotIn("FAKE_TOKEN", result.stdout + result.stderr)
            self.assertEqual(result.stdout, "")
