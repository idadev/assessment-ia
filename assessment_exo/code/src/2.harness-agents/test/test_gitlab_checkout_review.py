"""Git réel temporaire + HTTP/LLM en mémoire, jamais de code de dépôt exécuté."""
import hashlib
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch
from urllib.parse import unquote, urlsplit
from urllib.error import URLError

from support_e3 import APP
from gitlab_checkout import Checkout, CheckoutError, CheckoutLimits, private_directory
from gitlab_collect import CollectionError, ReadResponse, ReadLimits
from gitlab_live import HTTPS, LiveError
from gitlab_runtime import RuntimeErrorClosed
from gitlab_trial import main
from gitlab_review import review_trial
from gitlab_revision import Revision, RevisionReader, Selection
from gitlab_store import Store, JobStatus
from test_gitlab_poll import CONFIG, KEY, OfflineGitLab, discussion, note


CRITERION = "Un impact de 10 doit rester prioritaire."


def git(path, *args):
    env = {"PATH": os.defpath, "HOME": str(path), "LC_ALL": "C",
           "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": os.devnull}
    return subprocess.run(["git", "-c", "core.hooksPath=/dev/null", *args], cwd=path,
                          env=env, check=True, capture_output=True, timeout=10).stdout.decode().strip()


class RepositoryHTTP:
    def __init__(self, base, head):
        self.base, self.head = base, head
        self.calls, self.script = [], []
        self.hook = None
        self.default = "integration"
        self.branches = {"integration": base, "review/change": head}
        self.tags = {"v1": base}
        self.gitlab = OfflineGitLab()
        self.gitlab.add(notes=[discussion(note(1))])
        self.gitlab.resources[1, "merge_requests", 42]["diff_refs"] = {
            "base_sha": base, "start_sha": base, "head_sha": head}

    @property
    def posts(self):
        return [c for c in self.calls if c[0] == "POST"]

    def request(self, method, url, headers, *, timeout, max_bytes, body=None):
        self.calls.append((method, url, body))
        parsed = urlsplit(url)
        path = unquote(parsed.path).removeprefix("/api/v4")
        if parsed.netloc == "openrouter.ai":
            if parsed.path.endswith("/key"):
                data = {"data": {"limit": 1, "limit_remaining": 1, "usage": 0, "limit_reset": None}}
            elif parsed.path.endswith("/models"):
                data = {"data": [{"id": "test/model", "context_length": 200000,
                                  "pricing": {"prompt": "0.0000001", "completion": "0.0000002"}}]}
            else:
                if self.hook:
                    self.hook()
                step = self.script.pop(0)
                if isinstance(step, BaseException):
                    raise step
                data = {"id": "generation-test", "model": "test/model",
                        "usage": {"cost": 0.0001, "prompt_tokens": 20, "completion_tokens": 30},
                        "choices": [{"finish_reason": "stop", "message": {"content": json.dumps(step)}}]}
            return ReadResponse(200, json.dumps(data).encode(), {})
        if method != "GET":
            raise AssertionError("GitLab write")
        if path == "/projects/1":
            return ReadResponse(200, json.dumps({
                "id": 1, "http_url_to_repo": "https://gitlab.example/group/project.git",
                "default_branch": self.default}).encode(), {})
        for endpoint, refs in (("branches", self.branches), ("tags", self.tags)):
            prefix = "/projects/1/repository/" + endpoint + "/"
            if path.startswith(prefix):
                name = path.removeprefix(prefix)
                if name not in refs:
                    return ReadResponse(404, b"", {})
                return ReadResponse(200, json.dumps({"name": name, "commit": {"id": refs[name]}}).encode(), {})
        from urllib.parse import parse_qs
        params = {k: int(v[0]) for k, v in parse_qs(parsed.query).items()}
        return self.gitlab.get(path, params, timeout=timeout, max_bytes=max_bytes)


def tool(name, **arguments):
    return {"type": "tool", "name": name, "arguments": arguments}


def final(findings=(), summary="Analyse statique uniquement.", status="complete"):
    return {"type": "final", "result": {"status": status, "summary": summary,
            "findings": list(findings), "coverage": "Extraits lus, pas une revue exhaustive."}}


class CheckoutReviewTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(dir="/tmp/opencode")
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.repo = self.root / "upstream"
        self.repo.mkdir()
        git(self.repo, "init", "-b", "integration")
        git(self.repo, "config", "user.email", "synthetic@example.invalid")
        git(self.repo, "config", "user.name", "Synthetic fixture")
        (self.repo / "rules.py").write_text("def priority(impact):\n    return 1 if impact >= 10 else 2\n")
        (self.repo / "service.py").write_text("from rules import priority\nresult = priority(10)\n")
        (self.repo / "tests").mkdir()
        (self.repo / "tests/test_rules.py").write_text(
            "raise RuntimeError('DO NOT EXECUTE THIS REPOSITORY')\n"
            "assert priority(10) == 1\n")
        (self.repo / ".env").write_text("FICTITIOUS_SECRET=DO_NOT_SEND_THIS\n")
        git(self.repo, "add", ".")
        git(self.repo, "commit", "-m", "Synthetic baseline")
        self.base = git(self.repo, "rev-parse", "HEAD")
        git(self.repo, "tag", "-a", "v1", "-m", "Synthetic tag")
        git(self.repo, "switch", "-c", "review/change")
        (self.repo / "rules.py").write_text("def priority(impact):\n    return 1 if impact > 10 else 2\n")
        git(self.repo, "commit", "-am", "Synthetic boundary regression")
        self.head = git(self.repo, "rev-parse", "HEAD")
        self.http = RepositoryHTTP(self.base, self.head)
        self.env = self.root / ".env"
        self.env.write_text("GITLAB_URL=https://gitlab.example\nGITLAB_TOKEN=FAKE\n"
                           "GITLAB_PROJECT_ID=1\nGITLAB_MR_IID=42\nGITLAB_USERNAME=support_bot\n"
                           "OPENROUTER_API_KEY=FAKE\nOPENROUTER_MODEL=test/model\n"
                           "OPENROUTER_DEDICATED=1\nGITLAB_SYNTHETIC=1\n")
        self.env.chmod(0o600)

    def fetch(self, checkout, ref, expected):
        # Substitution des I/O distantes seulement, Git/checkout réels.
        checkout.git("-c", "protocol.file.allow=always", "fetch", "--no-tags",
                     "--no-recurse-submodules", "--depth=1", self.repo.as_uri(), expected)
        actual = checkout.git("rev-parse", "FETCH_HEAD^{commit}").decode().strip()
        if actual != expected:
            raise CheckoutError("Synthetic mismatch")

    def run_review(self, **options):
        return review_trial(self.env, self.root / "work", http=self.http,
                            workdir=self.root / "workdir", fetcher=self.fetch,
                            criteria=(CRITERION,), **options)

    def finding(self, **overrides):
        return {"criterion": "C1", "path": "rules.py", "sha": self.head, "start": 2, "end": 2,
                "quote": "    return 1 if impact > 10 else 2", "impact": "Le seuil 10 change de priorité.",
                "check": "Ajouter un cas de frontière, sans prétendre l'avoir exécuté.", **overrides}

    def reader(self, selection):
        limits = ReadLimits(100, 5, 100, 40, 131072, 262144, 10, 40)
        return RevisionReader(CONFIG, selection, self.http, limits)

    def test_resolve_mr_branch_default_and_annotated_tag(self):
        instance = hashlib.sha256(CONFIG.url.encode()).hexdigest()
        for selection, expected, name in (
                (Selection(mr=42), self.head, "42"),
                (Selection(branch="review/change"), self.head, "review/change"),
                (Selection(), self.base, "integration"),
                (Selection(tag="v1"), self.base, "v1")):
            with self.subTest(selection=selection):
                reader = self.reader(selection)
                snapshot = reader.current(instance)
                self.assertEqual(reader.revision.head, expected)
                self.assertEqual(reader.revision.name, name)
                self.assertEqual(snapshot.policy_snapshot.revision, expected)

    def test_missing_refs_and_invalid_or_ambiguous_selectors_never_fallback(self):
        instance = hashlib.sha256(CONFIG.url.encode()).hexdigest()
        for selection in (Selection(branch="absent"), Selection(tag="absent")):
            with self.assertRaises(CollectionError):
                self.reader(selection).current(instance)
        for kwargs in ({"mr": 0}, {"mr": 42, "branch": "x"}, {"branch": "../x"}, {"tag": "--all"}):
            with self.assertRaises(CollectionError):
                Selection(**kwargs)
        self.assertEqual(self.http.posts, [])

    def test_current_mr_refs_must_match_current_head_not_merge_commit(self):
        self.http.gitlab.resources[1, "merge_requests", 42]["sha"] = self.base
        with self.assertRaises(CollectionError):
            self.run_review()
        self.assertEqual(self.http.posts, [])

    def test_checkout_callers_and_tests_support_finding_and_markdown_without_execution(self):
        self.http.script = [
            tool("search", query="priority", prefix="service"),
            tool("read_lines", path="tests/test_rules.py", start=1, end=2),
            tool("read_lines", path="rules.py", start=1, end=2),
            final([self.finding()])]
        result = self.run_review()
        self.assertEqual(result["code"], "result_ready")
        self.assertEqual(result["sha"], self.head)
        self.assertEqual(result["tests"], "not_executed")
        self.assertEqual(result["publication"], "not_published")
        self.assertIn("/-/blob/" + self.head + "/rules.py#L2-2", result["body"])
        self.assertIn(CRITERION, result["body"])
        job_path = self.root / "workdir" / result["job_id"]
        self.assertEqual(git(job_path, "rev-parse", "HEAD"), self.head)
        self.assertEqual((job_path / ".git/HEAD").read_text().strip(), self.head)
        self.assertTrue((self.root / "work/results" / (result["job_id"] + ".md")).is_file())
        self.assertEqual(len(self.http.posts), 4)
        first_context = json.loads(json.loads(self.http.posts[0][2])["messages"][1]["content"])
        self.assertEqual(first_context["changed_files"], ["rules.py"])
        self.assertNotIn("tests/test_rules.py", first_context["changed_files"])
        sent = "\n".join(c[2].decode() for c in self.http.posts)
        self.assertIn("tests/test_rules.py", sent)
        self.assertIn("service.py", sent)
        self.assertNotIn("DO_NOT_SEND_THIS", sent)
        self.assertNotIn("key_sha256", sent)
        with Store(self.root / "work/state") as store:
            record = store.load(KEY)
            self.assertEqual(record.jobs[-1].status, JobStatus.PREPARED)
            self.assertEqual(record.jobs[-1].turns, 4)
            self.assertEqual(record.jobs[-1].commands, 3)
            reservations = [m for m in record.messages if m.source.startswith("live:reservation:")]
            self.assertEqual(len(reservations), 4)
            self.assertIsNone(record.jobs[-1].receipt)
        self.assertEqual(self.run_review()["code"], "no_change")
        self.assertEqual(len(self.http.posts), 4)

    def test_branch_default_and_tag_use_real_detached_checkout(self):
        for name, options, sha in (
                ("explicit", {"branch": "review/change"}, self.head),
                ("default", {"repository": True}, self.base),
                ("tag", {"tag": "v1"}, self.base)):
            with self.subTest(name=name):
                http = RepositoryHTTP(self.base, self.head)
                http.script = [final()]
                result = review_trial(self.env, self.root / name, http=http,
                                      workdir=self.root / (name + "-checkouts"),
                                      fetcher=self.fetch, criteria=(CRITERION,), **options)
                self.assertEqual(result["code"], "result_ready")
                self.assertEqual(result["sha"], sha)
                checkout = self.root / (name + "-checkouts") / result["job_id"]
                self.assertEqual(git(checkout, "rev-parse", "HEAD"), sha)

    def test_source_change_during_inference_invalidates_report(self):
        self.http.script = [final()]
        self.http.hook = lambda: self.http.gitlab.resources[1, "merge_requests", 42]["diff_refs"].update(
            head_sha=self.base)
        result = self.run_review()
        self.assertEqual(result["code"], "obsolete_input")
        self.assertIsNone(result["body"])
        self.assertEqual(len(self.http.posts), 1)

    def test_reference_not_actually_read_is_not_accepted(self):
        self.http.script = [final([self.finding()])]
        result = self.run_review()
        self.assertEqual(result["code"], "invalid_response")
        self.assertIsNone(result["body"])

    def test_wrong_quote_line_sha_or_business_criterion_is_rejected(self):
        for index, changes in enumerate((
                {"quote": "invented"}, {"end": 3}, {"sha": "a" * 40}, {"criterion": "C99"})):
            http = RepositoryHTTP(self.base, self.head)
            http.script = [tool("read_lines", path="rules.py", start=1, end=2),
                           final([self.finding(**changes)])]
            result = review_trial(self.env, self.root / f"invalid-{index}", http=http,
                                  workdir=self.root / f"checkouts-{index}",
                                  fetcher=self.fetch, criteria=(CRITERION,))
            self.assertEqual(result["code"], "invalid_response")
            self.assertIsNone(result["body"])

    def test_forbidden_paths_shell_and_unbounded_reads_have_no_effect(self):
        for index, step in enumerate((
                tool("shell", command="touch /invalid"),
                tool("read_lines", path="../outside", start=1, end=1),
                tool("read_lines", path=".env", start=1, end=1),
                tool("read_lines", path="rules.py", start=1, end=1000))):
            http = RepositoryHTTP(self.base, self.head)
            http.script = [step]
            result = review_trial(self.env, self.root / f"forbidden-{index}", http=http,
                                  workdir=self.root / f"private-{index}",
                                  fetcher=self.fetch, criteria=(CRITERION,))
            self.assertNotEqual(result["code"], "result_ready")
            self.assertEqual(result["sources"], [])
            self.assertEqual(len(http.posts), 1)

    def test_failed_export_can_resume_without_checkout_or_inference_replay(self):
        self.http.script = [final()]
        with patch("gitlab_review._export", side_effect=OSError("synthetic disk failure")):
            with self.assertRaises(OSError):
                self.run_review()
        result = self.run_review()
        self.assertEqual(result["code"], "result_ready")
        self.assertEqual(len(self.http.posts), 1)
        self.assertEqual(len(list((self.root / "workdir").iterdir())), 1)

    def test_cancelled_during_model_call_and_no_implicit_retry(self):
        self.http.script = [KeyboardInterrupt()]
        result = self.run_review()
        self.assertEqual(result["code"], "cancelled")
        self.assertEqual(self.run_review(), result)
        self.assertEqual(len(self.http.posts), 1)

    def test_checkout_wrong_sha_or_incomplete_acquisition_fails_before_llm(self):
        def bad_fetch(checkout, ref, expected):
            self.fetch(checkout, ref, self.base)
        result = review_trial(self.env, self.root / "wrong-sha", http=self.http,
                              workdir=self.root / "wrong-checkouts", fetcher=bad_fetch,
                              criteria=(CRITERION,))
        self.assertNotEqual(result["code"], "result_ready")
        self.assertEqual(self.http.posts, [])

    def acquire(self, *, limits=CheckoutLimits()):
        revision = Revision(1, Selection(mr=42), "42", self.head,
                            (self.base, self.base, self.head),
                            "refs/merge-requests/42/head", "https://gitlab.example/group/project.git")
        return Checkout(self.root / "checkouts", "a" * 64, revision, limits=limits).prepare(
            "FAKE", fetcher=self.fetch)

    def test_tracked_only_reads_and_mutations_or_links_are_refused(self):
        checkout = self.acquire()
        self.assertIn("rules.py", checkout.call("list_files", {})["files"])
        self.assertNotIn(".env", checkout.call("list_files", {})["files"])
        outside = self.root / "outside"
        outside.write_text("do not disclose")
        (checkout.path / "foreign.txt").write_text("untracked")
        with self.assertRaises(CheckoutError):
            checkout.call("read_lines", {"path": "foreign.txt", "start": 1, "end": 1})
        (checkout.path / "rules.py").unlink()
        (checkout.path / "rules.py").symlink_to(outside)
        with self.assertRaises(CheckoutError):
            checkout.call("read_lines", {"path": "rules.py", "start": 1, "end": 1})
        self.assertEqual(outside.read_text(), "do not disclose")

    def test_missing_or_modified_checkout_is_never_a_full_snapshot(self):
        checkout = self.acquire()
        (checkout.path / "service.py").unlink()
        with self.assertRaises(CheckoutError):
            checkout.verify()

    def test_compare_only_approved_shas_and_citations_require_line_reads(self):
        checkout = self.acquire()
        diff = checkout.call("compare", {"path": "rules.py", "before": self.base, "after": self.head})
        self.assertIn("-    return 1 if impact >= 10", diff["patch"])
        self.assertEqual(checkout.sources, [])
        with self.assertRaises(CheckoutError):
            checkout.call("compare", {"path": "rules.py", "before": "f" * 40, "after": self.head})

    def test_low_volume_or_time_limits_refuse_before_model(self):
        result = self.run_review(checkout_limits=CheckoutLimits(file_bytes=8))
        self.assertEqual(result["code"], "tool_error")
        self.assertEqual(self.http.posts, [])
        other = self.root / "other"
        revision = Revision(1, Selection(), "integration", self.base, None, "refs/heads/integration",
                            "https://gitlab.example/group/project.git")
        checkout = Checkout(other, "b" * 64, revision)
        with patch("gitlab_checkout.time.monotonic", return_value=checkout.deadline + 1):
            with self.assertRaises(CheckoutError):
                checkout.prepare("FAKE", fetcher=self.fetch)

    def test_repository_symbolic_link_is_refused_before_materializing_code(self):
        (self.repo / "link.py").symlink_to(self.root / "outside")
        git(self.repo, "add", "link.py")
        git(self.repo, "commit", "-m", "Synthetic link")
        self.http.gitlab.resources[1, "merge_requests", 42]["diff_refs"]["head_sha"] = git(
            self.repo, "rev-parse", "HEAD")
        result = self.run_review()
        self.assertEqual(result["code"], "tool_error")
        self.assertEqual(self.http.posts, [])

    def test_hooks_templates_filters_and_inherited_environment_are_not_used(self):
        sentinel = self.root / "SHOULD_NOT_EXIST"
        config = self.root / "global-config"
        config.write_text('[filter "dangerous"]\n smudge = touch ' + str(sentinel) + '\n')
        (self.repo / ".gitattributes").write_text("rules.py filter=dangerous\n")
        git(self.repo, "add", ".gitattributes")
        git(self.repo, "commit", "-m", "Synthetic filter")
        self.head = git(self.repo, "rev-parse", "HEAD")
        with patch.dict(os.environ, {"GIT_CONFIG_GLOBAL": str(config), "SECRET_MARKER": "NOT_IN_CHILD"}):
            checkout = self.acquire()
        self.assertFalse(sentinel.exists())
        popen = subprocess.Popen
        captured = []

        def capture(args, **kwargs):
            captured.append((args, kwargs["env"]))
            return popen(args, **kwargs)

        with patch("gitlab_checkout.subprocess.Popen", side_effect=capture):
            checkout.git("rev-parse", "HEAD", token="FICTITIOUS_CREDENTIAL")
        argv, env = captured[0]
        self.assertNotIn("FICTITIOUS_CREDENTIAL", " ".join(argv))
        self.assertNotIn("SECRET_MARKER", env)
        self.assertEqual(env["GIT_CONFIG_GLOBAL"], os.devnull)
        self.assertTrue(env["GIT_CONFIG_VALUE_0"].startswith("Authorization: Basic "))
        self.assertNotIn("FICTITIOUS_CREDENTIAL", (checkout.path / ".git/config").read_text())

    def test_follow_up_uses_new_evidence_to_withdraw_finding(self):
        self.http.script = [tool("read_lines", path="rules.py", start=1, end=2),
                            final([self.finding()])]
        first = self.run_review()
        self.http.gitlab.discussions[1, "merge_requests", 42].append(
            discussion(note(2, "Le test couvre-t-il déjà ce cas ?")))
        self.http.script = [tool("read_lines", path="tests/test_rules.py", start=1, end=2),
                            final(summary="Retrait du constat précédent après lecture du test fourni.")]
        second = self.run_review()
        self.assertEqual(second["code"], "result_ready")
        self.assertEqual(second["action"], "reply")
        self.assertEqual(second["report"]["findings"], [])
        self.assertIn("Retrait", second["body"])
        context = json.loads(json.loads(self.http.posts[-2][2])["messages"][1]["content"])
        self.assertEqual(context["history"]["results"][0]["job_id"], first["job_id"])

    def test_used_budget_is_not_reset_on_checkout_followup(self):
        self.http.script = [tool("read_lines", path="rules.py", start=1, end=2),
                            final([self.finding()])]
        first = self.run_review(budget_usd="0.006")
        self.assertEqual(first["code"], "result_ready")
        self.http.gitlab.discussions[1, "merge_requests", 42].append(discussion(note(2)))
        self.http.script = [final()]
        second = self.run_review(budget_usd="0.006")
        self.assertEqual(second["code"], "budget_exhausted")
        self.assertEqual(len(self.http.posts), 2)

    def test_absent_mr_in_config_resolves_gitlab_default_branch(self):
        self.env.write_text(self.env.read_text().replace("GITLAB_MR_IID=42\n", ""))
        self.http.script = [final()]
        result = self.run_review()
        self.assertEqual(result["sha"], self.base)
        self.assertEqual(result["selection"], {"mr": None, "branch": None, "tag": None})

    def test_no_explicit_criteria_cannot_produce_a_complete_business_review(self):
        self.http.script = [final()]
        result = review_trial(self.env, self.root / "work", http=self.http,
                              workdir=self.root / "checkouts", fetcher=self.fetch)
        self.assertEqual(result["code"], "incomplete_review_context")
        self.assertIsNone(result["body"])

    def test_existing_job_or_foreign_checkout_is_preserved(self):
        checkout = self.acquire()
        marker = (checkout.path / "owner.json").read_bytes()
        with self.assertRaises((CheckoutError, FileExistsError)):
            self.acquire()
        self.assertEqual((checkout.path / "owner.json").read_bytes(), marker)

    def test_checkout_symlink_root_and_output_bounds_do_not_leak_content(self):
        checkout = self.acquire()
        with self.assertRaises(CheckoutError):
            checkout.call("read_lines", {"path": "rules.py", "start": 1, "end": 2}, max_bytes=5)
        link = self.root / "linked"
        link.symlink_to(self.root / "checkouts", target_is_directory=True)
        other = Checkout(link, "c" * 64, checkout.revision)
        with self.assertRaises(OSError):
            other.prepare("FAKE", fetcher=self.fetch)

    def test_http_timeouts_keep_their_classification_without_a_real_socket(self):
        for error in (TimeoutError(), URLError(TimeoutError())):
            http = HTTPS()
            with patch.object(http.opener, "open", side_effect=error):
                with self.assertRaises(TimeoutError):
                    http.request("GET", "https://gitlab.example", {}, timeout=1, max_bytes=100)

    def test_credential_markers_in_notes_or_criteria_are_not_sent_to_model(self):
        self.http.gitlab.discussions[1, "merge_requests", 42].append(
            discussion(note(2, "API_KEY='FICTITIOUS_SECRET_DO_NOT_SEND'")))
        result = self.run_review()
        self.assertEqual(result["code"], "invalid_response")
        self.assertEqual(self.http.posts, [])
        with self.assertRaises(RuntimeErrorClosed):
            review_trial(self.env, self.root / "criterion", http=self.http,
                         criteria=("password='FICTITIOUS_SECRET_DO_NOT_SEND'",),
                         workdir=self.root / "unused", fetcher=self.fetch)
        self.assertEqual(self.http.posts, [])

    def test_git_output_cap_stops_the_owned_process(self):
        checkout = self.acquire()
        with self.assertRaises(CheckoutError):
            checkout.git("ls-tree", "-r", "HEAD", output_limit=1)
        self.assertEqual(git(checkout.path, "rev-parse", "HEAD"), self.head)

    def test_cli_selects_checkout_path_without_loading_real_configuration(self):
        with patch("gitlab_review.review_trial",
                   return_value={"code": "no_change", "simulated": False, "gitlab_writes": 0}) as run:
            self.assertEqual(main(["--live-readonly", "--repository", "--criterion", CRITERION]), 0)
        self.assertTrue(run.call_args.kwargs["repository"])
        self.assertEqual(run.call_args.kwargs["criteria"], (CRITERION,))

    def test_new_private_state_parents_can_be_created_without_template_or_symlink(self):
        path = private_directory(self.root / "nested/private/state")
        self.assertEqual(path.stat().st_mode & 0o777, 0o700)
        self.assertEqual(path.parent.stat().st_mode & 0o777, 0o700)
        (self.root / "alias").symlink_to(path.parent)
        with self.assertRaises(OSError):
            private_directory(self.root / "alias/foreign")
        self.assertFalse((path.parent / "foreign").exists())

    def test_gitlink_is_refused_without_recursing_into_submodule(self):
        git(self.repo, "update-index", "--add", "--cacheinfo", "160000", self.base, "vendor/foreign")
        git(self.repo, "commit", "-m", "Synthetic gitlink")
        self.http.gitlab.resources[1, "merge_requests", 42]["diff_refs"]["head_sha"] = git(
            self.repo, "rev-parse", "HEAD")
        result = self.run_review()
        self.assertEqual(result["code"], "tool_error")
        self.assertEqual(self.http.posts, [])

    def test_cli_sigterm_stops_and_reaps_blocked_controller_git_process(self):
        # Programme de contrôle synthétique hors du dépôt audité, pas un script du dépôt.
        pidfile = self.root / "git-child.pid"
        blocker = self.root / "blocked-controller"
        blocker.write_text(f"#!{sys.executable}\nimport os,time\n"
                           f"open({str(pidfile)!r},'w').write(str(os.getpid()))\ntime.sleep(60)\n")
        blocker.chmod(0o700)
        script = """
import sys
from pathlib import Path
sys.path[:0] = sys.argv[1:3]
from test_gitlab_checkout_review import RepositoryHTTP, CRITERION
import gitlab_review
from gitlab_trial import main
root = Path(sys.argv[3])
http = RepositoryHTTP(sys.argv[4], sys.argv[5])
original = gitlab_review.review_trial
def fetch(checkout, ref, expected):
    checkout.git_binary = str(root / "blocked-controller")
    checkout.git("rev-parse", "HEAD")
def run(*args, **kwargs):
    return original(*args, **kwargs, http=http, workdir=root/"signal-workdir", fetcher=fetch)
gitlab_review.review_trial = run
raise SystemExit(main(["--live-readonly","--env",str(root/".env"),
                      "--work",str(root/"signal-work"),"--criterion",CRITERION]))
"""
        controller = subprocess.Popen(
            [sys.executable, "-I", "-B", "-c", script, str(APP), str(APP / "test"),
             str(self.root), self.base, self.head], stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            text=True, start_new_session=True)
        git_pid = None
        try:
            end = time.monotonic() + 10
            while not pidfile.exists() and controller.poll() is None and time.monotonic() < end:
                time.sleep(0.01)
            self.assertTrue(pidfile.exists(), "Le processus Git de contrôle doit avoir démarré.")
            git_pid = int(pidfile.read_text())
            os.kill(controller.pid, signal.SIGTERM)
            out, err = controller.communicate(timeout=5)
            self.assertEqual(controller.returncode, 2, err)
            self.assertIn('"code": "cancelled"', out)
            with self.assertRaises(ProcessLookupError):
                os.kill(git_pid, 0)
        finally:
            for pid in (controller.pid, git_pid):
                if pid is not None:
                    try:
                        os.killpg(pid, signal.SIGKILL)
                    except ProcessLookupError:
                        pass
            controller.wait(timeout=3)
            controller.stdout.close()
            controller.stderr.close()


if __name__ == "__main__":
    unittest.main()
