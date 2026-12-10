"""Daemon intégré sur données synthétiques : jamais de service ou d'inférence réels."""

from contextlib import redirect_stderr, redirect_stdout
from dataclasses import replace
from decimal import Decimal
import fcntl
import hashlib
import io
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
from urllib.parse import urlsplit

from support_e3 import APP
from daemon_fixtures import (
    Clock, DaemonHTTP, INSTANCE, SyntheticRepository, git, issue_final, key, ledger_state,
    read_database, read_lines, reservations, reserved_total, review_final, scope_registry,
    settings, write_config,
)
from gitlab_collect import GitLabReader, ReadResponse
from gitlab_daemon import serve_daemon
from gitlab_daemon_config import load_daemon_config
from gitlab_policy import Action, Kind, decide, render_comment
from gitlab_queue import DB_NAME, LOCK_NAME, SQLiteQueue
from gitlab_queue_types import Enqueue, work_for
from gitlab_review import load_review_prompt
from gitlab_store import JobStatus, Message, StoreBusy, StoreError
from test_gitlab_poll import discussion, note


class DaemonTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(dir="/tmp/opencode")
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        registry = scope_registry(self.root)
        registry.start()
        self.addCleanup(registry.stop)
        self.http = DaemonHTTP()
        self.clock = Clock()
        self.settings = settings(self.root)
        self.scope_initialized = False
        self.repository = None
        self.events = []
        # Toute régression qui oublie l'injection échoue avant une vraie socket.
        self.network_guard = patch(
            "gitlab_live.HTTPS.request", side_effect=AssertionError("Real HTTP forbidden"))
        self.network_guard.start()
        self.addCleanup(self.network_guard.stop)

    def prepare_repository(self):
        self.repository = SyntheticRepository(self.root)
        self.repository.attach(self.http)
        return self.repository

    def initialize_scope_once(self):
        if not self.scope_initialized:
            SQLiteQueue.initialize_new_scope(self.settings)
            self.scope_initialized = True

    def serve(self, cycles=1, **options):
        self.initialize_scope_once()
        arguments = dict(
            http=self.http, clock=self.clock, wait=self.clock.wait, max_cycles=cycles,
            cancelled=lambda: self.clock.stopped,
            on_cycle=lambda number, event: self.events.append((number, event)),
        )
        if self.repository is not None:
            arguments["fetcher"] = self.repository.fetch
        arguments.update(options)
        return serve_daemon(self.settings, **arguments)

    def record(self, conversation=None):
        with SQLiteQueue(self.settings) as store:
            return store.load(conversation or key())

    def results(self, conversation=None):
        if conversation is None:
            paths = self.settings.output_dir.rglob("*.json")
        else:
            folder = self.settings.output_dir.joinpath(
                conversation.instance, str(conversation.project),
                conversation.kind.value, str(conversation.iid))
            paths = folder.glob("*.json")
        return [json.loads(path.read_text(encoding="utf-8")) for path in sorted(paths)]

    def assert_no_gitlab_writes(self):
        self.assertEqual(self.http.remote_writes, [])
        self.assertTrue(all(urlsplit(url).netloc == "openrouter.ai"
                            for _, url, _ in self.http.posts))

    def assert_unlocked(self):
        # Teste le verrou même lorsque le profil de la base est volontairement invalide.
        with (self.settings.data_dir / LOCK_NAME).open("rb") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)

    def test_all_projects_and_issue_mr_same_iid_have_distinct_durable_results(self):
        repo = self.prepare_repository()
        self.settings = replace(self.settings, gitlab=replace(self.settings.gitlab, projects=(1, 2)))
        for project in (1, 2):
            self.http.add(project=project)
            self.http.add(project=project, kind="merge_requests")
        self.assertEqual(self.serve(), "cycle_limit")
        results = self.results()
        self.assertEqual(len(results), 4)
        self.assertEqual(len({result["job_id"] for result in results}), 4)
        self.assertEqual(len(self.http.posts), 4)
        contexts = [json.loads(messages[1]["content"]) for messages in self.http.messages]
        self.assertEqual(
            {(context["snapshot"]["project"], context["snapshot"]["kind"]) for context in contexts},
            {(1, "issue"), (1, "mr_main"), (2, "issue"), (2, "mr_main")},
        )
        self.assertTrue(all(context["history"]["results"] == [] for context in contexts))
        for project in (1, 2):
            for kind in (Kind.ISSUE, Kind.MR_MAIN):
                conversation = key(project, kind)
                record = self.record(conversation)
                self.assertEqual(len(record.jobs), 1)
                job = record.jobs[0]
                self.assertEqual(job.status, JobStatus.PREPARED)
                self.assertIsNone(job.receipt)
                self.assertIsNone(job.intent)
                result, = self.results(conversation)
                self.assertEqual(result["job_id"], job.id)
                self.assertEqual(result["code"], "result_ready")
                self.assertEqual(result["publication"], "not_published")
                self.assertEqual(result["gitlab_writes"], 0)
                output = self.settings.output_dir.joinpath(
                    INSTANCE, str(project), kind.value, "42", job.id + ".md")
                self.assertTrue(output.is_file())
                self.assertEqual(output.stat().st_mode & 0o777, 0o600)
        self.assertEqual(len({path for path, _, _ in repo.fetches}), 2)
        self.assert_no_gitlab_writes()

    def test_first_pass_paginates_every_resource_and_note_without_timestamp_filter(self):
        self.prepare_repository()
        for iid in (42, 43, 44):
            self.http.add(iid=iid)
            self.http.add(iid=iid, kind="merge_requests")
        self.http.new_note(number=2)
        self.http.new_note(number=3)
        self.serve()
        self.assertEqual(len(self.results()), 6)
        for endpoint in ("issues", "merge_requests"):
            lists = [(path, params) for path, params, _, _ in self.http.gitlab.calls
                     if path == "/projects/1/" + endpoint]
            self.assertGreaterEqual(sum(params["page"] == 2 for _, params in lists), 2)
            self.assertTrue(all("updated_after" not in params for _, params in lists))
            self.assertTrue(all(params["state"] == "all" for _, params in lists))
        notes = [params["page"] for path, params, _, _ in self.http.gitlab.calls
                 if path == "/projects/1/issues/42/discussions"]
        self.assertIn(2, notes)
        for iid in (42, 43, 44):
            for kind in (Kind.ISSUE, Kind.MR_MAIN):
                self.assertEqual(self.record(key(kind=kind, iid=iid)).jobs[0].status,
                                 JobStatus.PREPARED)
        self.assert_no_gitlab_writes()

    def test_incomplete_pagination_never_advances_cursor_or_calls_model(self):
        self.http.add()
        self.http.get_hook = lambda path, params, count: (
            ReadResponse(200, b"[]", {}) if path.endswith("/discussions") else None)
        self.serve()
        with SQLiteQueue(self.settings) as store:
            self.assertIsNone(store.cursor(INSTANCE, 1))
        self.assertEqual(self.results(), [])
        self.assertEqual(self.http.posts, [])
        self.http.get_hook = None
        self.serve()
        self.assertEqual(len(self.http.posts), 1)
        self.assertEqual(len(self.record().jobs), 1)

    def test_incomplete_next_pass_preserves_existing_cursor_and_jobs(self):
        self.http.add()
        self.serve()
        previous = self.record()
        with SQLiteQueue(self.settings) as store:
            cursor = store.cursor(INSTANCE, 1)
        self.http.new_note()
        self.http.get_hook = lambda path, params, count: (
            ReadResponse(200, b"[]", {"X-Page": "1", "X-Per-Page": "2",
                                    "X-Next-Page": "3"})
            if path == "/projects/1/issues" else None)
        self.serve()
        self.assertEqual(self.record(), previous)
        with SQLiteQueue(self.settings) as store:
            self.assertEqual(store.cursor(INSTANCE, 1), cursor)
        self.assertEqual(len(self.http.posts), 1)

    def test_restart_does_not_repeat_first_pass_or_reset_budget(self):
        self.http.add()
        self.serve(cycles=3)
        previous = self.record()
        budget = ledger_state(self.settings.data_dir)
        outputs = self.results()
        self.serve(cycles=2)
        self.assertEqual(self.record(), previous)
        self.assertEqual(ledger_state(self.settings.data_dir), budget)
        self.assertEqual(self.results(), outputs)
        self.assertEqual(len(self.http.posts), 1)
        self.assertEqual(sum(self.clock.waits), 90)
        self.assertTrue(all(0 < seconds <= 0.25 for seconds in self.clock.waits))
        self.assert_unlocked()

    def test_new_issue_note_after_restart_retains_previous_job_and_reservations(self):
        self.http.add()
        self.serve()
        old = self.record().jobs[0]
        reserved = reservations(self.settings.data_dir)
        self.http.new_note()
        self.serve()
        jobs = self.record().jobs
        self.assertEqual(jobs[0], old)
        self.assertEqual(len(jobs), 2)
        self.assertEqual(jobs[1].action, Action.ANALYZE)
        self.assertEqual(jobs[1].status, JobStatus.PREPARED)
        self.assertEqual(len(self.http.posts), 2)
        self.assertEqual(reservations(self.settings.data_dir)[:len(reserved)], reserved)
        self.assertEqual(len(self.results()), 2)

    def test_issue_mention_replies_to_the_trigger_and_processes_the_next_ticket(self):
        issue = self.http.add()
        self.serve()
        prior, = self.record().jobs
        mention = "@support_bot peux-tu préciser le délai ?"
        self.http.new_note(number=2, body=mention)
        signed = render_comment("Dernière note, déjà signée.", self.settings.gitlab.identity)
        self.http.new_note(number=3, body=signed)
        self.http.add(iid=43)

        with patch("gitlab_jobs.Checkout", side_effect=AssertionError("Unexpected checkout")):
            self.assertEqual(self.serve(cycles=2), "cycle_limit")
            self.assertEqual(self.serve(), "cycle_limit")
        self.assertEqual(len(self.http.posts), 3)
        context = json.loads(self.http.messages[1][1]["content"])
        version = "2:" + hashlib.sha256(mention.encode()).hexdigest()
        trigger = {"id": 2, "version": version}
        self.assertEqual(context["trigger_note"], trigger)
        self.assertEqual(context["action"], "reply")
        self.assertEqual(context["snapshot"]["title"], issue["title"])
        self.assertEqual(context["snapshot"]["description"], issue["description"])
        self.assertEqual([d["notes"][0]["body"] for d in context["snapshot"]["discussions"]][1:],
                         [mention, signed])
        self.assertEqual(context["tools"], [])
        self.assertNotIn("history", context)
        self.assertNotIn("explicit_criteria", context)
        self.assertNotIn(prior.id, json.dumps(context))
        old, job = self.record().jobs
        self.assertEqual(old, prior)
        self.assertEqual((job.action, job.status, job.commands),
                         (Action.REPLY, JobStatus.PREPARED, 0))
        self.assertEqual(job.keys, ("note:" + version,))
        self.assertIn("note:" + version, self.record().history.handled)
        result, = [result for result in self.results(key()) if result["action"] == "reply"]
        self.assertEqual(result["trigger_note"], trigger)
        self.assertEqual(result["code"], "result_ready")
        self.assertIn(version, result["body"])
        self.assertTrue(any(p.read_text() == result["body"] for p in
                            self.settings.output_dir.rglob(job.id + ".md")))
        following, = self.record(key(iid=43)).jobs
        self.assertEqual((following.action, following.status), (Action.ANALYZE, JobStatus.PREPARED))
        self.assert_no_gitlab_writes()

    def test_old_issue_reply_is_deferred_without_replay_or_export(self):
        for iid in (42, 43):
            self.http.add(iid=iid)
        self.serve()
        for iid in (42, 43):
            self.http.new_note(iid=iid, body="@support_bot peux-tu préciser ?")
        reader = GitLabReader(self.http.gitlab, self.settings.read_limits)
        conversations = reader.collect_project(INSTANCE, 1)
        with SQLiteQueue(self.settings) as store:
            for conversation in conversations:
                with store.transaction():
                    store.record_snapshot(conversation)
                    decision = decide(conversation.policy_snapshot, self.settings.gitlab.identity,
                                      store.load(conversation.key).history)
                    self.assertIs(decision.action, Action.REPLY)
                    keys = tuple(sorted(decision.completed_keys))
                    entry = Enqueue(work_for(conversation.key.kind, decision.action,
                                             conversation.refs, keys), decision.trigger, keys)
                    job = store.schedule(conversation, entry, load_review_prompt(Action.REPLY).version)
                if conversation.key.iid == 43:
                    store.start(conversation.key, job.id, output_limit=1,
                                profile=Message(f"runtime:{job.id}:profile", "user", "{}"))
            store.recover()
            previous = {conversation.key: store.load(conversation.key) for conversation in conversations}
            self.assertEqual(previous[key(iid=42)].jobs[-1].status, JobStatus.PENDING)
            self.assertEqual(previous[key(iid=43)].jobs[-1].status, JobStatus.INTERRUPTED)

        reserved = reservations(self.settings.data_dir)
        self.http.add(iid=44)
        with self.assertLogs("gitlab_daemon", "WARNING") as logs:
            self.assertEqual(self.serve(), "cycle_limit")
        self.assertEqual(len(logs.output), 2)
        for conversation, record in previous.items():
            self.assertIn(f"IID {conversation.iid}", "\n".join(logs.output))
            self.assertEqual(self.record(conversation), record)
            self.assertEqual([r["action"] for r in self.results(conversation)], ["analyze"])
        self.assertIn("version du prompt incompatible", "\n".join(logs.output))
        self.assertEqual(self.events[-1][1]["blocked"], 2)
        self.assertEqual(len(self.http.posts), 3)
        self.assertEqual(self.record(key(iid=44)).jobs[0].status, JobStatus.PREPARED)
        self.assertEqual(reservations(self.settings.data_dir)[:len(reserved)], reserved)
        self.assert_no_gitlab_writes()

    def test_changed_issue_mention_during_generation_makes_reply_obsolete(self):
        entry = note(1, "@support_bot peux-tu préciser ?")
        self.http.add(notes=[discussion(entry)])
        self.http.post_hook = lambda *_: entry.update(body="@support_bot question modifiée.")
        self.serve()
        record = self.record()
        self.assertEqual(record.jobs[0].status, JobStatus.OBSOLETE)
        self.assertFalse(record.history.handled)
        result, = self.results(key())
        self.assertEqual((result["action"], result["code"], result["body"]),
                         ("reply", "obsolete_input", None))
        self.assertEqual(len(self.http.posts), 1)
        self.assert_no_gitlab_writes()

    def test_issue_reply_partial_refused_or_invalid_is_not_prepared_or_replayed(self):
        responses = (
            (42, "partial", dict(issue_final(Action.REPLY), status="partial")),
            (43, "refused", dict(issue_final(Action.REPLY), status="refused")),
            (44, "invalid_response", read_lines()),  # Le parcours n'offre aucun outil.
        )
        for iid, _, response in responses:
            self.http.add(iid=iid, notes=[discussion(note(1, "@support_bot une précision ?"))])
            self.http.script.append(response)
        self.serve(cycles=2)
        self.serve()
        for iid, code, _ in responses:
            with self.subTest(iid=iid):
                record = self.record(key(iid=iid))
                job, = record.jobs
                self.assertEqual((job.action, job.status, job.commands),
                                 (Action.REPLY, JobStatus.FAILED, 0))
                self.assertFalse(record.history.handled)
                result, = self.results(key(iid=iid))
                self.assertEqual(result["code"], code)
                self.assertEqual(result["sources"], [])
        self.assertEqual(len(self.http.posts), len(responses))
        self.assert_no_gitlab_writes()

    def test_mr_new_note_is_reply_but_new_head_requires_a_new_audit(self):
        repo = self.prepare_repository()
        resource = self.http.add(kind="merge_requests")
        conversation = key(kind=Kind.MR_MAIN)
        self.serve()
        original = self.record(conversation).jobs[0]
        self.http.new_note(kind="merge_requests")
        self.serve()
        jobs = self.record(conversation).jobs
        self.assertEqual([job.action for job in jobs], [Action.AUDIT, Action.REPLY])
        self.assertEqual(jobs[0], original)
        resource["sha"] = repo.base
        resource["diff_refs"]["head_sha"] = repo.base
        self.serve()
        jobs = self.record(conversation).jobs
        self.assertEqual([job.action for job in jobs], [Action.AUDIT, Action.REPLY, Action.AUDIT])
        self.assertEqual([job.status for job in jobs], [JobStatus.PREPARED] * 3)
        self.assertEqual(len(self.http.posts), 3)
        self.assert_no_gitlab_writes()

    def test_signed_last_and_closed_items_are_discovered_without_inference(self):
        self.prepare_repository()
        self.http.add(state="closed")
        self.http.add(iid=43, notes=[])
        self.http.add(kind="merge_requests", state="merged")
        self.http.add(kind="merge_requests", iid=43, notes=[])
        # La signature demeure une convention, pas une authentification.
        self.http.gitlab.discussions[1, "merge_requests", 43] = [
            discussion(note(9, render_comment("Réponse précédente.", self.settings.gitlab.identity)))]
        self.serve()
        self.assertEqual(self.http.posts, [])
        self.assertEqual(self.results(), [])
        for conversation in (key(), key(iid=43), key(kind=Kind.MR_MAIN),
                             key(kind=Kind.MR_MAIN, iid=43)):
            self.assertEqual(self.record(conversation).jobs, ())

    def test_mr_reads_cited_lines_and_retains_detached_checkout_without_execution(self):
        repo = self.prepare_repository()
        self.http.add(kind="merge_requests")
        self.http.script = [read_lines(), review_final([repo.finding()])]
        with patch("gitlab_checkout.subprocess.Popen", wraps=subprocess.Popen) as processes:
            self.serve()
        self.assertTrue(processes.call_args_list)
        for invocation in processes.call_args_list:
            self.assertEqual(Path(invocation.args[0][0]).name, "git")
            self.assertFalse(invocation.kwargs.get("shell", False))
        context = json.loads(self.http.messages[0][1]["content"])
        self.assertEqual(context["tools"], ["list_files", "search", "read_lines", "compare"])
        result, = self.results(key(kind=Kind.MR_MAIN))
        self.assertEqual(result["code"], "result_ready")
        self.assertEqual(result["tests"], "not_executed")
        self.assertEqual(len(result["sources"]), 1)
        self.assertIn(repo.head + "/rules.py#L2-2", result["body"])
        checkout = self.settings.checkout_dir / result["job_id"]
        self.assertEqual(git(checkout, "rev-parse", "HEAD"), repo.head)
        self.assertEqual((checkout / ".git/HEAD").read_text().strip(), repo.head)
        self.assertTrue((checkout / "DO_NOT_EXECUTE.py").is_file())
        sent = "\n".join(body.decode() for _, _, body in self.http.posts)
        self.assertNotIn("DO_NOT_SEND_THIS", sent)
        self.assertNotIn(self.settings.api_key, sent)
        self.assertNotIn(self.settings.gitlab.token, sent)
        self.assertEqual(len(self.http.posts), 2)
        self.assert_no_gitlab_writes()

    def test_mr_rejects_unregistered_tool_without_dispatch(self):
        self.prepare_repository()
        self.http.add(kind="merge_requests")
        self.http.script = [{"type": "tool", "name": "run_tests", "arguments": {}}]
        with patch("gitlab_checkout.Checkout.call", side_effect=AssertionError("Tool dispatched")) as dispatch:
            self.serve()
        dispatch.assert_not_called()
        conversation = key(kind=Kind.MR_MAIN)
        result, = self.results(conversation)
        job, = self.record(conversation).jobs
        self.assertEqual(result["code"], "tool_not_allowed")
        self.assertEqual(result["tests"], "not_executed")
        self.assertEqual(job.commands, 0)
        self.assertEqual(len(self.http.posts), 1)
        self.assert_no_gitlab_writes()

    def test_changed_mr_refs_during_generation_never_yield_a_prepared_report(self):
        repo = self.prepare_repository()
        resource = self.http.add(kind="merge_requests")
        self.http.post_hook = lambda request, count: resource["diff_refs"].update(
            base_sha=repo.head)  # Même head ; la base reste partie de l'identité d'entrée.
        self.serve()
        job, = self.record(key(kind=Kind.MR_MAIN)).jobs
        self.assertEqual(job.status, JobStatus.OBSOLETE)
        result, = self.results(key(kind=Kind.MR_MAIN))
        self.assertEqual(result["code"], "obsolete_input")
        self.assertIsNone(result["body"])
        self.assertEqual(len(self.http.posts), 1)
        self.assert_no_gitlab_writes()

    def test_reservation_is_durable_in_shared_ledger_before_every_post(self):
        self.settings = replace(self.settings, gitlab=replace(self.settings.gitlab, projects=(1, 2)))
        self.http.add(project=1)
        self.http.add(project=2)
        observed = []

        def check_reservation(request, count):
            entries = reservations(self.settings.data_dir)
            self.assertEqual(len(entries), count)
            self.assertGreater(reserved_total(self.settings.data_dir), 0)
            self.assertLessEqual(reserved_total(self.settings.data_dir), Decimal("1"))
            self.assertEqual(len({(entry.job_id, entry.turn) for entry in entries}), count)
            observed.append(entries)

        self.http.post_hook = check_reservation
        self.serve()
        self.assertEqual(len(observed), 2)
        self.assertEqual(observed[1][:1], observed[0])
        self.assertEqual({entry.project for entry in observed[-1]}, {1, 2})
        self.assert_no_gitlab_writes()

    def test_cumulative_budget_is_shared_by_other_conversations_and_survives_restart(self):
        # Plusieurs conversations et redémarrages partagent le même plafond ;
        # l'épuisement porte sur les réservations, pas seulement les coûts reçus.
        self.settings = replace(self.settings, ceiling="0.006")
        self.http.add()
        self.serve()
        self.assertEqual(len(self.http.posts), 1)
        spent = reserved_total(self.settings.data_dir)
        self.assertGreater(spent, Decimal(self.http.cost))
        first = self.record().jobs[0]
        reason = None
        for iid in range(43, 49):
            previous = reservations(self.settings.data_dir)
            self.http.add(iid=iid)
            reason = self.serve()
            current = reservations(self.settings.data_dir)
            self.assertEqual(current[:len(previous)], previous)
            self.assertEqual(self.record().jobs[0], first)
            self.assertLessEqual(reserved_total(self.settings.data_dir),
                                 Decimal(self.settings.ceiling))
            if reason == "budget_exhausted":
                break
        self.assertEqual(reason, "budget_exhausted")
        posts = len(self.http.posts)
        self.assertGreater(posts, 1)
        spent = reserved_total(self.settings.data_dir)
        self.assertTrue(any(result["code"] == "budget_exhausted" for result in self.results()))
        self.serve()
        self.assertEqual(len(self.http.posts), posts)
        self.assertEqual(reserved_total(self.settings.data_dir), spent)
        self.assertLessEqual(spent, Decimal(self.settings.ceiling))

    def test_timeout_keeps_financial_reservation_without_implicit_retry(self):
        self.http.add()
        self.http.script = [TimeoutError("FICTITIOUS_PRIVATE_DIAGNOSTIC")]
        self.serve()
        old = self.record()
        budget = ledger_state(self.settings.data_dir)
        self.assertEqual(len(self.http.posts), 1)
        self.assertGreater(reserved_total(self.settings.data_dir), 0)
        self.serve()
        self.assertEqual(self.record(), old)
        self.assertEqual(ledger_state(self.settings.data_dir), budget)
        self.assertEqual(len(self.http.posts), 1)
        self.assertNotIn("FICTITIOUS_PRIVATE_DIAGNOSTIC", json.dumps(self.events))

    def test_cancelled_inference_retains_reservation_and_is_not_replayed_on_restart(self):
        self.http.add()
        self.http.post_hook = lambda request, count: setattr(self.clock, "stopped", True)
        self.assertEqual(self.serve(cycles=3), "cancelled")
        old = self.record().jobs[0]
        self.assertEqual(old.status, JobStatus.INTERRUPTED)
        self.assertEqual(old.turns, 1)
        spent = reserved_total(self.settings.data_dir)
        self.assertGreater(spent, 0)
        self.clock.stopped = False
        self.http.post_hook = None
        self.serve()
        self.assertEqual(self.record().jobs[0], old)
        self.assertEqual(reserved_total(self.settings.data_dir), spent)
        self.assertEqual(len(self.http.posts), 1)
        self.assert_unlocked()

    def test_changed_financial_profile_cannot_reset_existing_shared_ledger(self):
        self.http.add()
        self.serve()
        ledger = ledger_state(self.settings.data_dir)
        original = self.settings
        calls = self.http.calls.copy()
        for changes, diagnostic in (
            ({"api_key": "OTHER_FAKE_TOKEN"}, "État non rattaché au périmètre"),
            ({"model": "test/other"}, "Profil financier SQLite"),
            ({"ceiling": "0.9"}, "Profil financier SQLite"),
            ({"language": "en"}, "Profil financier SQLite"),
            ({"gitlab": replace(original.gitlab, projects=(1, 2))}, "Repère de périmètre absent"),
        ):
            with self.subTest(changes=changes):
                self.settings = replace(original, **changes)
                self.http.add(iid=43)
                with self.assertRaisesRegex(StoreError, diagnostic):
                    self.serve()
                self.assertEqual(self.http.calls, calls)
                self.assertEqual(ledger_state(original.data_dir), ledger)
                self.assert_unlocked()
        self.settings = original

    def test_missing_financial_profile_does_not_create_a_fresh_budget(self):
        self.http.add()
        self.serve()
        with SQLiteQueue(self.settings) as store, store.transaction():
            self.assertEqual(store._query("DELETE FROM budget_profile WHERE id = 1").rowcount, 1)
        with read_database(self.settings.data_dir) as db:
            before = tuple(db.iterdump())
        calls = self.http.calls.copy()
        with self.assertRaisesRegex(StoreError, "Profil financier SQLite absent"):
            self.serve()
        self.assertEqual(self.http.calls, calls)
        with read_database(self.settings.data_dir) as db:
            self.assertEqual(tuple(db.iterdump()), before)
        self.assert_unlocked()

    def test_budget_insert_failure_rolls_back_turn_and_releases_queue(self):
        self.http.add()
        original = SQLiteQueue.reserve_inference

        def fail_budget(store, *args, **kwargs):
            store._query("""CREATE TEMP TRIGGER fail_reservation
                            BEFORE INSERT ON budget_reservations BEGIN
                                SELECT RAISE(ABORT, 'Synthetic reservation failure');
                            END""")
            return original(store, *args, **kwargs)

        with patch.object(SQLiteQueue, "reserve_inference", new=fail_budget), \
                self.assertRaisesRegex(StoreError, "écriture SQLite échouée"):
            self.serve()
        self.assertEqual(self.http.posts, [])
        self.assertEqual(reservations(self.settings.data_dir), [])
        job, = self.record().jobs
        self.assertEqual((job.status, job.turns, job.runtime.output_reserved),
                         (JobStatus.RUNNING, 0, 0))
        self.assert_unlocked()

    def test_failed_local_export_recovers_durable_result_without_another_post(self):
        self.http.add()
        self.check_failed_local_export_recovers(Action.ANALYZE)

    def test_failed_local_export_recovers_durable_reply_without_another_post(self):
        self.http.add(notes=[discussion(note(1, "@support_bot une précision ?"))])
        self.check_failed_local_export_recovers(Action.REPLY)

    def check_failed_local_export_recovers(self, action):
        self.initialize_scope_once()
        original = os.link
        failures = []

        def fail_output(source, destination, *args, **kwargs):
            destination = Path(destination)
            directory_fd = kwargs.get("dst_dir_fd")
            if directory_fd is not None:
                destination = Path(os.readlink(f"/proc/self/fd/{directory_fd}")) / destination
            if destination.is_relative_to(self.settings.output_dir):
                failures.append(destination)
                raise OSError("Synthetic output disk failure")
            return original(source, destination, *args, **kwargs)

        with patch("os.link", side_effect=fail_output), \
                self.assertRaisesRegex(OSError, "Synthetic output disk failure"):
            self.serve()
        self.assertTrue(failures)
        self.assertEqual(len(self.http.posts), 1)
        job, = self.record().jobs
        self.assertEqual(job.action, action)
        self.assertEqual(job.status, JobStatus.READY)
        self.assertFalse(self.record().history.handled)
        reserved = reserved_total(self.settings.data_dir)
        self.serve()
        self.assertEqual(len(self.http.posts), 1)
        self.assertEqual(reserved_total(self.settings.data_dir), reserved)
        result, = self.results()
        self.assertEqual(result["job_id"], job.id)
        if action is Action.REPLY:
            self.assertEqual(result["trigger_note"]["id"], 1)
        self.assertEqual(self.record().jobs[0].status, JobStatus.PREPARED)
        self.assertEqual(self.record().history.handled, frozenset(job.keys))
        self.assert_unlocked()

    def test_authentication_stops_without_wait_or_sensitive_diagnostics(self):
        self.http.get_hook = lambda *args: ReadResponse(
            401, b"FICTITIOUS_PRIVATE_DIAGNOSTIC", {})
        reason = self.serve(cycles=3)
        self.assertIn("authentication", reason)
        self.assertEqual(self.clock.waits, [])
        self.assertEqual(self.http.posts, [])
        self.assertNotIn("FICTITIOUS_PRIVATE_DIAGNOSTIC", json.dumps(self.events))
        self.assert_unlocked()

    def test_transient_backoff_caps_and_resets_after_successful_cycle(self):
        calls = []
        times = []
        failures = {0, 1, 2, 4}

        def on_cycle(number, event):
            calls.append(number)
            times.append(self.clock.value)
            self.events.append((number, event))

        def get(path, params, count):
            if len(calls) in failures:
                return ReadResponse(503, b"private diagnostic", {})

        self.http.get_hook = get
        self.assertEqual(self.serve(cycles=6, on_cycle=on_cycle), "cycle_limit")
        self.assertEqual(len(calls), 6)
        self.assertEqual(times, [0, 2, 6, 12, 42, 44])
        self.assertEqual(sum(self.clock.waits), 44)
        self.assertTrue(all(0 < seconds <= 0.25 for seconds in self.clock.waits))
        self.assertEqual(self.http.posts, [])
        self.assert_unlocked()

    def test_quota_delay_survives_restart_and_exceeds_backoff_cap(self):
        hits = []

        def get(path, params, count):
            hits.append(self.clock.value)
            if len(hits) == 1:
                return ReadResponse(429, b"private diagnostic", {"Retry-After": "75"})

        self.http.get_hook = get
        with patch("forge_quota.time.time", side_effect=lambda: 1_800_000_000 + self.clock.value):
            with self.assertLogs("forge_quota", "WARNING") as logs:
                self.assertEqual(self.serve(), "cycle_limit")
            self.assertEqual(hits, [0])
            self.assertEqual(self.events[-1][1]["code"], "read:rate_limit")
            self.assertNotIn("private diagnostic", str(logs.output))
            self.assertEqual(self.serve(), "cycle_limit")
        self.assertEqual(hits[1], 75)
        self.assertEqual(self.http.posts, [])

    def test_invalid_quota_marker_refuses_network_before_collection(self):
        self.initialize_scope_once()
        marker = self.settings.data_dir / "forge-pause"
        marker.write_text("invalid\n", encoding="ascii")
        marker.chmod(0o600)
        with self.assertRaises(StoreError):
            self.serve()
        self.assertEqual(self.http.calls, [])

    def test_explicitly_exhausted_quota_pauses_following_project(self):
        config = replace(self.settings, gitlab=replace(self.settings.gitlab, projects=(1, 2)))
        self.settings = config
        self.http.add(project=2)
        paths = []

        def get(path, params, count):
            paths.append(path)
            if len(paths) == 1:
                return ReadResponse(429, b"", {"RateLimit-Remaining": "0", "Retry-After": "75"})

        self.http.get_hook = get
        with patch("forge_quota.time.time", side_effect=lambda: 1_800_000_000 + self.clock.value):
            with self.assertLogs("forge_quota", "WARNING"):
                self.assertEqual(self.serve(), "cycle_limit")
            self.assertEqual(paths, ["/projects/1/issues"])
            self.assertEqual(self.http.posts, [])
            self.assertEqual(self.serve(), "cycle_limit")
        self.assertIn("/projects/2/issues", paths)
        self.assertEqual(self.clock.value, 75)
        self.assertEqual(len(self.http.posts), 1)

    def test_quota_in_recheck_does_not_confirm_or_replay_engaged_job(self):
        limited_at = []
        self.http.add()

        def get(path, params, count):
            if self.http.posts and not limited_at:
                limited_at.append(self.clock.value)
                return ReadResponse(429, b"", {"RateLimit-Reset": "1800000050"})

        self.http.get_hook = get
        with patch("forge_quota.time.time", side_effect=lambda: 1_800_000_000 + self.clock.value):
            with self.assertLogs("forge_quota", "WARNING"):
                self.assertEqual(self.serve(), "cycle_limit")
            reserved = reservations(self.settings.data_dir)
            job, = self.record().jobs
            self.assertEqual(job.status, JobStatus.INTERRUPTED)
            self.assertFalse(self.record().history.handled)
            result, = self.results(key())
            self.assertIsNone(result["body"])
            self.assertEqual(self.events[-1][1]["code"], "read:rate_limit")
            self.assertEqual(self.serve(), "cycle_limit")
        self.assertEqual(limited_at, [0])
        self.assertGreaterEqual(self.clock.value, 50)
        self.assertEqual(len(self.http.posts), 1)
        self.assertEqual(reservations(self.settings.data_dir), reserved)

    def test_cancellation_during_wait_holds_lock_then_closes_queue(self):
        def stop():
            with self.assertRaises(StoreBusy), SQLiteQueue(self.settings):
                pass
            self.clock.stopped = True

        self.clock.on_wait = stop
        self.assertEqual(self.serve(cycles=3), "cancelled")
        self.assertEqual(len(self.events), 1)
        self.assert_unlocked()

    def test_cancelled_before_start_never_contacts_any_remote(self):
        self.clock.stopped = True
        self.assertEqual(self.serve(cycles=3), "cancelled")
        self.assertEqual(self.http.calls, [])

    def test_cycle_callback_exception_releases_queue_without_discarding_results(self):
        self.http.add()

        def interrupted(number, event):
            raise RuntimeError("Synthetic observer failure")

        with self.assertRaisesRegex(RuntimeError, "Synthetic observer"):
            self.serve(cycles=2, on_cycle=interrupted)
        self.assertEqual(self.record().jobs[0].status, JobStatus.PREPARED)
        self.assertEqual(len(self.http.posts), 1)
        self.assert_unlocked()


class DaemonCLITests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(dir="/tmp/opencode")
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        registry = scope_registry(self.root)
        registry.start()
        self.addCleanup(registry.stop)
        self.config = write_config(self.root / "daemon.toml")

    def test_no_trial_or_test_only_flags_are_accepted(self):
        import gitlab_agent
        for arguments in (["--check-config"], ["--live-readonly"], ["--mr", "42"],
                          ["--max-cycles", "1"], ["--repository"], ["--init-new-scope"], ["--ini"]):
            with self.subTest(arguments=arguments), \
                    patch("gitlab_live.HTTPS.request", side_effect=AssertionError("HTTP forbidden")), \
                    redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as error:
                gitlab_agent.main(["--config", str(self.config), *arguments])
            self.assertEqual(error.exception.code, 2)

    def test_invalid_strict_configuration_is_rejected_before_http(self):
        import gitlab_agent
        original = self.config.read_text()
        changes = (
            original.replace("projects = [1]", "projects = []"),
            original.replace("projects = [1]", "projects = [1, 1]"),
            original.replace("projects = [1]", "projects = [true]"),
            original.replace("dedicated = true", "dedicated = false"),
            original.replace("synthetic = true", "synthetic = false"),
            original.replace('budget_usd = "1"', 'budget_usd = "1.01"'),
            original + '\n[unknown]\nvalue = "unexpected"\n',
        )
        for text in changes:
            self.config.write_text(text)
            output, errors = io.StringIO(), io.StringIO()
            with self.subTest(configuration=text), redirect_stdout(output), redirect_stderr(errors), \
                    patch("gitlab_live.HTTPS.request", side_effect=AssertionError("HTTP forbidden")):
                try:
                    code = gitlab_agent.main(["--config", str(self.config)])
                except SystemExit as error:
                    code = error.code
            self.assertEqual(code, 2)
            self.assertNotIn("FAKE_PRIVATE_TOKEN", output.getvalue() + errors.getvalue())
            self.assertNotIn("FAKE_OPENROUTER_TOKEN", output.getvalue() + errors.getvalue())
        self.assertFalse((self.root / "data").exists())

    def test_cli_requires_explicit_initialization_and_refuses_reinitialization(self):
        import gitlab_agent
        settings = load_daemon_config(self.config)
        args = ["--config", str(self.config)]
        # SystemExit échappe au traitement des erreurs de transport et arrête le test.
        with patch("gitlab_live.HTTPS.request", side_effect=SystemExit("HTTP forbidden")) as http, \
                redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
            self.assertEqual(gitlab_agent.main(args), 2)
            self.assertFalse(settings.data_dir.exists())
            with patch("gitlab_daemon.serve_daemon", side_effect=AssertionError("Daemon forbidden on init")):
                self.assertEqual(gitlab_agent.main([*args, "--init"]), 0)
            self.assertTrue((settings.data_dir / DB_NAME).is_file())
            with SQLiteQueue(settings) as store:
                self.assertEqual(store.keys(), ())
            self.assertEqual(gitlab_agent.main([*args, "--init"]), 2)
        http.assert_not_called()

    @unittest.skipUnless(os.name == "posix", "SIGTERM et verrou POSIX")
    def test_unique_cli_sigterm_cancels_injected_daemon_and_releases_queue(self):
        SQLiteQueue.initialize_new_scope(load_daemon_config(self.config))
        # Le programme enfant n'utilise que le HTTP mémoire. L'attente réelle est
        # celle du contrôleur de test, jamais un programme du dépôt audité.
        script = """
import json
from pathlib import Path
import sys
import time
sys.path[:0] = sys.argv[1:3]
from daemon_fixtures import DaemonHTTP, scope_registry
import gitlab_daemon
import gitlab_live
root = Path(sys.argv[3])
def forbidden(*args, **kwargs):
    raise AssertionError("Real HTTP forbidden")
gitlab_live.HTTPS.request = forbidden
original = gitlab_daemon.serve_daemon
http = DaemonHTTP()
def wait(seconds, *, cancelled):
    (root / "ready").write_text("waiting")
    end = time.monotonic() + seconds
    while not cancelled() and time.monotonic() < end:
        time.sleep(0.01)
def serve(settings, **kwargs):
    assert settings.data_dir == root / "data"
    assert settings.checkout_dir == root / "checkouts"
    assert settings.output_dir == root / "reports"
    reason = original(settings, http=http, wait=wait, **kwargs)
    (root / "reason.json").write_text(json.dumps({"reason": reason, "posts": len(http.posts)}))
    return reason
gitlab_daemon.serve_daemon = serve
from gitlab_agent import main
with scope_registry(root):
    raise SystemExit(main(["--config", str(root / "daemon.toml")]))
"""
        child = subprocess.Popen(
            [sys.executable, "-I", "-B", "-c", script, str(APP), str(APP / "test"), str(self.root)],
            cwd="/tmp/opencode", env={"HOME": str(self.root), "PATH": os.defpath},
            stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            text=True, start_new_session=True,
        )
        try:
            deadline = time.monotonic() + 10
            while not (self.root / "ready").exists() and child.poll() is None:
                if time.monotonic() >= deadline:
                    self.fail("Le daemon synthétique n'a pas atteint son attente bornée.")
                time.sleep(0.01)
            self.assertTrue((self.root / "ready").exists())
            os.kill(child.pid, signal.SIGTERM)
            output, errors = child.communicate(timeout=5)
            self.assertIn(child.returncode, (0, 2), errors)
            self.assertEqual(json.loads((self.root / "reason.json").read_text()),
                             {"reason": "cancelled", "posts": 0})
            for secret in ("FAKE_PRIVATE_TOKEN", "FAKE_OPENROUTER_TOKEN"):
                self.assertNotIn(secret, output + errors)
            with SQLiteQueue(load_daemon_config(self.config)) as store:
                self.assertEqual(store.keys(), ())
        finally:
            if child.poll() is None:
                os.killpg(child.pid, signal.SIGKILL)
            child.wait(timeout=3)
            child.stdout.close()
            child.stderr.close()


if __name__ == "__main__":
    unittest.main()
