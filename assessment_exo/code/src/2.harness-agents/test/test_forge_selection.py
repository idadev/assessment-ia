"""Entrée historique, deux profils côte à côte, réseau et états synthétiques."""
from contextlib import chdir, redirect_stderr, redirect_stdout
import io
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from urllib.parse import urlsplit

from daemon_fixtures import Clock, DaemonHTTP, scope_registry, write_config
from gitlab_agent import main
from gitlab_collect import ReadResponse
from gitlab_daemon import serve_daemon
from gitlab_daemon_config import load_daemon_config
from gitlab_queue import DB_NAME, SQLiteQueue
from test_github_reader import Fixture


class ForgeSelectionTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(dir="/tmp/opencode")
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.profiles = self.root / "profiles"
        self.profiles.mkdir()
        self.gitlab = write_config(self.profiles / "gitlab.toml", projects=(17,))
        self.gitlab_text = self.gitlab.read_text(encoding="utf-8")
        self.shared_tables = self.gitlab_text[self.gitlab_text.index("[agent]"):]
        self.github_table = (
            '[github]\ntoken = "fake-token"\n'
            'repositories = [{ id = 17, owner = "example", name = "sample" }]\n\n'
        )
        github_shared = (self.shared_tables
                         .replace("FAKE_OPENROUTER_TOKEN", "FAKE_GITHUB_INFERENCE")
                         .replace('"data"', '"github/data"')
                         .replace('"checkouts"', '"github/checkouts"')
                         .replace('"reports"', '"github/reports"'))
        self.github = self.write_profile(
            "agent.toml", self.github_table + github_shared,
        )
        self.gitlab_config = load_daemon_config(self.gitlab)
        self.github_config = load_daemon_config(self.github)
        self.github_config.output_dir.mkdir(mode=0o700, parents=True)
        self.enterContext(scope_registry(self.root))

    def write_profile(self, name, text):
        path = self.profiles / name
        path.write_text(text, encoding="utf-8")
        path.chmod(0o600)
        return path

    def run_cli(self, args):
        output, errors = io.StringIO(), io.StringIO()
        with redirect_stdout(output), redirect_stderr(errors):
            code = main(args)
        diagnostic = output.getvalue() + errors.getvalue()
        for value in ("FAKE_PRIVATE_TOKEN", "fake-token", "FAKE_OPENROUTER_TOKEN",
                      "FAKE_GITHUB_INFERENCE", "https://", "example/sample", str(self.root)):
            self.assertNotIn(value, diagnostic)
        return code, output.getvalue(), errors.getvalue()

    def test_selects_reader_and_token_from_profile_not_filename(self):
        for config in (self.gitlab_config, self.github_config):
            SQLiteQueue.initialize_new_scope(config)
        gitlab, github = DaemonHTTP(), Fixture()
        github.data["/issues"] = []
        github.data["/pulls"] = []
        for args, label, host, path in (
            ([], "GitLab", "gitlab.example", "/api/v4/projects/17/issues"),
            (["--config", str(self.github)], "GitHub.com", "api.github.com", "/repos/example/sample"),
        ):
            with self.subTest(forge=label):
                calls, clock = [], Clock()

                def request(method, url, headers, **options):
                    target = urlsplit(url)
                    self.assertEqual((method, target.netloc), ("GET", host))
                    calls.append(target.path)
                    if label == "GitLab":
                        self.assertEqual(headers, {"PRIVATE-TOKEN": "FAKE_PRIVATE_TOKEN"})
                        return gitlab.request(method, url, headers, **options)
                    self.assertEqual(headers.get("Authorization"), "Bearer fake-token")
                    self.assertNotIn("PRIVATE-TOKEN", headers)
                    return github.request(method, url, headers, **options)

                def run(settings, *, cancelled):
                    return serve_daemon(settings, clock=clock, wait=clock.wait,
                                        cancelled=lambda: cancelled() or clock.stopped,
                                        on_cycle=lambda *_: setattr(clock, "stopped", True), max_cycles=1)

                cwd = self.profiles if not args else self.root
                with chdir(cwd), patch("gitlab_live.HTTPS.request", side_effect=request), \
                        patch("gitlab_daemon.serve_daemon", side_effect=run):
                    code, output, errors = self.run_cli(args)
                self.assertEqual((code, output.splitlines(), errors),
                                 (0, [f"Forge sélectionnée : {label}.", "Agent arrêté : cancelled"], ""))
                self.assertEqual(calls[0], path)
                for config in (self.gitlab_config, self.github_config):
                    with SQLiteQueue(config) as queue:
                        self.assertEqual(queue.reserved(), 0)

    def test_invalid_profiles_refuse_before_selection_http_and_local_state(self):
        for text in (self.shared_tables, self.github_table + self.gitlab_text,
                     self.gitlab_text.replace("projects = [17]", "projects = []"), "[github"):
            profile = self.write_profile("invalid.toml", text)
            for opts in ([], ["--init"]):
                with patch("gitlab_live.HTTPS.request", side_effect=AssertionError) as http, \
                        patch("gitlab_daemon.serve_daemon", side_effect=AssertionError) as run, \
                        patch("gitlab_queue.SQLiteQueue.initialize_new_scope", side_effect=AssertionError) as init:
                    code, output, errors = self.run_cli(["--config", str(profile), *opts])
                self.assertEqual((code, output), (2, ""))
                self.assertIn("configuration, stockage ou budget", errors)
                for effect in (http, run, init):
                    effect.assert_not_called()
        self.assertFalse(self.gitlab_config.data_dir.exists())
        self.assertFalse(self.github_config.data_dir.exists())
        self.assertFalse((self.root / ".scope-registry").exists())

    def test_quota_and_forbidden_never_switch_forge(self):
        SQLiteQueue.initialize_new_scope(self.github_config)
        responses = (
            (ReadResponse(403, b"private diagnostic", {}), "stopped:read:forbidden"),
            (ReadResponse(429, b"", {"Retry-After": "75"}), "cycle_limit"),
        )
        for response, reason in responses:
            with self.subTest(status=response.status):
                clock = Clock()

                def run(settings, *, cancelled):
                    return serve_daemon(settings, clock=clock, wait=clock.wait, max_cycles=1,
                                        cancelled=cancelled)

                with patch("gitlab_live.HTTPS.request", return_value=response) as http, \
                        patch("gitlab_daemon.serve_daemon", side_effect=run):
                    code, output, errors = self.run_cli(["--config", str(self.github)])
                self.assertEqual((code, output.splitlines()), (
                    2, ["Forge sélectionnée : GitHub.com.", f"Agent arrêté : {reason}"],
                ))
                self.assertNotIn("private diagnostic", errors)
                http.assert_called_once()
                method, url, headers = http.call_args.args
                self.assertEqual(method, "GET")
                self.assertEqual(urlsplit(url).netloc, "api.github.com")
                self.assertEqual(headers["Authorization"], "Bearer fake-token")

    def test_each_backend_refuses_the_other_existing_state_before_http(self):
        for config in (self.gitlab_config, self.github_config):
            SQLiteQueue.initialize_new_scope(config)
        registry = self.root / ".scope-registry"

        def snapshot():
            return {path: path.read_bytes() for directory in (
                self.gitlab_config.data_dir, self.github_config.data_dir, registry)
                    for path in directory.rglob("*") if path.is_file()}

        before = snapshot()
        for config in (self.gitlab_config, self.github_config):
            self.assertIn(config.data_dir / DB_NAME, before)
        for normal, label, state in (
            (self.gitlab, "GitLab", self.github_config.data_dir),
            (self.github, "GitHub.com", self.gitlab_config.data_dir),
        ):
            text = normal.read_text(encoding="utf-8")
            config = load_daemon_config(normal)
            previous = config.data_dir.relative_to(self.profiles).as_posix()
            profile = self.write_profile("other-state.toml", text.replace(
                f'data_dir = "{previous}"', f'data_dir = "{state}"'))
            with patch("gitlab_live.HTTPS.request", side_effect=AssertionError) as http:
                code, output, errors = self.run_cli(["--config", str(profile)])
            self.assertEqual((code, output), (2, f"Forge sélectionnée : {label}.\n"))
            self.assertIn("configuration, stockage ou budget", errors)
            http.assert_not_called()
            self.assertEqual(snapshot(), before)
