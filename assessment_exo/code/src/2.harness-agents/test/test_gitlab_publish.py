"""Publications en mémoire ; aucune API distante ou clé réelle."""
from dataclasses import replace
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from support_e3 import APP
from gitlab_collect import GitLabReader
from gitlab_context import prepare_context
from gitlab_doubles import ScriptedProvider
from gitlab_poll import poll_once
from gitlab_publish import Publisher, PublicationLimits, NoteReceipt, NotePage, PublicationError
from gitlab_runtime import run_job, RunCode
from gitlab_policy import Action
from gitlab_store import Store, JobStatus, StoreError
from test_gitlab_context import Source, BOUNDS
from test_gitlab_poll import CONFIG, IDENTITY, JOBS, LIMITS, NOW, OfflineGitLab, discussion, note
from test_gitlab_runtime import MODEL, RUN, final


class Adapter(Source):
    author_id = 123
    username = IDENTITY.username

    def __init__(self, api):
        super().__init__(api)
        self.sent = []
        self.remote = []
        self.lose_response = False

    def post(self, key, body, **kwargs):
        self.sent.append((key, body))
        receipt = NoteReceipt(100 + len(self.sent), key, self.author_id, self.username, body)
        self.remote.append(receipt)
        if self.lose_response:
            raise TimeoutError("FAKE_PRIVATE_ERROR")
        return receipt

    def notes(self, key, *, page, per_page, **kwargs):
        rows = [r for r in self.remote if r.key == key]
        start = (page - 1) * per_page
        return NotePage(page, page + 1 if start + per_page < len(rows) else None,
                        len(rows), tuple(rows[start:start + per_page]))


class PublishTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(dir="/tmp/opencode")
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / "work"
        self.store = Store(self.path, now=lambda: NOW).__enter__()
        self.addCleanup(lambda: self.store.close())
        self.api = OfflineGitLab()
        self.api.add()
        self.adapter = Adapter(self.api)
        self.publisher = Publisher(CONFIG, self.adapter, PublicationLimits(8, 2, 32768, 5))
        a = poll_once(CONFIG, GitLabReader(self.api, LIMITS), self.store, JOBS,
                      now=lambda: NOW)[0].admissions[0]
        self.key, self.job_id = a.key, a.job_id
        context = prepare_context(self.store, self.key, self.job_id, self.adapter, BOUNDS)
        outcome = run_job(self.store, self.key, self.job_id,
                          ScriptedProvider([final(Action.AUDIT)], model=MODEL), RUN,
                          identity=IDENTITY, language="fr", prepared_context=context,
                          context_source=self.adapter)
        self.assertEqual(outcome.code, RunCode.READY)

    def job(self):
        return self.store.load(self.key).jobs[-1]

    def deliver(self, **kwargs):
        return self.publisher.deliver(self.store, self.key, self.job_id, **kwargs)

    def reopen(self):
        self.store.close()
        self.store = Store(self.path, now=lambda: NOW).__enter__()
        self.store.recover(self.key)

    def test_prepare_mode_never_writes_remote_or_promotes_to_publish(self):
        self.assertEqual(self.deliver().code, "prepared")
        self.assertEqual(self.adapter.sent, [])
        with self.assertRaises(PublicationError):
            self.deliver(publish=True)

    def test_intention_is_durable_before_post_and_signature_remains_final(self):
        original = self.adapter.post
        def inspect(key, body, **kwargs):
            job = self.job()
            self.assertEqual(job.status, JobStatus.PUBLISHING)
            self.assertEqual(job.intent.body, body)
            self.assertEqual(job.intent.author_id, 123)
            self.assertTrue(body.endswith(IDENTITY.signature))
            self.assertIn(f"<!-- icdc:{job.intent.correlation} -->", body)
            return original(key, body, **kwargs)
        with patch.object(self.adapter, "post", side_effect=inspect):
            result = self.deliver(publish=True)
        self.assertEqual((result.code, result.receipt), ("confirmed", 101))
        self.assertEqual(self.job().status, JobStatus.PUBLISHED)
        self.assertEqual(self.deliver(publish=True), result)
        self.assertEqual(len(self.adapter.sent), 1)

    def test_lost_response_reconciles_after_restart_without_repost(self):
        self.adapter.lose_response = True
        self.assertEqual(self.deliver(publish=True).code, "uncertain")
        self.assertEqual(self.job().status, JobStatus.UNCERTAIN)
        self.reopen()
        self.assertEqual(self.deliver(publish=True).code, "confirmed")
        self.assertEqual(len(self.adapter.sent), 1)

    def test_no_match_never_authorizes_replay(self):
        self.adapter.lose_response = True
        self.deliver(publish=True)
        self.adapter.remote.clear()
        for _ in range(2):
            self.assertEqual(self.deliver(publish=True).code, "not_found_uncertain")
        self.assertEqual(len(self.adapter.sent), 1)
        self.assertEqual(self.job().status, JobStatus.UNCERTAIN)

    def test_duplicate_exact_notes_are_ambiguous_not_confirmed(self):
        self.adapter.lose_response = True
        self.deliver(publish=True)
        self.adapter.remote.append(replace(self.adapter.remote[0], id=102))
        self.assertEqual(self.deliver(publish=True).code, "ambiguous")
        self.assertEqual(self.job().status, JobStatus.UNCERTAIN)

    def test_forged_author_or_edited_body_cannot_confirm(self):
        self.adapter.lose_response = True
        self.deliver(publish=True)
        original = self.adapter.remote[0]
        for changed in (replace(original, author_id=999),
                        replace(original, body=original.body + "edited"),
                        replace(original, username="another_bot")):
            self.adapter.remote[:] = [changed]
            self.assertEqual(self.deliver(publish=True).code, "not_found_uncertain")
        self.assertEqual(len(self.adapter.sent), 1)

    def test_new_note_before_post_invalidates_result(self):
        self.api.discussions[1, "merge_requests", 42].append(discussion(note(3, "New note")))
        self.assertEqual(self.deliver(publish=True).code, "obsolete")
        self.assertEqual(self.adapter.sent, [])
        self.assertEqual(self.job().status, JobStatus.OBSOLETE)

    def test_failed_intention_commit_prevents_any_post(self):
        with patch("gitlab_store.os.fsync", side_effect=OSError("Synthetic I/O")):
            with self.assertRaises(StoreError):
                self.deliver(publish=True)
        self.assertEqual(self.adapter.sent, [])

    def test_confirmation_io_failure_keeps_effect_for_later_reconciliation(self):
        with patch.object(self.store, "confirm_publication", side_effect=StoreError("Synthetic")):
            with self.assertRaises(StoreError):
                self.deliver(publish=True)
        self.assertEqual(len(self.adapter.sent), 1)
        self.reopen()
        self.assertEqual(self.deliver(publish=True).code, "confirmed")
        self.assertEqual(len(self.adapter.sent), 1)

    def test_missing_pagination_and_access_errors_leave_uncertainty(self):
        self.adapter.lose_response = True
        self.deliver(publish=True)
        for value in (None, NotePage(1, 3, 1, ())):
            with patch.object(self.adapter, "notes", return_value=value):
                self.assertEqual(self.deliver(publish=True).code, "uncertain")
        with patch.object(self.adapter, "notes", side_effect=PermissionError("FAKE_SECRET")):
            self.assertEqual(self.deliver(publish=True).code, "uncertain")
        self.assertEqual(self.job().status, JobStatus.UNCERTAIN)

    def test_all_pages_searched_and_changed_inventory_is_not_confirmation(self):
        self.adapter.lose_response = True
        self.deliver(publish=True)
        matching = self.adapter.remote[0]
        self.adapter.remote[:] = [
            replace(matching, id=i, body="unrelated") for i in range(1, 6)] + [matching]
        original = self.adapter.notes
        visited = []
        def pages(key, **kwargs):
            visited.append(kwargs["page"])
            return original(key, **kwargs)
        with patch.object(self.adapter, "notes", side_effect=pages):
            self.assertEqual(self.deliver(publish=True).code, "confirmed")
        self.assertEqual(visited, [1, 2, 3, 1, 2, 3])

    def test_live_or_changed_identity_is_rejected(self):
        self.adapter.simulated = False
        with self.assertRaises(PublicationError):
            self.deliver(publish=True)
        self.adapter.simulated = True
        self.adapter.username = "other_bot"
        with self.assertRaises(PublicationError):
            self.deliver(publish=True)
        self.assertEqual(self.adapter.sent, [])
