"""Découverte et revalidation sur HTTP synthétique uniquement, sans configuration locale."""

from dataclasses import replace
import hashlib
import json
import unittest
from urllib.parse import parse_qs, urlsplit

from support_e3 import APP
from gitlab_collect import CollectionError, GitLabReader, ReadCode, ReadResponse
from gitlab_discovery import ProjectGET, ProjectSource
from gitlab_policy import Kind
from gitlab_revision import Selection
from gitlab_store import ConversationKey
from test_gitlab_poll import CONFIG, LIMITS, OfflineGitLab, discussion, note


class ProjectHTTP:
    def __init__(self, config=CONFIG):
        self.config = config
        self.gitlab = OfflineGitLab()
        self.calls = []
        self.hook = None
        self.metadata = {
            project: {"id": project,
                      "http_url_to_repo": config.url.rstrip("/") + f"/group/project-{project}.git",
                      "default_branch": "NEVER_SELECT_THIS"}
            for project in config.projects
        }

    def request(self, method, url, headers, *, timeout, max_bytes):
        self.calls.append((method, url, dict(headers), timeout, max_bytes))
        if method != "GET":
            raise AssertionError("Écriture GitLab interdite")
        prefix = self.config.url.rstrip("/") + "/api/v4"
        if not url.startswith(prefix + "/"):
            raise AssertionError("Instance hors contrat")
        parsed = urlsplit(url.removeprefix(prefix))
        path = parsed.path
        params = {k: int(v[0]) if k in ("page", "per_page") else v[0]
                  for k, v in parse_qs(parsed.query).items()}
        if self.hook:
            response = self.hook(path, params, len(self.calls))
            if response is not None:
                return response
        if path.count("/") == 2:
            return ReadResponse(200, json.dumps(self.metadata[int(path.rsplit("/", 1)[1])]).encode(), {})
        return self.gitlab.get(path, params, timeout=timeout, max_bytes=max_bytes)

    @property
    def paths(self):
        prefix = self.config.url.rstrip("/") + "/api/v4"
        return [urlsplit(call[1].removeprefix(prefix)).path for call in self.calls]


class DiscoveryTests(unittest.TestCase):
    def setUp(self):
        self.config = replace(CONFIG, projects=(1, 2))
        self.http = ProjectHTTP(self.config)
        self.instance = hashlib.sha256(self.config.url.rstrip("/").encode()).hexdigest()
        self.key = ConversationKey(self.instance, 2, Kind.MR_MAIN, 42)
        self.http.gitlab.add(project=2, notes=[
            discussion(note(i, project=2)) for i in (1, 2, 3)])
        self.refs = tuple(self.http.gitlab.resources[2, "merge_requests", 42]["diff_refs"][k]
                          for k in ("base_sha", "start_sha", "head_sha"))
        self.source = ProjectSource(self.config, self.http, LIMITS)

    def current(self, key=None, **options):
        return self.source.current(
            self.key if key is None else key,
            **{"timeout": 10, "max_bytes": 131072, "cancelled": lambda: False, **options})

    def revision(self, refs=None, **options):
        return self.source.revision(
            self.key, self.refs if refs is None else refs,
            **{"timeout": 10, "max_bytes": 131072, "cancelled": lambda: False, **options})

    def assert_code(self, code, function, *args, **kwargs):
        with self.assertRaises(CollectionError) as raised:
            function(*args, **kwargs)
        self.assertEqual(raised.exception.code, code)
        return raised.exception

    def test_all_projects_issue_mr_and_discussion_pages_are_discovered_twice(self):
        for project in self.config.projects:
            for iid in (41, 42, 43):
                self.http.gitlab.add(project=project, iid=iid, kind="issues", state="closed",
                                     notes=[discussion(note(1, project=project))])
                if (project, "merge_requests", iid) not in self.http.gitlab.resources:
                    self.http.gitlab.add(project=project, iid=iid)
        self.http.gitlab.resources[1, "merge_requests", 41]["state"] = "merged"
        reader = GitLabReader(ProjectGET(self.config, self.http), LIMITS)
        found = tuple(c for project in self.config.projects
                      for c in reader.collect_project(self.instance, project))
        self.assertEqual(len(found), 12)
        self.assertEqual({c.key.project for c in found}, {1, 2})
        self.assertEqual({c.key.kind for c in found}, {Kind.ISSUE, Kind.MR_MAIN})
        self.assertEqual({c.status.value for c in found}, {"opened", "closed", "merged"})
        self.assertEqual(len(next(c for c in found if c.key == self.key).discussions), 3)
        for project in self.config.projects:
            for endpoint in ("issues", "merge_requests"):
                calls = [p for path, p, _, _ in self.http.gitlab.calls
                         if path == f"/projects/{project}/{endpoint}"]
                self.assertEqual([p["page"] for p in calls], [1, 2, 1, 2])
                self.assertTrue(all(p["state"] == p["scope"] == "all" for p in calls))
                self.assertTrue(all("updated_after" not in p for p in calls))
        self.assertTrue(all(c[0] == "GET" and c[2] == {"PRIVATE-TOKEN": CONFIG.token}
                            for c in self.http.calls))
        self.assertEqual(self.http.paths.count("/projects/2/merge_requests/42/discussions"), 4)

    def test_current_reads_only_exact_target_and_normalizes_issue_and_mr(self):
        self.assertTrue(self.source.readonly_live)
        self.assertEqual(self.source.profile, "gitlab-projects-v1")
        current = self.current()
        self.assertEqual(current.key, self.key)
        self.assertEqual(current.refs, self.refs)
        self.assertEqual([n.comment.id for n in current.main_notes], [1, 2, 3])
        self.assertEqual(set(self.http.paths), {
            "/projects/2/merge_requests/42", "/projects/2/merge_requests/42/discussions"})
        issue = replace(self.key, kind=Kind.ISSUE)
        self.http.gitlab.add(project=2, kind="issues",
                             notes=[discussion(note(9, project=2), individual=False)])
        self.http.calls.clear()
        current = self.current(issue)
        self.assertIsNone(current.refs)
        self.assertEqual(current.main_notes[0].comment.id, 9)
        self.assertEqual(set(self.http.paths), {
            "/projects/2/issues/42", "/projects/2/issues/42/discussions"})

    def test_current_detects_note_state_and_each_ref_change_between_scans(self):
        changes = (
            lambda: self.http.gitlab.discussions[2, "merge_requests", 42][0]["notes"][0].update(body="Edited"),
            lambda: self.http.gitlab.resources[2, "merge_requests", 42].update(state="closed"),
            *(lambda field=field: self.http.gitlab.resources[2, "merge_requests", 42]["diff_refs"].update(
                {field: "d" * 40}) for field in ("base_sha", "start_sha", "head_sha")),
        )
        for change in changes:
            with self.subTest(change=change):
                self.setUp()
                def hook(path, params, count):
                    if count == 4:
                        change()
                self.http.hook = hook
                self.assert_code(ReadCode.CHANGED, self.current)

    def test_current_rejects_wrong_resource_and_malformed_detail(self):
        for field, value in (("project_id", 1), ("iid", 43), ("diff_refs", None)):
            with self.subTest(field=field):
                self.http.gitlab.resources[2, "merge_requests", 42][field] = value
                self.assert_code(ReadCode.INCOMPLETE if field == "diff_refs" else ReadCode.INVALID,
                                 self.current)
                self.setUp()
        self.http.hook = lambda *args: ReadResponse(200, b"[]", {})
        self.assert_code(ReadCode.INVALID, self.current)

    def test_unconfigured_keys_never_reach_http(self):
        for key in (replace(self.key, instance="0" * 64), replace(self.key, project=3),
                    replace(self.key, kind=Kind.REPOSITORY), None, {}):
            with self.subTest(key=key):
                self.assert_code(ReadCode.FORBIDDEN, self.source.current, key,
                                 timeout=10, max_bytes=131072, cancelled=lambda: False)
        self.assertEqual(self.http.calls, [])

    def test_get_whitelist_rejects_urls_non_numeric_projects_and_other_endpoints(self):
        transport = ProjectGET(self.config, self.http)
        paths = (
            "https://attacker.invalid/projects/1", "//attacker.invalid/projects/1",
            "/projects/3/issues", "/projects/01/issues", "/projects/group%2Fname/issues",
            "/projects/1/repository/branches/main", "/projects/1/repository/tags/v1",
            "/projects/1/repository/files/readme", "/projects/1/issues/42/notes",
            "/projects/1/merge_requests/42/merge", "/projects/1/merge_requests/42/versions",
            "/projects/1/issues/0", "/projects/1/issues/-1", "/projects/1/issues/1/",
            "/projects/1/issues/1/discussions/abc", "/projects/1/issues/1?private_token=other",
            "/projects/1/../2/issues", "/projects/1%2Fissues", "/projects/1/issues#x", None,
        )
        for path in paths:
            with self.subTest(path=path):
                self.assert_code(ReadCode.FORBIDDEN, transport.get, path, {}, timeout=1, max_bytes=1000)
        self.assertEqual(self.http.calls, [])

    def test_discovery_stops_on_missing_headers_total_or_page_skips(self):
        for headers in ({}, {"X-Page": "1", "X-Per-Page": "2", "X-Next-Page": "3"},
                        {"X-Page": "1", "X-Per-Page": "2", "X-Next-Page": "", "X-Total": "1"}):
            with self.subTest(headers=headers):
                self.http.hook = lambda *args: ReadResponse(200, b"[]", headers)
                reader = GitLabReader(ProjectGET(self.config, self.http), LIMITS)
                self.assert_code(ReadCode.INCOMPLETE, reader.collect_project, self.instance, 1)

    def test_current_discussion_pagination_is_strict(self):
        self.http.hook = lambda path, params, count: (
            ReadResponse(200, b"[]", {}) if path.endswith("/discussions") else None)
        self.assert_code(ReadCode.INCOMPLETE, self.current)

    def test_http_statuses_are_closed_errors_without_retry_or_redirect(self):
        for status, code in ((401, ReadCode.AUTHENTICATION), (403, ReadCode.FORBIDDEN),
                             (404, ReadCode.NOT_FOUND), (429, ReadCode.RATE_LIMIT),
                             (302, ReadCode.REDIRECT), (503, ReadCode.TRANSPORT)):
            reader = GitLabReader(ProjectGET(self.config, self.http), LIMITS)
            for operation in (self.current, lambda: reader.collect_project(self.instance, 1)):
                with self.subTest(status=status, operation=operation):
                    self.http.calls.clear()
                    self.http.hook = lambda *args: ReadResponse(status, b"private remote body", {})
                    self.assert_code(code, operation)
                    self.assertEqual(len(self.http.calls), 1)

    def test_transport_timeouts_and_arbitrary_errors_are_closed_without_leaking(self):
        for failure, code in ((TimeoutError("FICTITIOUS_SECRET"), ReadCode.TIMEOUT),
                              (OSError("FICTITIOUS_SECRET"), ReadCode.TRANSPORT),
                              (RuntimeError("FICTITIOUS_SECRET"), ReadCode.TRANSPORT)):
            with self.subTest(code=code):
                def hook(*args):
                    raise failure
                self.http.hook = hook
                reader = GitLabReader(ProjectGET(self.config, self.http), LIMITS)
                for operation in (self.current, lambda: reader.collect_project(self.instance, 1)):
                    error = self.assert_code(code, operation)
                    self.assertNotIn("FICTITIOUS_SECRET", str(error))

    def test_malformed_http_responses_and_json_are_closed(self):
        for response in (None, ReadResponse(True, b"{}", {}),
                         ReadResponse(200, "not bytes", {}), ReadResponse(200, b"{}", None),
                         ReadResponse(200, b"{}", {"bad": 1}), ReadResponse(200, b"{", {}),
                         ReadResponse(200, b'{"id":1,"id":2}', {})):
            with self.subTest(response=response):
                self.http.hook = lambda *args: response
                # None est un résultat malformé du transport, pas une réponse de fixture.
                if response is None:
                    class InvalidHTTP:
                        def request(self, *args, **kwargs):
                            return None
                    source = ProjectSource(self.config, InvalidHTTP(), LIMITS)
                    self.assert_code(ReadCode.INVALID, source.current, self.key,
                                     timeout=10, max_bytes=131072, cancelled=lambda: False)
                else:
                    self.assert_code(ReadCode.INVALID, self.current)

    def test_cancellation_from_constructor_or_caller_prevents_any_request(self):
        self.assert_code(ReadCode.CANCELLED, self.current, cancelled=lambda: True)
        self.source = ProjectSource(self.config, self.http, LIMITS, cancelled=lambda: True)
        self.assert_code(ReadCode.CANCELLED, self.current)
        self.assertEqual(self.http.calls, [])

    def test_cancellation_during_request_is_not_a_successful_snapshot(self):
        cancelled = [False]
        def hook(*args):
            cancelled[0] = True
        self.http.hook = hook
        self.assert_code(ReadCode.CANCELLED, self.current, cancelled=lambda: cancelled[0])
        self.assertEqual(len(self.http.calls), 1)

    def test_fractional_caller_deadline_is_not_reset_by_collect_project(self):
        clock = [0.0]
        self.source = ProjectSource(self.config, self.http, LIMITS, monotonic=lambda: clock[0])
        def hook(*args):
            clock[0] += 0.15
        self.http.hook = hook
        self.assert_code(ReadCode.TIMEOUT, self.current, timeout=0.25)
        self.assertEqual(len(self.http.calls), 2)
        self.assertAlmostEqual(self.http.calls[0][3], 0.25)
        self.assertAlmostEqual(self.http.calls[1][3], 0.10)

    def test_existing_pass_request_and_call_limits_remain_enforced(self):
        clock = [0.0]
        self.source = ProjectSource(self.config, self.http, replace(LIMITS, pass_seconds=1),
                                    monotonic=lambda: clock[0])
        def hook(*args):
            clock[0] += 1.1
        self.http.hook = hook
        self.assert_code(ReadCode.TIMEOUT, self.current, timeout=10)
        self.assertEqual(self.http.calls[0][3], 1)
        self.http.hook = None
        self.source = ProjectSource(self.config, self.http, replace(LIMITS, max_calls=1))
        self.assert_code(ReadCode.LIMIT, self.current)

    def test_response_snapshot_and_total_caller_bytes_are_bounded(self):
        self.assert_code(ReadCode.LIMIT, self.current, max_bytes=10)
        self.assertLessEqual(self.http.calls[0][4], 10)
        self.http.calls.clear()
        detail = self.http.gitlab.resources[2, "merge_requests", 42]
        self.http.gitlab.discussions[2, "merge_requests", 42] = []
        # Chaque réponse tient seule, mais pas les deux scans cumulés.
        maximum = len(json.dumps(detail).encode()) + 2
        self.assert_code(ReadCode.LIMIT, self.current, max_bytes=maximum)
        self.assertEqual(len(self.http.calls), 2)
        self.source = ProjectSource(self.config, self.http, replace(LIMITS, max_snapshot_bytes=1))
        self.assert_code(ReadCode.LIMIT, self.current)

    def test_invalid_caller_bounds_or_params_do_not_reach_http(self):
        for options in ({"timeout": 0}, {"timeout": float("nan")}, {"timeout": float("inf")},
                        {"timeout": True}, {"timeout": 10**1000}, {"max_bytes": 0}, {"max_bytes": True},
                        {"max_bytes": 1.5}, {"cancelled": None}):
            with self.subTest(options=options):
                self.assert_code(ReadCode.INVALID, self.current, **options)
        transport = ProjectGET(self.config, self.http)
        for params in (None, [], {"page": []}, {1: "bad"}, {"page": True}):
            self.assert_code(ReadCode.INVALID, transport.get, "/projects/1", params,
                             timeout=1, max_bytes=1000)
        self.assertEqual(self.http.calls, [])

    def test_revision_uses_only_exact_mr_head_refs_and_validated_project_metadata(self):
        revision = self.revision()
        self.assertEqual(revision.project, 2)
        self.assertEqual(revision.selector, Selection(mr=42))
        self.assertEqual((revision.head, revision.refs), (self.refs[2], self.refs))
        self.assertEqual(revision.fetch_ref, "refs/merge-requests/42/head")
        self.assertEqual(revision.clone_url, "https://gitlab.example/group/project-2.git")
        self.assertEqual(set(self.http.paths), {
            "/projects/2", "/projects/2/merge_requests/42",
            "/projects/2/merge_requests/42/discussions"})
        self.assertEqual(self.http.paths.count("/projects/2"), 2)

    def test_revision_rejects_each_stale_expected_ref_and_current_sha_mismatch(self):
        for index in range(3):
            with self.subTest(index=index):
                refs = list(self.refs)
                refs[index] = "d" * 40
                self.assert_code(ReadCode.CHANGED, self.revision, tuple(refs))
        self.http.gitlab.resources[2, "merge_requests", 42]["sha"] = "d" * 40
        self.assert_code(ReadCode.CHANGED, self.revision)
        self.assert_code(ReadCode.CHANGED, self.current)
        self.assertFalse(any("repository/" in path for path in self.http.paths))

    def test_revision_rejects_issue_malformed_refs_and_unconfigured_keys_before_http(self):
        self.assert_code(ReadCode.FORBIDDEN, self.source.revision,
                         replace(self.key, kind=Kind.ISSUE), self.refs,
                         timeout=10, max_bytes=131072, cancelled=lambda: False)
        for refs in ((), list(self.refs), ("x",) * 3, (None,) * 3):
            self.assert_code(ReadCode.INVALID, self.revision, refs)
        self.assert_code(ReadCode.FORBIDDEN, self.source.revision,
                         replace(self.key, project=3), self.refs,
                         timeout=10, max_bytes=131072, cancelled=lambda: False)
        self.assertEqual(self.http.calls, [])

    def test_revision_rejects_clone_url_escape_and_wrong_metadata_project(self):
        for clone in (
                "https://attacker.invalid/group/project.git",
                "https://gitlab.example.attacker.invalid/group/project.git",
                "https://user:password@gitlab.example/group/project.git",
                "https://gitlab.example/group/project.git?token=fake",
                "https://gitlab.example/group/project.git#fragment",
                "https://gitlab.example/group/../project.git",
                "https://gitlab.example/group/%2e%2e/project.git",
                "https://gitlab.example/group//project.git",
                "https://gitlab.example/group/project", None):
            with self.subTest(clone=clone):
                self.http.metadata[2]["http_url_to_repo"] = clone
                self.assert_code(ReadCode.INVALID, self.revision)
        self.http.metadata[2] = {**self.http.metadata[1], "id": 1}
        self.assert_code(ReadCode.INVALID, self.revision)

    def test_revision_detects_metadata_or_target_changes_between_scans(self):
        for change in (
                lambda: self.http.metadata[2].update(
                    http_url_to_repo="https://gitlab.example/group/renamed.git"),
                lambda: self.http.gitlab.resources[2, "merge_requests", 42]["diff_refs"].update(
                    head_sha="d" * 40)):
            with self.subTest(change=change):
                self.setUp()
                def hook(path, params, count):
                    if count == 5:
                        change()
                self.http.hook = hook
                self.assert_code(ReadCode.CHANGED, self.revision)

    def test_instance_subpath_and_trailing_slash_are_preserved_without_default_selection(self):
        config = replace(self.config, url="https://gitlab.example/installation/")
        http = ProjectHTTP(config)
        http.gitlab.add(project=2)
        source = ProjectSource(config, http, LIMITS)
        key = replace(self.key, instance=hashlib.sha256(config.url.rstrip("/").encode()).hexdigest())
        revision = source.revision(key, self.refs, timeout=10, max_bytes=131072,
                                   cancelled=lambda: False)
        self.assertEqual(revision.clone_url, "https://gitlab.example/installation/group/project-2.git")
        self.assertTrue(all(call[1].startswith("https://gitlab.example/installation/api/v4/")
                            for call in http.calls))


if __name__ == "__main__":
    unittest.main()
