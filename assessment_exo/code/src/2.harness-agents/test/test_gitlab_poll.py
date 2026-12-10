"""GitLab synthétique en mémoire + magasin temporaire ; aucun réseau ou fournisseur."""

from dataclasses import replace
from datetime import datetime, timedelta, timezone
import hashlib
import json
from pathlib import Path
import re
import tempfile
import unittest
from unittest.mock import patch

from support_e3 import APP
from gitlab_collect import (
    CollectionError, GitLabReader, ReadCode, ReadLimits, ReadResponse,
)
from gitlab_config import AgentIdentity, GitLabConfig
from gitlab_policy import Action, Kind, render_comment
from gitlab_poll import JobLimits, poll_once
from gitlab_prompts import load_prompt
from gitlab_store import ConversationKey, JobStatus, Store, StoreError


NOW = datetime(2026, 11, 17, 12, tzinfo=timezone.utc)
STAMP = NOW.isoformat()
SHA = "a" * 40
IDENTITY = AgentIdentity("support_bot", "support")
CONFIG = GitLabConfig("https://gitlab.example", (1,), IDENTITY, "FAKE_PRIVATE_TOKEN")
INSTANCE = hashlib.sha256(CONFIG.url.encode()).hexdigest()
KEY = ConversationKey(INSTANCE, 1, Kind.MR_MAIN, 42)
LIMITS = ReadLimits(
    per_page=2, max_pages=10, max_items=30, max_calls=200,
    max_response_bytes=16_384, max_snapshot_bytes=131_072,
    request_seconds=2, pass_seconds=20,
)
JOBS = JobLimits(seconds=120, turns=2, commands=1)


def note(number, body="Question", *, project=1, **overrides):
    return {
        "id": number, "body": body, "created_at": STAMP, "updated_at": STAMP,
        "project_id": project, "noteable_iid": None, "type": None, "system": False,
        "resolvable": False, "author": {
            "id": 7, "username": "other_bot", "email": "FICTITIOUS_UNUSED_EMAIL",
        }, **overrides,
    }


def discussion(*notes, individual=True, name=None):
    return {"id": name or f"d{notes[0]['id']}", "individual_note": individual, "notes": list(notes)}


class OfflineGitLab:
    """Seul effet : GET simulés mémorisés ; aucun HTTP, POST ou secret requis."""
    def __init__(self):
        self.resources = {}
        self.discussions = {}
        self.calls = []
        self.hook = None

    def add(self, *, project=1, iid=42, kind="merge_requests", notes=(), state="opened"):
        self.resources[project, kind, iid] = {
            "id": 1000 + iid, "iid": iid, "project_id": project, "state": state,
            "title": "Synthetic request", "description": "Synthetic description",
            "updated_at": STAMP,
            **({"diff_refs": {"base_sha": "b" * 40, "start_sha": "c" * 40, "head_sha": SHA}}
               if kind == "merge_requests" else {}),
        }
        self.discussions[project, kind, iid] = list(notes)

    def get(self, path, params, *, timeout, max_bytes):
        self.calls.append((path, dict(params), timeout, max_bytes))
        if self.hook:
            result = self.hook(path, params, len(self.calls))
            if result is not None:
                return result
        match = re.fullmatch(
            r"/projects/([1-9][0-9]*)/(issues|merge_requests)(?:/([1-9][0-9]*)(/discussions)?)?", path)
        if match is None:
            raise AssertionError("Route hors contrat")
        project, kind, iid, is_discussions = match.groups()
        project = int(project)
        headers = {}
        if iid and not is_discussions:
            data = self.resources[project, kind, int(iid)]
        else:
            if iid:
                rows = self.discussions[project, kind, int(iid)]
            else:
                if (params.get("order_by"), params.get("scope")) != ("created_at", "all"):
                    raise AssertionError("Filtres GitLab hors contrat")
                rows = [r for (p, k, _), r in sorted(self.resources.items()) if (p, k) == (project, kind)]
            page, per_page = params["page"], params["per_page"]
            data = rows[(page - 1) * per_page:page * per_page]
            headers = {
                "X-Page": str(page), "X-Per-Page": str(per_page),
                "X-Next-Page": str(page + 1) if page * per_page < len(rows) else "",
                "X-Total": str(len(rows)),
            }
        return ReadResponse(200, json.dumps(data).encode(), headers)


class PollTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(dir="/tmp/opencode")
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name) / "work"
        self.store = Store(self.root, now=lambda: NOW).__enter__()
        self.addCleanup(lambda: self.store.close())
        self.api = OfflineGitLab()
        self.reader = GitLabReader(self.api, LIMITS)
        self.api.add(notes=[discussion(note(1))])

    def poll(self, *, config=CONFIG, now=NOW):
        return poll_once(config, self.reader, self.store, JOBS, now=lambda: now)

    def reopen(self):
        self.store.close()
        self.store = Store(self.root, now=lambda: NOW).__enter__()

    def prepared(self, key=KEY):
        job = self.store.load(key).jobs[-1]
        self.store.start(key, job.id)
        self.store.record_result(key, job.id, render_comment("Synthetic report", IDENTITY))
        self.store.complete_prepared(key, job.id)
        return job

    def assert_no_cursor(self, project=1):
        self.assertIsNone(self.store.cursor(INSTANCE, project))

    def test_complete_paginated_project_and_notes_with_timestamp_ties(self):
        self.api.discussions[1, "merge_requests", 42] = [
            discussion(note(4)), discussion(note(2)), discussion(note(1)),
        ]
        for iid in (43, 44):
            self.api.add(iid=iid)
        self.api.add(kind="issues", iid=42, notes=[discussion(note(1, "Issue-specific text"))])
        batches = self.poll()
        self.assertEqual(len(batches[0].admissions), 4)
        self.assertEqual(self.store.cursor(INSTANCE, 1), NOW)
        job = self.store.load(KEY).jobs[0]
        self.assertTrue(any(key.startswith("note:4:") for key in job.keys))
        self.assertTrue(any(p.get("page") == 2 for _, p, _, _ in self.api.calls))
        for path, params, _, _ in self.api.calls:
            if path in ("/projects/1/issues", "/projects/1/merge_requests"):
                self.assertEqual(params["state"], "all")
                self.assertNotIn("updated_after", params)

    def test_pending_job_and_snapshot_deduplicate_after_restart_without_resetting_deadline(self):
        first = self.poll()[0].admissions[0].job_id
        record = self.store.load(KEY)
        self.reopen()
        result = self.poll(now=NOW + timedelta(seconds=10))[0].admissions[0]
        self.assertEqual((result.job_id, result.decision.reason), (first, "existing_job"))
        current = self.store.load(KEY)
        self.assertEqual(current, record)
        self.assertEqual(current.jobs[0].expires_at, NOW + timedelta(seconds=JOBS.seconds))

    def test_preparation_only_marks_event_handled_without_infinite_reanalysis(self):
        self.poll()
        self.prepared()
        result = self.poll()[0].admissions[0]
        self.assertEqual(result.decision.action, Action.WAIT)
        self.assertIsNone(result.job_id)
        self.assertEqual(len(self.store.load(KEY).jobs), 1)

    def test_signed_last_blocks_new_audit_even_after_commit(self):
        self.api.discussions[1, "merge_requests", 42].append(
            discussion(note(99, render_comment("Previous answer", IDENTITY))))
        self.api.resources[1, "merge_requests", 42]["diff_refs"]["head_sha"] = "d" * 40
        result = self.poll()[0].admissions[0]
        self.assertEqual((result.decision.action, result.decision.reason), (Action.WAIT, "agent_last"))
        self.assertEqual(self.store.load(KEY).jobs, ())

    def test_new_note_is_found_without_parent_update_timestamp_change(self):
        self.poll()
        self.prepared()
        self.api.discussions[1, "merge_requests", 42].append(discussion(note(2, "Why?")))
        result = self.poll()[0].admissions[0]
        self.assertEqual(result.decision.action, Action.REPLY)
        self.assertEqual(len(self.store.load(KEY).jobs), 2)

    def test_new_explicit_mention_overrides_signed_last_without_self_loop(self):
        self.api.discussions[1, "merge_requests", 42] = [
            discussion(note(1, "@support_bot explain")),
            discussion(note(2, render_comment("Earlier answer", IDENTITY))),
        ]
        result = self.poll()[0].admissions[0]
        self.assertEqual(result.decision.action, Action.REPLY)
        self.prepared()
        self.assertEqual(self.poll()[0].admissions[0].decision.action, Action.WAIT)

    def test_native_discussions_are_sources_not_autonomous_triggers(self):
        self.api.discussions[1, "merge_requests", 42] = [
            discussion(note(1, render_comment("Answer", IDENTITY))),
            discussion(note(3, "@support_bot native question", type="DiscussionNote",
                            resolvable=True, resolved=False),
                       individual=False, name="native-open"),
            discussion(note(4, "Resolved native", type="DiffNote", resolvable=True, resolved=True),
                       individual=False, name="native-resolved"),
        ]
        result = self.poll()[0].admissions[0]
        self.assertEqual(result.decision.action, Action.WAIT)
        payload = json.loads(self.store.load(KEY).messages[0].body)
        self.assertEqual(len(payload["discussions"]), 3)
        self.assertFalse(any(p.name == "threads" for p in self.root.rglob("*")))

    def test_system_note_policy_is_explicitly_deferred_not_silently_filtered(self):
        self.api.discussions[1, "merge_requests", 42].append(
            discussion(note(2, "System event", system=True)))
        result = self.poll()[0].admissions[0]
        self.assertEqual((result.decision.action, result.decision.reason),
                         (Action.DEFER, "system_note_policy_pending"))
        self.assertEqual(self.store.load(KEY).jobs, ())
        self.assertEqual(len(self.store.load(KEY).messages), 1)

    def test_other_bot_author_is_admitted_and_unknown_author_fields_not_persisted(self):
        result = self.poll()[0].admissions[0]
        self.assertEqual(result.decision.action, Action.AUDIT)
        text = self.root.joinpath(*KEY.parts, "state.toml").read_text()
        self.assertNotIn(CONFIG.token, text)
        self.assertNotIn("FICTITIOUS_UNUSED_EMAIL", text)
        self.assertIn("other_bot", text)

    def test_closed_and_merged_objects_are_saved_without_admission(self):
        self.api.resources[1, "merge_requests", 42]["state"] = "merged"
        self.api.add(kind="issues", iid=7, state="closed")
        result = self.poll()[0]
        self.assertTrue(all(a.decision.action is Action.WAIT for a in result.admissions))
        self.assertTrue(all(not self.store.load(a.key).jobs for a in result.admissions))

    def test_empty_issue_is_deferred_and_empty_mr_admits_an_audit(self):
        self.api.discussions[1, "merge_requests", 42] = []
        self.api.add(kind="issues", iid=7)
        result = self.poll()[0]
        self.assertEqual([a.decision.action for a in result.admissions], [Action.DEFER, Action.AUDIT])

    def test_edited_processed_note_is_deferred(self):
        self.poll()
        self.prepared()
        self.api.discussions[1, "merge_requests", 42][0]["notes"][0]["body"] = "Edited question"
        result = self.poll()[0].admissions[0]
        self.assertEqual(result.decision.reason, "comment_edit_policy_pending")
        self.assertEqual(len(self.store.load(KEY).jobs), 1)

    def test_deleted_confirmed_reply_is_admitted_after_restart(self):
        self.poll()
        job = self.prepared()
        intent = self.store.begin_publication(KEY, job.id, identity=IDENTITY, revision=SHA).intent
        self.store.confirm_publication(KEY, job.id, receipt=99,
                                       digest=intent.digest, correlation=intent.correlation)
        self.reopen()
        result = self.poll()[0].admissions[0]
        self.assertEqual((result.decision.action, result.decision.reason),
                         (Action.REPLY, "deleted_last_response"))
        self.assertEqual(len(self.store.load(KEY).jobs), 2)
        self.assertEqual(self.poll()[0].admissions[0].job_id, result.job_id)

    def test_uncertain_publication_is_not_hidden_by_agent_last_comment(self):
        self.poll()
        job = self.prepared()
        self.store.begin_publication(KEY, job.id, identity=IDENTITY, revision=SHA)
        self.reopen()
        self.store.recover(KEY)
        self.api.discussions[1, "merge_requests", 42].append(
            discussion(note(99, render_comment("Possibly published answer", IDENTITY))))
        result = self.poll()[0].admissions[0]
        self.assertEqual(result.decision.reason, "reconciliation_required")
        self.assertEqual(len(self.store.load(KEY).jobs), 1)
        self.assertEqual(self.store.load(KEY).jobs[0].status, JobStatus.UNCERTAIN)
        self.assertEqual(self.store.load(KEY).history.previous_last_id, 1)

    def test_running_job_requires_explicit_recovery_not_automatic_restart(self):
        job_id = self.poll()[0].admissions[0].job_id
        self.store.start(KEY, job_id)
        self.store.reserve(KEY, job_id, "turns")
        self.reopen()
        self.assertEqual(self.poll()[0].admissions[0].decision.reason, "recovery_required")
        self.store.recover(KEY)
        result = self.poll()[0].admissions[0]
        self.assertEqual(result.job_id, job_id)
        self.assertEqual(self.store.load(KEY).jobs[0].turns, 1)

    def test_changed_snapshot_obsoletes_pending_job_but_keeps_original_input(self):
        first = self.poll()[0].admissions[0].job_id
        initial = self.store.load(KEY).messages[0]
        self.api.discussions[1, "merge_requests", 42].append(discussion(note(2)))
        second = self.poll()[0].admissions[0].job_id
        record = self.store.load(KEY)
        self.assertNotEqual(first, second)
        self.assertEqual([j.status for j in record.jobs], [JobStatus.OBSOLETE, JobStatus.PENDING])
        self.assertIn(initial, record.messages)
        for job in record.jobs:
            message = next(m for m in record.messages if m.source.endswith(job.input_digest))
            self.assertEqual(hashlib.sha256(message.body.encode()).hexdigest(), job.input_digest)

    def test_changed_agent_identity_requires_review_without_resetting_old_job(self):
        self.poll()
        config = replace(CONFIG, identity=AgentIdentity("another_bot", "other"))
        result = self.poll(config=config)[0].admissions[0]
        self.assertEqual(result.decision.reason, "configuration_review_required")
        self.assertEqual(self.store.load(KEY).jobs[0].signature, IDENTITY.signature)

    def test_prompt_change_requires_review_without_new_job(self):
        self.poll()
        old = load_prompt(Action.AUDIT)
        with patch("gitlab_poll.load_prompt", return_value=replace(old, text=old.text + "\nChanged.")):
            result = self.poll()[0].admissions[0]
        self.assertEqual(result.decision.reason, "configuration_review_required")
        self.assertEqual(len(self.store.load(KEY).jobs), 1)

    def test_projects_and_issue_mr_iid_histories_are_isolated(self):
        self.api.add(project=2, notes=[discussion(note(1, "Project two", project=2))])
        self.api.add(kind="issues", notes=[discussion(note(1, "Issue-specific request"))])
        batches = self.poll(config=replace(CONFIG, projects=(1, 2)))
        self.assertEqual([b.project for b in batches], [1, 2])
        other_key = replace(KEY, project=2)
        self.assertNotIn("Project two", self.store.load(KEY).messages[0].body)
        self.assertIn("Project two", self.store.load(other_key).messages[0].body)
        self.assertNotEqual(self.store.load(KEY).jobs[0].id, self.store.load(other_key).jobs[0].id)

    def test_missing_pagination_header_never_yields_a_complete_snapshot(self):
        self.api.hook = lambda path, params, count: (
            ReadResponse(200, b"[]", {}) if path.endswith("/discussions") else None)
        with self.assertRaises(CollectionError) as raised:
            self.poll()
        self.assertEqual(raised.exception.code, ReadCode.INCOMPLETE)
        self.assert_no_cursor()
        self.assertEqual(sorted(p.name for p in self.root.iterdir()), [".lock"])

    def test_skipped_cyclic_and_premature_end_pages_fail_closed(self):
        for next_page in ("1", "3", "https://evil.example/token"):
            self.api.hook = lambda path, params, count: (
                ReadResponse(200, b"[]", {"X-Page": "1", "X-Per-Page": "2",
                                         "X-Next-Page": next_page})
                if path == "/projects/1/issues" else None)
            with self.subTest(next_page=next_page), self.assertRaises(CollectionError):
                self.poll()
        self.assert_no_cursor()

    def test_changing_response_between_full_passes_does_not_persist_or_advance(self):
        passes = 0
        def change(path, params, count):
            nonlocal passes
            if path == "/projects/1/issues":
                passes += 1
                if passes == 2:
                    self.api.discussions[1, "merge_requests", 42].append(discussion(note(2)))
        self.api.hook = change
        with self.assertRaises(CollectionError) as raised:
            self.poll()
        self.assertEqual(raised.exception.code, ReadCode.CHANGED)
        self.assert_no_cursor()
        self.assertEqual(sorted(p.name for p in self.root.iterdir()), [".lock"])

    def test_failed_access_timeout_and_rate_limit_leave_existing_cursor_unchanged(self):
        self.poll()
        before = self.store.cursor(INSTANCE, 1)
        for status, code in ((401, ReadCode.AUTHENTICATION), (403, ReadCode.FORBIDDEN),
                             (404, ReadCode.NOT_FOUND), (429, ReadCode.RATE_LIMIT),
                             (302, ReadCode.REDIRECT), (500, ReadCode.TRANSPORT)):
            self.api.hook = lambda *args: ReadResponse(status, b"FAKE_PRIVATE_TOKEN", {})
            with self.subTest(status=status), self.assertRaises(CollectionError) as raised:
                self.poll(now=NOW + timedelta(minutes=1))
            self.assertEqual(raised.exception.code, code)
            self.assertNotIn(CONFIG.token, str(raised.exception))
            self.assertEqual(self.store.cursor(INSTANCE, 1), before)
        def timeout(*args):
            raise TimeoutError("FAKE_PRIVATE_TOKEN")
        self.api.hook = timeout
        with self.assertRaises(CollectionError) as raised:
            self.poll()
        self.assertEqual(raised.exception.code, ReadCode.TIMEOUT)
        self.assertNotIn(CONFIG.token, str(raised.exception))

    def test_cancel_after_first_job_is_durable_but_cursor_does_not_advance(self):
        self.api.add(iid=43)
        cancelled = False
        original = self.store.schedule
        def schedule(*args, **kwargs):
            nonlocal cancelled
            job = original(*args, **kwargs)
            cancelled = True
            return job
        self.reader.cancelled = lambda: cancelled
        with patch.object(self.store, "schedule", side_effect=schedule):
            with self.assertRaises(CollectionError) as raised:
                self.poll()
        self.assertEqual(raised.exception.code, ReadCode.CANCELLED)
        first = self.store.load(KEY).jobs[0].id
        self.assert_no_cursor()
        self.reopen()
        self.reader.cancelled = lambda: False
        self.poll()
        self.assertEqual(len(self.store.load(KEY).jobs), 1)
        self.assertEqual(self.store.load(KEY).jobs[0].id, first)
        self.assertEqual(len(self.store.load(replace(KEY, iid=43)).jobs), 1)

    def test_cursor_write_failure_keeps_jobs_and_restart_deduplicates(self):
        import os
        real_replace = os.replace
        def fail_cursor(src, dst, **kwargs):
            if dst == "cursor.toml":
                raise OSError("Synthetic cursor write error")
            return real_replace(src, dst, **kwargs)
        with patch("gitlab_store.os.replace", side_effect=fail_cursor):
            with self.assertRaises(StoreError):
                self.poll()
        self.reopen()
        self.assert_no_cursor()
        old_id = self.store.load(KEY).jobs[0].id
        result = self.poll()[0].admissions[0]
        self.assertEqual(result.job_id, old_id)
        self.assertEqual(len(self.store.load(KEY).messages), 1)

    def test_cursor_cannot_be_written_before_snapshot_persistence(self):
        with patch.object(self.store, "record_input", side_effect=StoreError("Synthetic I/O")):
            with self.assertRaises(StoreError):
                self.poll()
        self.assert_no_cursor()
        self.assertEqual(self.store.load(KEY).jobs, ())

    def test_duplicate_items_and_changed_total_do_not_silently_skip_pages(self):
        self.api.add(iid=43)
        self.api.add(iid=44)
        original_get = self.api.get
        self.api.hook = None
        def duplicate(path, params, **kwargs):
            response = original_get(path, params, **kwargs)
            if path == "/projects/1/merge_requests" and params["page"] == 2:
                rows = [self.api.resources[1, "merge_requests", 42]]
                return replace(response, body=json.dumps(rows).encode())
            return response
        with patch.object(self.api, "get", side_effect=duplicate):
            with self.assertRaises(CollectionError) as raised:
                self.poll()
        self.assertEqual(raised.exception.code, ReadCode.CHANGED)
        self.assert_no_cursor()

    def test_page_call_item_and_snapshot_limits_are_explicit(self):
        for changed in ({"max_calls": 1}, {"max_snapshot_bytes": 10},
                        {"max_response_bytes": 10}):
            self.reader.limits = replace(LIMITS, **changed)
            with self.subTest(limits=changed), self.assertRaises(CollectionError) as raised:
                self.poll()
            self.assertEqual(raised.exception.code, ReadCode.LIMIT)
        self.api.discussions[1, "merge_requests", 42] += [
            discussion(note(2)), discussion(note(3)),
        ]
        for changed in ({"max_pages": 1}, {"max_items": 1}):
            self.reader.limits = replace(LIMITS, **changed)
            with self.subTest(limits=changed), self.assertRaises(CollectionError) as raised:
                self.poll()
            self.assertEqual(raised.exception.code, ReadCode.LIMIT)
        self.assert_no_cursor()

    def test_cancellation_during_collection_leaves_no_partial_admission(self):
        self.reader.cancelled = lambda: len(self.api.calls) > 2
        with self.assertRaises(CollectionError) as raised:
            self.poll()
        self.assertEqual(raised.exception.code, ReadCode.CANCELLED)
        self.assert_no_cursor()
        self.assertEqual(sorted(p.name for p in self.root.iterdir()), [".lock"])

    def test_wrong_project_missing_refs_and_invalid_json_cannot_route_or_schedule(self):
        resource = self.api.resources[1, "merge_requests", 42]
        original = json.loads(json.dumps(resource))
        resource["project_id"] = 2
        with self.assertRaises(CollectionError):
            self.poll()
        resource.update(original)
        resource["diff_refs"] = {}
        with self.assertRaises(CollectionError) as raised:
            self.poll()
        self.assertEqual(raised.exception.code, ReadCode.INCOMPLETE)
        resource.update(original)
        self.api.hook = lambda *args: ReadResponse(200, b'{"id":1,"id":2}', {})
        with self.assertRaises(CollectionError) as raised:
            self.poll()
        self.assertEqual(raised.exception.code, ReadCode.INVALID)
        self.assert_no_cursor()

    def test_unbounded_or_zero_limits_are_not_silently_accepted(self):
        for changed in ({"per_page": 101}, {"max_pages": 0}, {"max_items": True}):
            with self.assertRaises(CollectionError):
                replace(LIMITS, **changed)
        for changed in ({"seconds": 0}, {"turns": True}, {"commands": -1}):
            with self.assertRaises(StoreError):
                replace(JOBS, **changed)

    def test_snapshot_reference_must_exist_before_scheduling_bound_job(self):
        from gitlab_policy import Decision
        self.store.create(KEY)
        with self.assertRaises(StoreError):
            self.store.schedule(KEY, Decision(Action.AUDIT, "test", "synthetic"),
                                revision=SHA, prompt_version="v1/double", identity=IDENTITY,
                                expires_at=NOW + timedelta(seconds=10), turn_limit=1,
                                command_limit=0, input_digest="f" * 64)
        self.assertEqual(self.store.load(KEY).jobs, ())

    def test_failed_job_is_visible_and_never_implicitly_retried(self):
        job_id = self.poll()[0].admissions[0].job_id
        self.store.abandon(KEY, job_id)
        result = self.poll()[0].admissions[0]
        self.assertEqual((result.decision.action, result.decision.reason, result.job_id),
                         (Action.DEFER, "terminal_job_not_retried", job_id))
        self.assertEqual(len(self.store.load(KEY).jobs), 1)

    def test_total_count_drift_and_truncated_final_page_are_not_complete(self):
        original_get = self.api.get
        self.api.add(iid=43)
        self.api.add(iid=44)
        for total in ("2", "4"):
            def changed(path, params, **kwargs):
                response = original_get(path, params, **kwargs)
                if path == "/projects/1/merge_requests" and params["page"] == 2:
                    return replace(response, headers={**response.headers, "X-Total": total})
                return response
            with patch.object(self.api, "get", side_effect=changed):
                with self.subTest(total=total), self.assertRaises(CollectionError) as raised:
                    self.poll()
                self.assertEqual(raised.exception.code, ReadCode.CHANGED)
        def truncated(path, params, **kwargs):
            response = original_get(path, params, **kwargs)
            if path == "/projects/1/merge_requests" and params["page"] == 2:
                return replace(response, body=b"[]")
            return response
        with patch.object(self.api, "get", side_effect=truncated):
            with self.assertRaises(CollectionError) as raised:
                self.poll()
        self.assertEqual(raised.exception.code, ReadCode.INCOMPLETE)
        self.assert_no_cursor()

    def test_detail_disappearance_is_not_treated_as_an_empty_thread(self):
        self.api.hook = lambda path, params, count: (
            ReadResponse(404, b"missing", {})
            if path == "/projects/1/merge_requests/42" else None)
        with self.assertRaises(CollectionError) as raised:
            self.poll()
        self.assertEqual(raised.exception.code, ReadCode.NOT_FOUND)
        self.assert_no_cursor()

    def test_full_page_can_be_terminal_without_an_extra_empty_page(self):
        self.api.discussions[1, "merge_requests", 42].append(discussion(note(2)))
        self.poll()
        calls = [params for path, params, _, _ in self.api.calls if path.endswith("/discussions")]
        self.assertEqual([p["page"] for p in calls], [1, 1])

    def test_expired_pass_stops_before_transport_without_negative_timeout(self):
        readings = iter((0, 0, 30))
        self.reader.monotonic = lambda: next(readings)
        with self.assertRaises(CollectionError) as raised:
            self.poll()
        self.assertEqual(raised.exception.code, ReadCode.TIMEOUT)
        self.assertEqual(self.api.calls, [])
        self.assert_no_cursor()

    def test_cancellation_between_snapshot_and_job_reuses_snapshot_on_next_pass(self):
        original = self.store.record_input
        def interrupted(*args, **kwargs):
            original(*args, **kwargs)
            raise KeyboardInterrupt
        with patch.object(self.store, "record_input", side_effect=interrupted):
            with self.assertRaises(KeyboardInterrupt):
                self.poll()
        self.assert_no_cursor()
        self.reopen()
        self.poll()
        record = self.store.load(KEY)
        self.assertEqual((len(record.messages), len(record.jobs)), (1, 1))
