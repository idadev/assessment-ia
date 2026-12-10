"""Adaptateurs HTTP testés sans socket, clé ou dépôt réels."""
import base64
from copy import deepcopy
import json
from pathlib import Path
import tempfile
import unittest
from urllib.parse import parse_qs, urlsplit
from unittest.mock import patch

from support_e3 import APP
from gitlab_collect import ReadResponse, CollectionError
from gitlab_live import GitLabGET, LiveError, OpenRouter, load_env, HTTPS
from gitlab_runtime import GenerationRequest, RunCode, RuntimeErrorClosed
from gitlab_policy import Action
from gitlab_prompts import load_prompt
from gitlab_trial import trial, main
from test_gitlab_poll import CONFIG, OfflineGitLab, discussion, note


MODEL = "test/model"


class HTTP:
    def __init__(self):
        self.calls = []
        self.gitlab = OfflineGitLab()
        self.gitlab.add(notes=[discussion(note(1))])
        self.version = {
            "id": 2, "base_commit_sha": "b" * 40, "start_commit_sha": "c" * 40,
            "head_commit_sha": "a" * 40, "state": "collected", "real_size": "1",
            "diffs": [{"old_path": "calc.py", "new_path": "calc.py",
                       "new_file": False, "deleted_file": False, "renamed_file": False,
                       "a_mode": "100644", "b_mode": "100644"}],
        }
        self.info = {"limit": 1, "limit_remaining": 1, "usage": 0, "limit_reset": None}
        self.pricing = {"prompt": "0.0000001", "completion": "0.0000002"}
        self.completion = {
            "id": "generation-test", "model": MODEL,
            "usage": {"cost": 0.0003, "prompt_tokens": 30, "completion_tokens": 20},
            "choices": [{"finish_reason": "stop", "message": {"content": json.dumps({
                "status": "complete", "sections": {s: "Static analysis, no test executed."
                for s in load_prompt(Action.AUDIT).sections}})}}],
        }
        self.failure = None

    def request(self, method, url, headers, *, timeout, max_bytes, body=None):
        self.calls.append((method, url, body))
        parsed = urlsplit(url)
        path = parsed.path
        if parsed.netloc == "openrouter.ai":
            if path.endswith("/key"):
                data = {"data": self.info}
            elif path.endswith("/models"):
                data = {"data": [{"id": MODEL, "pricing": self.pricing, "context_length": 200000}]}
            elif path.endswith("/chat/completions"):
                if self.failure:
                    raise self.failure
                data = deepcopy(self.completion)
            else:
                raise AssertionError(path)
            return ReadResponse(200, json.dumps(data).encode(), {})
        self.assert_get(method)
        path = path.removeprefix("/api/v4")
        params = {k: (int(v[0]) if k in ("page", "per_page") else v[0])
                  for k, v in parse_qs(parsed.query).items()}
        if path.endswith("/versions"):
            return ReadResponse(200, json.dumps([self.version]).encode(),
                {"X-Page": "1", "X-Per-Page": str(params["per_page"]), "X-Next-Page": ""})
        if path.endswith("/versions/2"):
            return ReadResponse(200, json.dumps(self.version).encode(), {})
        if "/repository/files/" in path:
            raw = b"return 1\n" if params["ref"] == "b" * 40 else b"return 0\n"
            return ReadResponse(200, json.dumps({"encoding": "base64", "file_path": "calc.py",
                                                "content": base64.b64encode(raw).decode()}).encode(), {})
        return self.gitlab.get(path, params, timeout=timeout, max_bytes=max_bytes)

    def assert_get(self, method):
        if method != "GET":
            raise AssertionError("Écriture GitLab interdite.")

    @property
    def posts(self):
        return [c for c in self.calls if c[0] == "POST"]


class LiveTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(dir="/tmp/opencode")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.env = self.root / ".env"
        self.env.write_text("GITLAB_URL=https://gitlab.example\nGITLAB_TOKEN=FAKE\n"
            "GITLAB_PROJECT_ID=1\nGITLAB_MR_IID=42\nGITLAB_USERNAME=support_bot\n"
            "OPENROUTER_API_KEY=FAKE\nOPENROUTER_MODEL=test/model\n"
            "OPENROUTER_DEDICATED=1\nGITLAB_SYNTHETIC=1\n")
        self.env.chmod(0o600)
        self.http = HTTP()

    def provider(self):
        return OpenRouter("FAKE", MODEL, self.http, self.root / "reservation.json")

    def generate(self, provider=None):
        request = GenerationRequest(load_prompt(Action.AUDIT), "fr", MODEL, "Synthetic diff", (), ())
        return (provider or self.provider()).generate(request, timeout=5, max_bytes=24000,
                                                      cancelled=lambda: False)

    def test_complete_real_branch_uses_existing_stack_once_and_no_gitlab_write(self):
        result = trial(self.env, self.root / "work", http=self.http)
        self.assertEqual(result["code"], "result_ready")
        self.assertFalse(result["simulated"])
        self.assertEqual(result["gitlab_writes"], 0)
        self.assertEqual(result["inference"]["cost"], "0.0003")
        self.assertEqual(len(self.http.posts), 1)
        body = json.loads(self.http.posts[0][2])
        self.assertEqual(body["model"], MODEL)
        self.assertFalse(body["provider"]["allow_fallbacks"])
        self.assertNotIn("tools", body)
        self.assertNotIn("FAKE", json.dumps(body))
        self.assertIn("-return 1", body["messages"][1]["content"])
        state = next((self.root / "work/state").rglob("state.toml")).read_text()
        self.assertIn('"simulated\\":false', state)
        self.assertEqual(trial(self.env, self.root / "work", http=self.http)["code"], "no_change")
        self.assertEqual(len(self.http.posts), 1)

    def test_missing_config_and_nonprivate_or_symlink_files_fail_before_http(self):
        self.env.write_text("OPENROUTER_API_KEY=FAKE\n")
        with self.assertRaisesRegex(LiveError, "GITLAB_URL"):
            trial(self.env, self.root / "work", http=self.http)
        self.assertEqual(self.http.calls, [])
        self.env.chmod(0o644)
        with self.assertRaises(LiveError):
            load_env(self.env)
        link = self.root / "linked"
        link.symlink_to(self.env)
        with self.assertRaises(LiveError):
            load_env(link)

    def test_configuration_is_not_executed_or_expanded(self):
        self.env.write_text(self.env.read_text().replace("FAKE", "$(touch /invalid)"))
        with self.assertRaises(LiveError):
            load_env(self.env)

    def test_wrong_target_and_incomplete_diff_block_before_openrouter(self):
        for mode in ("closed", "truncated", "refs", "unsafe"):
            with self.subTest(mode=mode):
                http = HTTP()
                if mode == "closed":
                    http.gitlab.resources[1, "merge_requests", 42]["state"] = "closed"
                elif mode == "truncated":
                    http.version["diffs"][0]["too_large"] = True
                elif mode == "refs":
                    http.version["head_commit_sha"] = "d" * 40
                else:
                    http.version["diffs"][0]["old_path"] = ".env"
                with self.assertRaises((LiveError, ValueError)):
                    trial(self.env, self.root / mode, http=http)
                self.assertFalse(any("openrouter.ai" in c[1] for c in http.calls))

    def test_get_adapter_rejects_foreign_paths_before_network(self):
        transport = GitLabGET(CONFIG, 42, self.http)
        for path in ("/projects/2/merge_requests/42", "//evil", "/projects/1/merge_requests/43",
                     "/projects/1/merge_requests/42/notes", "/projects/1/repository/files/x/../y"):
            with self.subTest(path=path), self.assertRaises(CollectionError):
                transport.get(path, {}, timeout=1, max_bytes=100)
        self.assertEqual(self.http.calls, [])

    def test_unlimited_used_reset_or_expensive_key_never_calls_model(self):
        cases = [{"limit": None}, {"usage": 0.01}, {"limit_reset": "daily"},
                 {"limit_remaining": 0.5}, {"limit": 2, "limit_remaining": 2}]
        for changes in cases:
            with self.subTest(changes=changes):
                self.http.info = {**HTTP().info, **changes}
                with self.assertRaises(LiveError):
                    self.generate()
        self.http.info = HTTP().info
        self.http.pricing["prompt"] = "2"
        with self.assertRaises(LiveError):
            self.generate()
        self.assertEqual(self.http.posts, [])

    def test_reservation_precedes_post_and_timeout_never_refunds_or_retries(self):
        self.http.failure = TimeoutError()
        with self.assertRaises(TimeoutError):
            self.generate()
        reserved = json.loads((self.root / "reservation.json").read_text())
        self.assertEqual(reserved["status"], "reserved")
        self.assertIsNone(reserved["cost"])
        self.http.failure = None
        with self.assertRaises(LiveError):
            self.generate()
        self.assertEqual(len(self.http.posts), 1)

    def test_refusal_truncation_invalid_json_and_missing_cost_are_distinct(self):
        for reason, message, expected in (
            ("length", {"content": "{}"}, RunCode.OUTPUT),
            ("stop", {"refusal": "no"}, None),
            ("stop", {"content": "not JSON"}, RunCode.INVALID),
        ):
            with self.subTest(reason=reason, message=message):
                provider = OpenRouter("FAKE", MODEL, self.http,
                                      self.root / ("r" + str(len(self.http.posts))))
                self.http.completion["choices"][0] = {"finish_reason": reason, "message": message}
                if expected:
                    with self.assertRaises(RuntimeErrorClosed) as error:
                        self.generate(provider)
                    self.assertEqual(error.exception.code, expected)
                else:
                    self.assertEqual(json.loads(self.generate(provider).payload)["type"], "refusal")
        self.http.completion = HTTP().completion
        del self.http.completion["usage"]["cost"]
        with self.assertRaises(RuntimeErrorClosed) as error:
            self.generate()
        self.assertEqual(error.exception.code, RunCode.PROVIDER)
        report = json.loads((self.root / "reservation.json").read_text())
        self.assertIsNone(report["cost"])
        self.assertEqual(report["finish_reason"], "stop")

    def test_import_and_cli_without_live_flag_cannot_open_network(self):
        with patch("gitlab_live.HTTPS.request", side_effect=AssertionError("network")):
            with self.assertRaises(SystemExit):
                main([])

    def test_http_disables_proxies_redirects_and_rejects_cleartext(self):
        http = HTTPS()
        with self.assertRaises(LiveError):
            http.request("GET", "http://invalid", {}, timeout=1, max_bytes=1)
        self.assertTrue(any(type(h).__name__ == "NoRedirect" for h in http.opener.handlers))
