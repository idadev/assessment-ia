"""Requêtes REST et résultats GitHub synthétiques : aucune connexion réelle."""
import json
import os
from pathlib import Path
import socket
import tempfile
import unittest
from urllib.parse import parse_qs, urlsplit
from unittest.mock import patch

from support_e3 import APP  # Active la résolution des modules applicatifs.
from daemon_fixtures import Clock, DaemonHTTP, SyntheticRepository, reservations, scope_registry, settings
from forge_quota import retry_delay
from github_reader import GitHubConfig, GitHubGET, GitHubReader, GitHubSource, Repository
from gitlab_collect import CollectionError, ReadCode, ReadLimits, ReadResponse
from gitlab_daemon import serve_daemon
from gitlab_daemon_config import JobsAPIConfig, parse_daemon_config
from gitlab_jobs_api import SOCKET_NAME, serve_jobs_api
from gitlab_policy import Action, History, Kind, decide
from gitlab_config import AgentIdentity, ConfigError
from gitlab_queue import SQLiteQueue
from gitlab_store import ConversationKey, JobStatus, StoreError
from test_gitlab_jobs_api import UnixConnection


ROOT = "https://api.github.com/repos/example/sample"
DATE = "2026-01-02T03:04:05Z"
BASE, TARGET, HEAD = ("a" * 40, "b" * 40, "c" * 40)
LIMITS = ReadLimits(1, 25, 50, 100, 16384, 32768, 5, 15)


class Fixture:
    def __init__(self):
        self.calls = []
        self.link_origin = "https://api.github.com"
        issue = dict(id=102, number=2, title="Support", body=None, state="open", updated_at=DATE)
        pr = dict(id=901, number=3, title="Revue", body="", state="open", updated_at=DATE,
                  merged_at=None, base={"repo": {"id": 17}, "sha": TARGET}, head={"sha": HEAD})
        note = dict(id=39, body="@agent Un point à préciser", user={"id": 6, "login": "tester"},
                    created_at=DATE, updated_at=DATE)
        self.data = {
            "": {"id": 17, "full_name": "example/sample"},
            "/issues": [{"id": 102, "number": 2}, {"id": 103, "number": 3, "pull_request": {}}],
            "/pulls": [{"id": 901, "number": 3}],
            "/issues/2": dict(issue, url=f"{ROOT}/issues/2"),
            "/pulls/3": dict(pr, url=f"{ROOT}/pulls/3"),
            "/issues/2/comments": [dict(note, issue_url=f"{ROOT}/issues/2")],
            "/issues/3/comments": [dict(note, body="Audit souhaité", issue_url=f"{ROOT}/issues/3")],
            "/pulls/3/comments": [dict(note, pull_request_url=f"{ROOT}/pulls/3")],
            "/pulls/3/reviews": [dict(note, pull_request_url=f"{ROOT}/pulls/3", submitted_at=DATE,
                                      state="COMMENTED")],
            f"/compare/{TARGET}...{HEAD}": {
                "base_commit": {"sha": TARGET}, "merge_base_commit": {"sha": BASE},
            },
        }

    def request(self, method, url, headers, **bounds):
        assert method == "GET" and url.startswith(ROOT)
        assert headers["Authorization"] == "Bearer fake-token"
        self.calls.append(url)
        parsed = urlsplit(url)
        relative = parsed.path.removeprefix("/repos/example/sample")
        query = parse_qs(parsed.query)
        data, response_headers = self.data[relative], {}
        if isinstance(data, list):
            page = int(query["page"][0])
            if len(data) > page:
                # GitHub peut employer la forme numérique du dépôt dans Link.
                other = parsed.query.replace(f"page={page}&", f"page={page + 1}&", 1)
                response_headers["Link"] = (
                    f'<{self.link_origin}/repositories/17{relative}?{other}>; rel="next"'
                )
            data = data[page - 1:page]
        return ReadResponse(200, json.dumps(data).encode(), response_headers)


class GitHubReaderTests(unittest.TestCase):
    def setUp(self):
        self.http = Fixture()
        self.repo = Repository(17, "example", "sample")
        self.transport = GitHubGET(self.repo, self.http, "fake-token")
        self.reader = GitHubReader(self.repo, self.transport, LIMITS)
        self.identity = AgentIdentity("agent", "Test")

    def collect(self):
        return self.reader.collect_project(self.reader.instance, self.repo.id)

    def test_issue_mention_and_pr_audit_share_policy_without_duplicate_pr(self):
        issue, pr = self.collect()
        self.assertEqual(self.reader.calls, 22)  # Deux inventaires complets sur ce corpus.
        self.assertEqual((issue.key.kind, pr.key.kind), (Kind.ISSUE, Kind.MR_MAIN))
        self.assertEqual(decide(issue.policy_snapshot, self.identity, History()).action, Action.REPLY)
        self.assertEqual(decide(pr.policy_snapshot, self.identity, History()).action, Action.AUDIT)
        self.assertEqual(len(pr.main_notes), 1)
        self.assertEqual(len(pr.discussions), 3)
        self.assertEqual(pr.refs, (BASE, TARGET, HEAD))
        revision = self.reader.revision_for(pr)
        self.assertEqual(revision.head, HEAD)
        self.assertEqual(revision.fetch_ref, "refs/pull/3/head")
        self.assertEqual(revision.clone_url, "https://github.com/example/sample.git")

    def test_targeted_source_confirms_exact_snapshot_and_ref(self):
        _, pr = self.collect()
        source = GitHubSource(self.repo, self.transport, LIMITS)
        bounds = dict(timeout=10, max_bytes=64000, cancelled=lambda: False)
        self.http.calls.clear()
        self.assertEqual(source.current(pr.key, **bounds), pr)
        self.assertEqual(source.revision(pr.key, pr.refs, **bounds), self.reader.revision_for(pr))
        self.assertFalse(any("/issues?" in url or "/pulls?" in url for url in self.http.calls))
        self.http.data[f"/compare/{TARGET}...{HEAD}"]["merge_base_commit"]["sha"] = "d" * 40
        with self.assertRaises(CollectionError) as failure:
            source.revision(pr.key, pr.refs, **bounds)
        self.assertIs(failure.exception.code, ReadCode.CHANGED)
        key = ConversationKey(pr.key.instance, 99, pr.key.kind, pr.key.iid)
        seen = len(self.http.calls)
        with self.assertRaises(CollectionError):
            source.current(key, **bounds)
        self.assertEqual(len(self.http.calls), seen)

    def test_pagination_refuses_other_origins_without_following_them(self):
        self.http.link_origin = "https://not-github.example"
        with self.assertRaises(CollectionError) as failure:
            self.collect()
        self.assertIs(failure.exception.code, ReadCode.INCOMPLETE)
        self.assertEqual(len(self.http.calls), 2)

    def test_wrong_repository_is_rejected_before_objects(self):
        self.http.data[""]["id"] = 18
        with self.assertRaises(CollectionError) as failure:
            self.collect()
        self.assertIs(failure.exception.code, ReadCode.CHANGED)
        self.assertEqual(len(self.http.calls), 1)

    def test_quota_classification_does_not_promote_generic_403(self):
        self.assertIsNone(retry_delay(ReadResponse(403, b"Access denied", {}), 100, github=True))
        self.assertEqual(retry_delay(ReadResponse(403, b"", {
            "X-RateLimit-Remaining": "0", "X-RateLimit-Reset": "300",
        }), 100, github=True), 200)
        self.assertEqual(retry_delay(ReadResponse(403, b"secondary rate limit", {}), 100, github=True), 0)

    def test_explicit_config_disallows_dual_forge(self):
        source = (APP / "github.example.toml").read_bytes().replace(b"dedicated = false", b"dedicated = true")
        config = parse_daemon_config(source, base=Path("/fixture"))
        self.assertIsNone(config.gitlab)
        self.assertEqual(config.github.projects, (123,))
        self.assertNotIn("TOKEN_FICTIF", repr(config))
        with self.assertRaises(ConfigError):
            parse_daemon_config(source + b"\n[gitlab]\n", base=Path("/fixture"))

    def test_daemon_exports_issue_and_pr_then_resumes_without_replay(self):
        with tempfile.TemporaryDirectory(dir="/tmp/opencode") as tmp:
            root = Path(tmp)
            config, repo, llm, _, options = self._daemon_fixture(root)
            with scope_registry(root), patch("gitlab_live.HTTPS.request", side_effect=AssertionError):
                with self.assertRaises(StoreError):
                    serve_daemon(config, **options)
                self.assertEqual(self.http.calls, [])
                SQLiteQueue.initialize_new_scope(config)  # Périmètre fictif attesté par le double.
                self.assertEqual(serve_daemon(config, **options), "cycle_limit")
                with SQLiteQueue(config) as queue:
                    issue = ConversationKey(queue.instance, 17, Kind.ISSUE, 2)
                    pr = ConversationKey(queue.instance, 17, Kind.MR_MAIN, 3)
                    self.assertEqual(queue.load(issue).jobs[0].status, JobStatus.PREPARED)
                    self.assertEqual(queue.load(pr).jobs[0].status, JobStatus.PREPARED)
                    self.assertGreater(queue.reserved(), 0)
                    reserved = queue.reserved()
                self.assertIn(("refs/pull/3/head", repo.head), [(ref, sha) for _, ref, sha in repo.fetches])
                self.assertEqual(len(llm.posts), 2)
                self.assertEqual(serve_daemon(config, **options), "cycle_limit")
                with SQLiteQueue(config) as queue:
                    self.assertEqual(queue.reserved(), reserved)
                self.assertEqual(len(llm.posts), 2)
                self.assertEqual(len(list(config.output_dir.rglob("*.json"))), 2)
                self.assertEqual(len(list(config.output_dir.rglob("*.md"))), 2)
                self._verify_socket_reads(config)

    def test_pr_reply_at_same_sha_is_not_acknowledged_or_replayed_after_recheck_quota(self):
        # Isoler la PR ; l'autre issue et les fils natifs ne sont pas des déclencheurs ici.
        self.http.data["/issues"] = [row for row in self.http.data["/issues"] if "pull_request" in row]
        with tempfile.TemporaryDirectory(dir="/tmp/opencode") as tmp:
            root = Path(tmp)
            config, repo, llm, clock, options = self._daemon_fixture(root)
            pr = ConversationKey(config.instance, self.repo.id, Kind.MR_MAIN, 3)
            folder = config.output_dir.joinpath(config.instance, str(self.repo.id), pr.kind.value, "3")
            with (scope_registry(root),
                  patch("gitlab_live.HTTPS.request", side_effect=AssertionError("Real HTTP forbidden")),
                  patch("forge_quota.time.time", side_effect=lambda: 1_800_000_000 + clock.value)):
                SQLiteQueue.initialize_new_scope(config)
                self.assertEqual(serve_daemon(config, **options), "cycle_limit")
                with SQLiteQueue(config) as queue:
                    prior = queue.load(pr)
                audit, = prior.jobs
                self.assertEqual((audit.action, audit.status, prior.history.last_audit_revision),
                                 (Action.AUDIT, JobStatus.PREPARED, repo.head))
                self.assertEqual(len(llm.posts), 1)
                audit_exports = {p: p.read_bytes() for p in folder.glob(f"{audit.id}.*")}
                self.assertEqual({p.suffix for p in audit_exports}, {".json", ".md"})
                audit_ledger = reservations(config.data_dir)

                notes = self.http.data["/issues/3/comments"]
                notes.append(dict(notes[0], id=40, body="Pourquoi ce seuil ?"))
                get = self.http.request
                throttled = []
                events = []

                def quota_on_final_recheck(method, url, headers, **bounds):
                    response = get(method, url, headers, **bounds)
                    if (len(llm.posts) == 2 and not throttled
                            and urlsplit(url).path.endswith("/issues/3/comments")):
                        throttled.append((clock.value, len(self.http.calls)))
                        return ReadResponse(403, b"secondary rate limit", {"Retry-After": "75"})
                    return response

                with (patch.object(self.http, "request", side_effect=quota_on_final_recheck),
                      self.assertLogs("forge_quota", "WARNING") as logs):
                    self.assertEqual(serve_daemon(config, **options,
                                                 on_cycle=lambda _, event: events.append(event)), "cycle_limit")
                self.assertIn("recheck:threads", logs.output[0])
                self.assertEqual(events[0]["code"], "read:rate_limit")
                self.assertEqual(throttled, [(0, len(self.http.calls))])
                self.assertEqual(len(llm.posts), 2)

                with SQLiteQueue(config) as queue:
                    interrupted = queue.load(pr)
                original, followup = interrupted.jobs
                self.assertEqual(original, audit)
                self.assertEqual((followup.action, followup.status, followup.revision),
                                 (Action.REPLY, JobStatus.INTERRUPTED, repo.head))
                self.assertTrue(followup.trigger.startswith("note:40:"))
                self.assertTrue(set(followup.keys).isdisjoint(interrupted.history.handled))
                self.assertEqual(interrupted.history.handled, prior.history.handled)
                self.assertEqual(interrupted.history.last_audit_revision, repo.head)
                diagnostic = json.loads((folder / f"{followup.id}.json").read_bytes())
                self.assertEqual(diagnostic["action"], "reply")
                self.assertEqual(diagnostic["sha"], repo.head)
                self.assertIsNone(diagnostic["body"])
                self.assertIsNone(diagnostic["report"])
                self.assertTrue((folder / f"{followup.id}.md").is_file())
                self.assertEqual({p: p.read_bytes() for p in audit_exports}, audit_exports)
                ledger = reservations(config.data_dir)
                self.assertEqual(ledger[:len(audit_ledger)], audit_ledger)
                self.assertEqual([entry.job_id for entry in ledger[len(audit_ledger):]], [followup.id])
                fetches = list(repo.fetches)

                resumed_at = []

                def record_read(*args, **kwargs):
                    resumed_at.append(clock.value)
                    return get(*args, **kwargs)

                with patch.object(self.http, "request", side_effect=record_read):
                    self.assertEqual(serve_daemon(config, **options), "cycle_limit")
                self.assertTrue(resumed_at)
                self.assertEqual(min(resumed_at), 75)
                with SQLiteQueue(config) as queue:
                    self.assertEqual(queue.load(pr), interrupted)
                self.assertEqual(reservations(config.data_dir), ledger)
                self.assertEqual(repo.fetches, fetches)
                self.assertEqual(len(llm.posts), 2)

    def _daemon_fixture(self, root):
        repo = SyntheticRepository(root)
        self.http.data.pop(f"/compare/{TARGET}...{HEAD}")
        self.http.data["/pulls/3"]["base"]["sha"] = repo.base
        self.http.data["/pulls/3"]["head"]["sha"] = repo.head
        self.http.data[f"/compare/{repo.base}...{repo.head}"] = {
            "base_commit": {"sha": repo.base}, "merge_base_commit": {"sha": repo.base},
        }
        llm = DaemonHTTP()

        def request(method, url, headers, **options):
            if urlsplit(url).netloc == "api.github.com":
                return self.http.request(method, url, headers, **options)
            return llm.request(method, url, headers, **options)

        http = type("InjectedHTTP", (), {"request": staticmethod(request)})()
        clock = Clock()
        config = settings(root, gitlab=None, read_limits=LIMITS,
                          github=GitHubConfig((self.repo,), self.identity, "fake-token"))
        options = dict(http=http, clock=clock, wait=clock.wait, max_cycles=1, fetcher=repo.fetch)
        return config, repo, llm, clock, options

    def _verify_socket_reads(self, config):
        if not hasattr(socket, "SO_PEERCRED"):
            return
        from dataclasses import replace

        directory = config.data_dir.parent / "api"
        directory.mkdir(mode=0o710)
        directory.chmod(0o710)
        config = replace(config, jobs_api=JobsAPIConfig(directory, ((os.geteuid(), (17,)),)))

        def read(url):
            conn = UnixConnection(directory / SOCKET_NAME)
            try:
                conn.request("GET", url)
                with conn.getresponse() as response:
                    return response.status, json.load(response)
            finally:
                conn.close()

        with SQLiteQueue(config) as queue, serve_jobs_api(queue):
            status, page = read("/v1/jobs?project_id=17")
            self.assertEqual(status, 200)
            self.assertEqual(len(page["jobs"]), 2)
            job = page["jobs"][0]
            detail = "/v1/jobs/" + job["id"]
            status, result = read(detail)
            self.assertEqual((status, result["job"]), (200, job))
            self.assertEqual(read("/v1/jobs?project_id=18"), (404, {"error": {"code": "not_found"}}))

        other_uid = os.geteuid() + 1
        denied = replace(config, jobs_api=JobsAPIConfig(directory, ((other_uid, (17,)),)))
        with SQLiteQueue(denied) as queue, serve_jobs_api(queue):
            for url in ("/v1/jobs?project_id=17", detail):
                self.assertEqual(read(url), (403, {"error": {"code": "access_denied"}}))

    def test_existing_gitlab_scope_cannot_be_opened_or_reinitialized_as_github(self):
        with tempfile.TemporaryDirectory(dir="/tmp/opencode") as tmp:
            root = Path(tmp)
            source = settings(root)
            target = settings(root, gitlab=None, github=GitHubConfig((self.repo,), self.identity, "fake-token"))
            with scope_registry(root), patch("gitlab_live.HTTPS.request", side_effect=AssertionError):
                SQLiteQueue.initialize_new_scope(source)
                before = (source.data_dir / "state.sqlite3").read_bytes()
                with self.assertRaises(StoreError):
                    serve_daemon(target, http=self.http, max_cycles=1)
                distinct = root / "other"
                distinct.mkdir()
                fresh_path = settings(distinct, gitlab=None, github=target.github)
                with self.assertRaises(StoreError):
                    SQLiteQueue.initialize_new_scope(fresh_path)
                self.assertEqual(self.http.calls, [])
                self.assertEqual((source.data_dir / "state.sqlite3").read_bytes(), before)
