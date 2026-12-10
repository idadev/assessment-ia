"""API de consultation sur sockets Unix et état exclusivement synthétiques."""
from contextlib import closing, contextmanager
from dataclasses import replace
from http.client import HTTPConnection
import json
import os
from pathlib import Path
import socket
import sqlite3
import stat
import tempfile
import unittest
from unittest.mock import patch

from daemon_fixtures import Clock, DaemonHTTP, SyntheticRepository, scope_registry, settings, write_config
from gitlab_collect import GitLabReader
from gitlab_config import ConfigError
from gitlab_daemon import serve_daemon
from gitlab_daemon_config import JobsAPIConfig, load_daemon_config
from gitlab_discovery import ProjectGET
from gitlab_jobs import export_pair, load_daemon_prompt
from gitlab_jobs_api import SOCKET_NAME, serve_jobs_api
from gitlab_output import ExportRootError
from gitlab_queue import DB_NAME, SQLiteQueue
from gitlab_queue_admission import admit_project
from gitlab_queue_types import DurableResult, Failed, Interrupted
from gitlab_store import Message, StoreError


class UnixConnection(HTTPConnection):
    def __init__(self, path):
        super().__init__("localhost", timeout=3)
        self.path = path

    def connect(self):
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.sock.settimeout(self.timeout)
        try:
            self.sock.connect(str(self.path))
        except BaseException:
            self.sock.close()
            raise


@unittest.skipUnless(hasattr(socket, "SO_PEERCRED"), "Authentification AF_UNIX Linux requise")
class JobsAPITests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(dir="/tmp/opencode")
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.directory = self.root / "api"
        self.directory.mkdir()
        self.directory.chmod(0o710)
        self.path = self.directory / SOCKET_NAME
        self.uid = os.geteuid()
        self.config = settings(
            self.root, projects=(1, 2), jobs_api=JobsAPIConfig(self.directory, ((self.uid, (1,)),)))
        self.enterContext(scope_registry(self.root))
        self.enterContext(patch("gitlab_live.HTTPS.request",
                                side_effect=AssertionError("Real HTTP forbidden")))
        SQLiteQueue.initialize_new_scope(self.config)
        self.assertFalse(self.path.exists(), "L'initialisation ne démarre pas l'API.")
        self.http = DaemonHTTP()

    def request(self, target="/v1/jobs", method="GET", headers=None):
        conn = UnixConnection(self.path)
        try:
            conn.request(method, target, headers=headers or {})
            with conn.getresponse() as response:
                return response.status, json.load(response)
        finally:
            conn.close()

    def page(self, path="/v1/jobs"):
        status, data = self.request(path)
        self.assertEqual(status, 200, data)
        return data

    def serve(self, **changes):
        return serve_daemon(self.config, http=self.http, max_cycles=1, **changes)

    def open_view(self, config=None):
        self.enterContext(serve_jobs_api(self.enterContext(SQLiteQueue(config or self.config))))

    def test_running_job_is_visible_during_inference_and_export_ack_is_separate(self):
        self.http.add()
        observed = []

        def during_inference(*_):
            count = len(self.http.calls)
            self.assertEqual(self.page("/v1/jobs?state=waiting")["jobs"], [])
            job, = self.page("/v1/jobs?state=running")["jobs"]
            self.assertEqual((job["state"], job["status"], job["export_status"]),
                             ("running", "running", "not_confirmed"))
            self.assertEqual(self.page("/v1/jobs/" + job["id"])["job"], job)
            self.assertEqual(len(self.http.calls), count)
            observed.append(job["id"])

        @contextmanager
        def check_before_ack(*args):
            with export_pair(*args):
                pending, = self.page("/v1/jobs?state=waiting")["jobs"]
                self.assertEqual((pending["status"], pending["export_status"]),
                                 ("result_ready", "awaiting_export"))
                yield

        def after_cycle(*_):
            job, = self.page("/v1/jobs?state=finished")["jobs"]
            self.assertEqual((job["id"], job["status"], job["export_status"]),
                             (observed[0], "prepared", "acknowledged"))
            self.assertEqual(job["reported_status"], "complete")
            self.assertEqual(self.http.remote_writes, [])

        self.http.post_hook = during_inference
        with patch("gitlab_jobs.export_pair", check_before_ack):
            self.assertEqual(self.serve(on_cycle=after_cycle), "cycle_limit")
        self.assertEqual(len(self.http.posts), 1)
        self.assertEqual(len(observed), 1)
        self.assertFalse(self.path.exists())

    def test_projection_filters_and_does_not_expose_private_fields_or_other_projects(self):
        repo = SyntheticRepository(self.root)
        repo.attach(self.http)
        self.http.add()
        self.http.add(kind="merge_requests")
        self.http.add(project=2)
        self.assertEqual(self.serve(fetcher=repo.fetch), "cycle_limit")
        unfiltered = replace(self.config, jobs_api=JobsAPIConfig(self.directory, ((self.uid, (1, 2)),)))
        with SQLiteQueue(unfiltered) as store, serve_jobs_api(store):
            hidden, = self.page("/v1/jobs?project_id=2")["jobs"]
        self.open_view()
        self.assertEqual(stat.S_IMODE(self.path.stat().st_mode), 0o660)
        issue, = self.page("/v1/jobs?project_id=1&iid=42&kind=issue")["jobs"]
        review, = self.page("/v1/jobs?project_id=1&iid=42&kind=mr")["jobs"]
        self.assertEqual(issue["target"], {"project_id": 1, "iid": 42, "kind": "issue"})
        self.assertIsNone(issue["target_sha"])
        self.assertEqual(review["target_sha"], repo.head)
        self.assertEqual(len(self.page()["jobs"]), 2)
        self.assertEqual(self.request("/v1/jobs?project_id=2"), (404, {"error": {"code": "not_found"}}))
        self.assertEqual(self.request("/v1/jobs/" + hidden["id"]),
                         self.request("/v1/jobs/" + "0" * 64))
        self.assertEqual(set(review), {"id", "action", "status", "state", "target", "target_sha",
                                       "result_code", "reported_status", "export_status"})
        data = json.dumps(self.page())
        for private in ("FAKE_", "Question projet", "Synthetic", str(self.root)):
            self.assertNotIn(private, data)

    def test_cursor_stays_below_new_admissions_and_is_scoped(self):
        for iid in (41, 42, 43):
            self.http.add(iid=iid)
        self.http.add(project=2)
        cursor = []

        def during_first_inference(*_):
            if not cursor:
                page = self.page("/v1/jobs?limit=1&kind=issue")
                self.assertEqual(page["jobs"][0]["target"]["iid"], 43)
                cursor.append(page["next_cursor"])

        self.http.post_hook = during_first_inference

        def observe(cycle, _):
            if cycle == 1:
                self.http.add(iid=44)
                return
            older = self.page("/v1/jobs?limit=2&kind=issue&cursor=" + cursor[0])
            self.assertEqual([job["target"]["iid"] for job in older["jobs"]], [42, 41])
            self.assertIsNone(older["next_cursor"])
            self.assertEqual(self.page("/v1/jobs?limit=1")["jobs"][0]["target"]["iid"], 44)
            self.assertEqual(self.request("/v1/jobs?kind=mr&cursor=" + cursor[0])[0], 400)
            self.assertEqual(self.request("/v1/jobs?kind=issue&cursor=" + cursor[0][:-1])[0], 400)

        clock = Clock()
        self.assertEqual(serve_daemon(self.config, http=self.http, clock=clock, wait=clock.wait,
                                      max_cycles=2, on_cycle=observe), "cycle_limit")
        self.open_view()
        self.assertEqual(self.request("/v1/jobs?kind=issue&cursor=" + cursor[0])[0], 400)

    def test_http_access_uses_peer_uid_and_not_header(self):
        other = self.uid + 1
        config = replace(self.config, jobs_api=JobsAPIConfig(self.directory, ((other, (1,)),)))
        self.open_view(config)
        self.assertEqual(self.request(headers={"X-User-Id": str(other)}),
                         (403, {"error": {"code": "access_denied"}}))
        self.assertEqual(self.http.calls, [])

    def test_routes_and_query_keys_are_closed_and_commands_are_not_implemented(self):
        self.open_view()
        for target in ("/v1/jobs?limit=0", "/v1/jobs?limit=101", "/v1/jobs?limit=1&limit=2",
                       "/v1/jobs?iid=42&project_id=1", "/v1/jobs?unknown=1",
                       "/v1/jobs?state=prepared", "/v1/jobs/" + "a" * 64 + "?limit=1"):
            with self.subTest(target=target):
                self.assertEqual(self.request(target)[0], 400)
        self.assertEqual(self.request("/v1/operations/example")[0], 404)
        self.assertEqual(self.request("/v1/projects/1/scans", "POST")[0], 405)
        self.assertEqual(self.http.calls, [])

    def test_busy_state_is_unavailable_not_an_empty_list(self):
        store = self.enterContext(SQLiteQueue(self.config))
        self.enterContext(serve_jobs_api(store))
        with store.transaction():
            self.assertEqual(self.request(), (503, {"error": {"code": "state_unavailable"}}))
        self.assertEqual(self.page()["jobs"], [])

    def test_failed_interrupted_and_obsolete_remain_distinct(self):
        for iid in (41, 42, 43):
            self.http.add(iid=iid)
        with SQLiteQueue(self.config) as store:
            reader = GitLabReader(ProjectGET(self.config.gitlab, self.http), self.config.read_limits)
            admit_project(store, 1, reader.collect_project(store.instance, 1), store.now(), load_daemon_prompt)
            failed, interrupted, obsolete = store.pending()
            key, ident = failed
            store.start(key, ident, profile=Message(f"runtime:{ident}:profile", "user", "{}"),
                        output_limit=100)
            store.finish_run(key, ident, Failed(DurableResult('{"code":"invalid_response","body":null}', None)))
            key, ident = interrupted
            store.start(key, ident, profile=Message(f"runtime:{ident}:profile", "user", "{}"),
                        output_limit=100)
            store.finish_run(key, ident, Interrupted(None))
            store.obsolete(store.job(*obsolete))
            with serve_jobs_api(store):
                result = self.page("/v1/jobs?state=finished")["jobs"]
            self.assertEqual([job["status"] for job in result], ["obsolete", "interrupted", "failed"])
            self.assertEqual([job["export_status"] for job in result], ["not_confirmed"] * 3)
            self.assertEqual(result[-1]["result_code"], "invalid_response")

    def test_socket_collision_fails_before_network_and_does_not_remove_existing_file(self):
        self.path.write_text("fixture")
        with self.assertRaises(OSError):
            self.serve()
        self.assertEqual(self.path.read_text(), "fixture")
        self.assertEqual(self.http.calls, [])

    def test_startup_with_missing_export_root_does_not_open_socket(self):
        self.config.output_dir.rmdir()
        with self.assertRaises(ExportRootError):
            self.serve()
        self.assertFalse(self.path.exists())
        self.assertEqual(self.http.calls, [])

    def test_socket_directory_must_be_disjoint_and_private(self):
        with self.assertRaises(ConfigError):
            replace(self.config, jobs_api=replace(self.config.jobs_api, directory=self.config.data_dir / "api"))
        overlaps_registry = replace(self.config, jobs_api=replace(
            self.config.jobs_api, directory=self.root / ".scope-registry" / "api"))
        with self.assertRaises(StoreError):
            serve_daemon(overlaps_registry, http=self.http, max_cycles=1)
        self.directory.chmod(0o770)
        with self.assertRaisesRegex(RuntimeError, "0710"):
            self.serve()
        self.assertEqual(self.http.calls, [])
        self.assertFalse(self.path.exists())

    def test_optional_api_config_preserves_schema_and_refuses_invalid_grants(self):
        config_path = write_config(self.root / "fixture.toml", projects=(1, 2))
        base = config_path.read_text()
        self.assertIsNone(load_daemon_config(config_path).jobs_api)
        api = f'\n[api]\ndirectory = "api"\nreaders = [{{uid = {self.uid}, projects = [1]}}]\n'
        config_path.write_text(base + api)
        self.assertEqual(load_daemon_config(config_path).jobs_api, self.config.jobs_api)
        for wrong in (api.replace("[1]", "[3]"), api.replace("[1]", "[1, 1]"),
                      api.replace("[1]", "[true]"), api.replace("directory", "socket")):
            with self.subTest(config=wrong), self.assertRaises(ConfigError):
                config_path.write_text(base + wrong)
                load_daemon_config(config_path)
        database = self.config.data_dir / DB_NAME
        before = database.read_bytes()
        with SQLiteQueue(replace(self.config, jobs_api=None)):
            self.assertFalse(self.path.exists())
        self.open_view()
        self.assertEqual(self.page()["jobs"], [])
        self.assertEqual(database.read_bytes(), before)
        with closing(sqlite3.connect(database.as_uri() + "?mode=ro", uri=True)) as db:
            self.assertEqual(db.execute("PRAGMA user_version").fetchone(), (2,))
