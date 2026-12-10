"""Vérifie le setup avec de vrais dépôts Git temporaires, sans écrire sur GitLab."""
import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch
from urllib.parse import urlsplit

from support_e3 import APP
import setup_sandbox as setup
from gitlab_collect import ReadResponse
from gitlab_live import LiveError


class API:
    def __init__(self):
        self.rows, self.calls = {}, []
        self.lose_reply = False

    def request(self, method, url, headers, *, body, timeout, max_bytes):
        path = urlsplit(url).path
        self.calls.append((method, path))
        if path.endswith("agent-ai-sandbox"):
            return ReadResponse(200, json.dumps({
                "id": 12, "path_with_namespace": setup.PROJECT}).encode(), {})
        rows = self.rows.setdefault(path, [])
        if method == "POST":
            data = json.loads(body)
            row = {**data, "id": len(rows) + 100, "iid": len(rows) + 1, "state": "opened"}
            rows.append(row)
            if self.lose_reply:
                self.lose_reply = False
                raise TimeoutError("Lost reply")
            return ReadResponse(201, json.dumps(row).encode(), {})
        return ReadResponse(200, json.dumps(rows).encode(), {"X-Next-Page": ""})


class SetupTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(dir="/tmp/opencode")
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.remote = self.root / "upstream.git"
        subprocess.run(["git", "init", "--bare", "--initial-branch=main", str(self.remote)],
                       check=True, capture_output=True)
        self.api = API()
        self.repo = self.root / "support-desk"
        actual_git = setup.git

        def local_git(repo, *args, token=None):
            # Garde le remote HTTPS dans .git/config, redirige uniquement les I/O du test.
            if args and args[0] == "ls-remote":
                args = tuple(str(self.remote) if a == "https://gitlab.com/" + setup.PROJECT + ".git"
                             else a for a in args)
            if args and args[0] == "push":
                args = tuple(str(self.remote) if a == "upstream" else a for a in args)
            if args[:3] == ("ls-remote", "--heads", "upstream"):
                args = ("ls-remote", "--heads", str(self.remote))
            return actual_git(repo, *args)
        replacement = patch.object(setup, "git", side_effect=local_git)
        replacement.start()
        self.addCleanup(replacement.stop)

    def test_populates_upstream_branches_issue_mr_notes_and_rerun_is_readonly(self):
        result = setup.Setup("FAKE_TOKEN", self.repo, http=self.api).run()
        self.assertEqual(result["openrouter_calls"], 0)
        self.assertNotEqual(result["base_sha"], result["head_sha"])
        config = (self.repo / ".git/config").read_text()
        self.assertIn('[remote "upstream"]', config)
        self.assertNotIn("FAKE_TOKEN", config)
        self.assertNotIn("extraHeader", config)
        self.assertEqual(len([c for c in self.api.calls if c[0] == "POST"]), 4)
        again = setup.Setup("FAKE_TOKEN", self.repo, http=self.api).run()
        self.assertEqual(again, result)
        self.assertEqual(len([c for c in self.api.calls if c[0] == "POST"]), 4)
        # Le projet fictif s'exécute avec sa commande documentée, sans dépendance.
        tests = subprocess.run(["python", "-B", "-m", "unittest", "discover", "-s", "tests"],
                               cwd=self.repo, capture_output=True)
        self.assertEqual(tests.returncode, 0, tests.stderr)
        self.assertIn("Ran 3 tests", tests.stderr.decode())

    def test_lost_post_response_is_reconciled_without_duplicate(self):
        self.api.lose_reply = True
        with self.assertRaises(TimeoutError):
            setup.Setup("FAKE_TOKEN", self.repo, http=self.api).run()
        setup.Setup("FAKE_TOKEN", self.repo, http=self.api).run()
        self.assertEqual(len([c for c in self.api.calls if c[0] == "POST"]), 4)

    def test_unknown_local_directory_is_not_overwritten(self):
        self.repo.mkdir()
        sentinel = self.repo / "work.txt"
        sentinel.write_text("User data")
        with self.assertRaises(LiveError):
            setup.Setup("FAKE_TOKEN", self.repo, http=self.api).run()
        self.assertEqual(sentinel.read_text(), "User data")
        self.assertFalse(any(c[0] == "POST" for c in self.api.calls))

    def test_nonempty_foreign_upstream_is_not_overwritten(self):
        setup.Setup("FAKE_TOKEN", self.repo, http=self.api).run()
        other = self.root / "another-checkout"
        posts = len([c for c in self.api.calls if c[0] == "POST"])
        with self.assertRaises(LiveError):
            setup.Setup("FAKE_TOKEN", other, http=self.api).run()
        self.assertFalse(other.exists())
        self.assertEqual(len([c for c in self.api.calls if c[0] == "POST"]), posts)

    def test_setup_requires_explicit_apply_and_reads_no_openrouter_key(self):
        with self.assertRaises(SystemExit), patch.object(setup, "read_env",
                                                       side_effect=AssertionError("unexpected")):
            setup.main([])
        self.assertNotIn("OPENROUTER", setup.Setup.run.__code__.co_names)
