"""Parcours de contexte sur sources synthétiques, sans réseau ou exécution."""
from dataclasses import replace
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from support_e3 import APP
from gitlab_context import ContextError, ContextLimits, DiffPacket, FileChange, prepare_context
from gitlab_collect import GitLabReader
from gitlab_doubles import ScriptedProvider
from gitlab_policy import Action, Kind
from gitlab_poll import poll_once
from gitlab_runtime import RunCode, run_job
from gitlab_store import JobStatus, Store, StoreError
from test_gitlab_poll import CONFIG, IDENTITY, INSTANCE, JOBS, LIMITS, NOW, OfflineGitLab, discussion, note
from test_gitlab_runtime import MODEL, RUN, final


BOUNDS = ContextLimits(8, 8192, 200, 3, 28000, 3)


class Source:
    simulated = True
    profile = "offline-context-v1"

    def __init__(self, api):
        self.api = api
        self.files = (FileChange("calc.py", "calc.py", "return 1\n", "return 0\n"),)
        self.complete = True
        self.state = "collected"
        self.total = 1

    def current(self, key, **kwargs):
        return next(c for c in GitLabReader(self.api, LIMITS).collect_project(INSTANCE, key.project)
                    if c.key == key)

    def diff(self, request, **kwargs):
        return DiffPacket(request, 1, self.total, self.state, self.files, self.complete)


class ContextTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(dir="/tmp/opencode")
        self.addCleanup(temporary.cleanup)
        self.store = Store(Path(temporary.name) / "work", now=lambda: NOW).__enter__()
        self.addCleanup(self.store.close)
        self.api = OfflineGitLab()
        self.api.add()
        self.source = Source(self.api)

    def admit(self, kind=Kind.MR_MAIN):
        batch = poll_once(CONFIG, GitLabReader(self.api, LIMITS), self.store, JOBS,
                          now=lambda: NOW)[0]
        return next(a for a in batch.admissions if a.key.kind is kind)

    def prepare(self, admission, limits=BOUNDS):
        return prepare_context(self.store, admission.key, admission.job_id, self.source, limits)

    def execute(self, admission, context, response=None):
        job = next(j for j in self.store.load(admission.key).jobs if j.id == admission.job_id)
        provider = ScriptedProvider([response or final(job.action)], model=MODEL)
        result = run_job(self.store, admission.key, admission.job_id, provider, RUN,
                         identity=IDENTITY, language="fr",
                         prepared_context=context, context_source=self.source)
        return result, provider

    def test_full_fixed_sha_diff_reaches_runtime_and_complete_result_can_be_prepared(self):
        a = self.admit()
        context = self.prepare(a)
        data = json.loads(context.body)
        self.assertEqual(data["code"]["comparison"], "base_to_head")
        self.assertEqual(data["code"]["request"]["refs"], ["b" * 40, "c" * 40, "a" * 40])
        self.assertIn("-return 1", data["code"]["files"][0]["patch"])
        result, provider = self.execute(a, context, final(Action.AUDIT, text="calc.py:1 — static defect at " + "a" * 40))
        self.assertEqual(result.code, RunCode.READY)
        self.assertEqual(provider.calls[0][0].context, context.body)
        self.store.complete_prepared(a.key, a.job_id)
        self.assertEqual(self.admit().decision.action, Action.WAIT)

    def test_missing_binary_truncated_and_overflow_never_certify_complete_review(self):
        for reason in ("binary", "truncated", "collapsed", "too_large", "unavailable"):
            with self.subTest(reason=reason):
                # Chaque sous-cas réutilise une préparation identique sans exécuter de job.
                self.source.files = (replace(self.source.files[0], omitted=reason),)
                a = self.admit()
                context = self.prepare(a)
                self.assertFalse(context.full_review)
                self.assertIn(reason, context.body)
        self.source.state = "overflow"
        self.assertFalse(self.prepare(a).full_review)

    def test_partial_claim_retained_but_complete_claim_on_missing_files_fails(self):
        self.source.total = 2
        a = self.admit()
        context = self.prepare(a)
        self.assertIn("file_count_mismatch", context.body)
        outcome, _ = self.execute(a, context)
        self.assertEqual(outcome.code, RunCode.COVERAGE)
        self.assertIsNone(outcome.body)

    def test_explicit_partial_output_is_not_promoted_to_ready(self):
        self.source.complete = False
        a = self.admit()
        result, _ = self.execute(a, self.prepare(a), final(Action.AUDIT, status="partial"))
        self.assertEqual(result.code, RunCode.PARTIAL)
        self.assertEqual(self.store.load(a.key).jobs[-1].status, JobStatus.FAILED)

    def test_reply_receives_own_prior_result_and_notes_without_new_audit(self):
        a = self.admit()
        self.execute(a, self.prepare(a), final(Action.AUDIT, text="Previous claim about calc.py:1"))
        self.store.complete_prepared(a.key, a.job_id)
        self.api.discussions[1, "merge_requests", 42].append(
            discussion(note(8, "@support_bot this claim is contradicted by the caller")))
        reply = self.admit()
        self.assertEqual(reply.decision.action, Action.REPLY)
        context = self.prepare(reply)
        data = json.loads(context.body)
        self.assertIn("Previous claim", data["history"]["results"][0]["body"])
        self.assertEqual(data["history"]["results"][0]["status"], "prepared")
        self.assertEqual(data["main_note_ids_in_order"], [8])
        outcome, _ = self.execute(reply, context, final(Action.REPLY, text="Withdraw previous claim: caller guards it."))
        self.assertEqual(outcome.code, RunCode.READY)
        self.assertIn("Withdraw", outcome.body)

    def test_issue_analysis_has_no_invented_mr_or_issue_link(self):
        self.api.add(kind="issues", notes=[discussion(note(7, "Ambiguous request"))])
        a = self.admit(Kind.ISSUE)
        context = self.prepare(a)
        self.assertEqual(json.loads(context.body)["linked_issues"], [])
        self.assertEqual(json.loads(context.body)["code"]["coverage"], "not_applicable")
        with patch.object(self.source, "diff", side_effect=AssertionError("No issue diff")):
            result, _ = self.execute(a, context, final(Action.ANALYZE, text="Which target latency?"))
        self.assertEqual(result.code, RunCode.READY)

    def test_new_note_description_status_or_sha_during_generation_invalidates(self):
        for field in ("description", "state", "head"):
            # Nouveau IID pour chaque parcours indépendant.
            iid = 43 + len(self.api.resources)
            self.api.add(iid=iid)
            a = next(a for a in poll_once(CONFIG, GitLabReader(self.api, LIMITS), self.store,
                     JOBS, now=lambda: NOW)[0].admissions if a.key.iid == iid)
            context = self.prepare(a)
            provider = ScriptedProvider([final(Action.AUDIT)], model=MODEL)
            generate = provider.generate
            def changed(*args, **kwargs):
                resource = self.api.resources[1, "merge_requests", iid]
                if field == "head":
                    resource["diff_refs"]["head_sha"] = "e" * 40
                else:
                    resource[field] = "closed" if field == "state" else "New description"
                return generate(*args, **kwargs)
            with patch.object(provider, "generate", side_effect=changed):
                outcome = run_job(self.store, a.key, a.job_id, provider, RUN, identity=IDENTITY,
                                  language="fr", prepared_context=context, context_source=self.source)
            self.assertEqual(outcome.code, RunCode.OBSOLETE)
            self.assertIsNone(outcome.body)

    def test_foreign_context_or_wrong_diff_sha_is_refused_before_model(self):
        a = self.admit()
        original = self.source.diff
        with patch.object(self.source, "diff", side_effect=lambda request, **kw: replace(
                original(request), request=replace(request, refs=("f" * 40,) * 3))):
            with self.assertRaises(ContextError):
                self.prepare(a)
        context = self.prepare(a)
        with self.assertRaises(ContextError):
            self.execute(a, replace(context, input_digest="0" * 64))

    def test_bounds_and_missing_blob_make_limits_visible(self):
        a = self.admit()
        self.source.files = (replace(self.source.files[0], after=None),)
        self.assertIn("missing_blob", self.prepare(a).body)
        self.source.files = (FileChange("x", "x", "a" * 200, "b" * 200),)
        self.assertIn("file_limit", self.prepare(a, replace(BOUNDS, file_bytes=100)).body)
        with self.assertRaises(ContextError):
            self.prepare(a, replace(BOUNDS, context_bytes=10))

    def test_duplicate_paths_unsafe_paths_and_live_source_rejected(self):
        with self.assertRaises(ContextError):
            FileChange("../host", "x", "", "")
        self.source.simulated = False
        a = self.admit()
        with self.assertRaises(ContextError):
            self.prepare(a)
        self.source.simulated = True
        self.source.files *= 2
        with self.assertRaises(ContextError):
            self.prepare(a)

    def test_enriched_context_excludes_other_mr_issue_and_project_histories(self):
        self.api.resources[1, "merge_requests", 42]["description"] = "FAKE_CURRENT"
        self.api.add(iid=43, notes=[discussion(note(1, "FAKE_OTHER_MR"))])
        self.api.add(kind="issues", notes=[discussion(note(1, "FAKE_OTHER_ISSUE"))])
        self.api.add(project=2, notes=[discussion(note(1, "FAKE_OTHER_PROJECT", project=2))])
        admissions = poll_once(replace(CONFIG, projects=(1, 2)), GitLabReader(self.api, LIMITS),
                               self.store, JOBS, now=lambda: NOW)
        all_admissions = [a for batch in admissions for a in batch.admissions]
        target = next(a for a in all_admissions if a.key.project == 1
                      and a.key.kind is Kind.MR_MAIN and a.key.iid == 42)
        foreign_ids = []
        for other in all_admissions:
            if other.key == target.key:
                continue
            job = self.store.load(other.key).jobs[-1]
            context = self.prepare(other)
            outcome, _ = self.execute(other, context, final(job.action, text="FAKE_FOREIGN_RESULT"))
            self.assertEqual(outcome.code, RunCode.READY)
            self.store.complete_prepared(other.key, other.job_id)
            foreign_ids.append(other.job_id)
        before = self.store.load(target.key).jobs
        context = self.prepare(target)
        outcome, provider = self.execute(target, context)
        self.assertEqual(outcome.code, RunCode.READY)
        sent = provider.calls[0][0].context
        self.assertIn("FAKE_CURRENT", sent)
        for forbidden in ("FAKE_OTHER_MR", "FAKE_OTHER_ISSUE", "FAKE_OTHER_PROJECT",
                          "FAKE_FOREIGN_RESULT", *foreign_ids):
            self.assertNotIn(forbidden, sent)
        self.assertEqual(json.loads(sent)["history"]["results"], [])
        self.assertEqual(before[0].turns, 0)
        self.assertEqual(self.store.load(target.key).jobs[0].turns, 1)

    def test_bounded_history_lists_exact_omissions_without_old_result_text(self):
        old = []
        for index in range(4):
            a = self.admit()
            job = self.store.load(a.key).jobs[-1]
            result, _ = self.execute(a, self.prepare(a),
                                     final(job.action, text=f"FAKE_OLD_RESULT_{index}"))
            self.assertEqual(result.code, RunCode.READY)
            self.store.complete_prepared(a.key, a.job_id)
            old.append(a.job_id)
            self.api.discussions[1, "merge_requests", 42].append(
                discussion(note(10 + index, f"Question {index}")))
        pending = self.admit()
        before = self.store.load(pending.key).jobs
        bounded = self.prepare(pending, replace(BOUNDS, history_jobs=2))
        history = json.loads(bounded.body)["history"]
        self.assertEqual(history["omitted_job_ids"], old[:2])
        self.assertEqual([r["job_id"] for r in history["results"]], old[2:])
        self.assertTrue(history["results_are_untrusted_claims"])
        for index in (0, 1):
            self.assertNotIn(f"FAKE_OLD_RESULT_{index}", bounded.body)
        for index in (2, 3):
            self.assertIn(f"FAKE_OLD_RESULT_{index}", bounded.body)
        empty = self.prepare(pending, replace(BOUNDS, history_jobs=0))
        self.assertEqual(json.loads(empty.body)["history"]["omitted_job_ids"], old)
        self.assertEqual(json.loads(empty.body)["history"]["results"], [])
        self.assertNotIn("FAKE_OLD_RESULT_", empty.body)
        self.assertEqual(self.store.load(pending.key).jobs, before)

    def test_resume_rejects_changed_context_or_runtime_profile_without_reset(self):
        a = self.admit()
        context = self.prepare(a)
        outcome = run_job(self.store, a.key, a.job_id,
                          ScriptedProvider([TimeoutError()], model=MODEL), RUN,
                          identity=IDENTITY, language="fr", prepared_context=context,
                          context_source=self.source)
        self.assertEqual(outcome.code, RunCode.TIMEOUT)
        original = self.store.load(a.key).jobs[-1]
        self.assertEqual((original.turns, original.runtime.output_reserved), (1, RUN.response_bytes))
        path = self.store.root
        self.store.close()
        with Store(path, now=lambda: NOW) as resumed:
            self.assertEqual(resumed.load(a.key).jobs[-1], original)
            self.source.files = (FileChange("calc.py", "calc.py", "return 1\n", "return 2\n"),)
            different = prepare_context(resumed, a.key, a.job_id, self.source, BOUNDS)
            self.assertNotEqual(different.digest, context.digest)
            for candidate, language, limits, model in (
                    (different, "fr", RUN, MODEL), (context, "en", RUN, MODEL),
                    (context, "fr", replace(RUN, output_bytes=65536), MODEL),
                    (context, "fr", RUN, "different-model")):
                provider = ScriptedProvider([final(Action.AUDIT)], model=model)
                with self.assertRaises(StoreError):
                    run_job(resumed, a.key, a.job_id, provider, limits, identity=IDENTITY,
                            language=language, resume=True, prepared_context=candidate,
                            context_source=self.source)
                self.assertEqual(provider.calls, [])
                self.assertEqual(resumed.load(a.key).jobs[-1], original)
            self.source.files = (FileChange("calc.py", "calc.py", "return 1\n", "return 0\n"),)
            result = run_job(resumed, a.key, a.job_id,
                             ScriptedProvider([final(Action.AUDIT)], model=MODEL), RUN,
                             identity=IDENTITY, language="fr", resume=True,
                             prepared_context=context, context_source=self.source)
            self.assertEqual(result.code, RunCode.READY)
            current = resumed.load(a.key).jobs[-1]
            self.assertEqual((current.turns, current.attempts), (2, 2))
            self.assertEqual(current.runtime.output_reserved, 2 * RUN.response_bytes)
            self.assertEqual(current.runtime.profile_digest, original.runtime.profile_digest)
            self.assertEqual(current.expires_at, original.expires_at)

    def test_context_metadata_cannot_change_outside_its_bound_body_on_resume(self):
        a = self.admit()
        context = self.prepare(a)
        run_job(self.store, a.key, a.job_id, ScriptedProvider([TimeoutError()], model=MODEL),
                RUN, identity=IDENTITY, language="fr", prepared_context=context,
                context_source=self.source)
        before = self.store.load(a.key).jobs[-1]
        changed_source = Source(self.api)
        changed_source.profile = "different-context-source"
        for candidate, source in (
                (replace(context, source_profile=changed_source.profile), changed_source),
                (replace(context, limits=replace(BOUNDS, source_seconds=60)), self.source)):
            provider = ScriptedProvider([final(Action.AUDIT)], model=MODEL)
            with self.assertRaises(ContextError):
                run_job(self.store, a.key, a.job_id, provider, RUN, identity=IDENTITY,
                        language="fr", resume=True, prepared_context=candidate,
                        context_source=source)
            self.assertEqual(provider.calls, [])
            self.assertEqual(self.store.load(a.key).jobs[-1], before)
