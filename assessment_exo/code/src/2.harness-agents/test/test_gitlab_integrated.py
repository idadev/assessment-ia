"""Chaîne complète sur un même inventaire en mémoire, aucun HTTP/LLM/shell réel."""

from dataclasses import replace
from datetime import timedelta
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from support_e3 import APP
from gitlab_collect import GitLabReader
from gitlab_context import prepare_context
from gitlab_doubles import ScriptedProvider
from gitlab_policy import Action, Kind
from gitlab_poll import poll_once
from gitlab_publish import NotePage, NoteReceipt, Publisher, PublicationLimits, PublicationError
from gitlab_runtime import RunCode, run_job
from gitlab_store import JobStatus, Store
from test_gitlab_context import Source, BOUNDS
from test_gitlab_poll import CONFIG, IDENTITY, JOBS, LIMITS, NOW, OfflineGitLab, discussion, note
from test_gitlab_runtime import MODEL, RUN, final


class SharedGitLab(OfflineGitLab):
    def __init__(self):
        super().__init__()
        self.effects = []  # Journal du faux serveur, pas mémoire d'un contrôleur.


class SharedAdapter(Source):
    author_id = 123
    username = IDENTITY.username

    def __init__(self, api):
        super().__init__(api)
        self.lose_response = False

    @staticmethod
    def endpoint(key):
        return "issues" if key.kind is Kind.ISSUE else "merge_requests"

    def post(self, key, body, **kwargs):
        # ID global croissant, comme une nouvelle note ; pas d'ID plus ancien
        # que celui de la question qui l'a déclenchée.
        ids = [n["id"] for groups in self.api.discussions.values()
               for group in groups for n in group["notes"]]
        number = max([100, *ids]) + 1
        remote = note(number, body, project=key.project, noteable_iid=key.iid,
                      author={"id": self.author_id, "username": self.username})
        self.api.discussions[key.project, self.endpoint(key), key.iid].append(discussion(remote))
        receipt = NoteReceipt(number, key, self.author_id, self.username, body)
        self.api.effects.append(receipt)
        if self.lose_response:
            raise TimeoutError("Synthetic lost response after effect")
        return receipt

    def notes(self, key, *, page, per_page, **kwargs):
        # Le rapprochement voit exactement les notes que lit le polling,
        # y compris questions humaines et réponses, sur toutes les pages.
        groups = self.api.discussions[key.project, self.endpoint(key), key.iid]
        rows = [NoteReceipt(n["id"], key, n["author"]["id"], n["author"]["username"], n["body"])
                for group in groups for n in group["notes"]]
        start = (page - 1) * per_page
        return NotePage(page, page + 1 if start + per_page < len(rows) else None,
                        len(rows), tuple(rows[start:start + per_page]))


class IntegratedTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(dir="/tmp/opencode")
        self.addCleanup(temporary.cleanup)
        self.path = Path(temporary.name) / "work"
        self.store = Store(self.path, now=lambda: NOW).__enter__()
        self.addCleanup(lambda: self.store.close())
        self.api = SharedGitLab()
        self.generations = []
        self.attach_controller()

    def attach_controller(self):
        self.adapter = SharedAdapter(self.api)
        self.publisher = Publisher(CONFIG, self.adapter, PublicationLimits(10, 2, 32768, 5))

    def restart(self):
        self.store.close()
        self.store = Store(self.path, now=lambda: NOW).__enter__()
        # Nouveau contrôleur/adaptateur, même serveur synthétique.
        self.attach_controller()

    def poll(self, now=NOW):
        return poll_once(CONFIG, GitLabReader(self.api, LIMITS), self.store, JOBS,
                         now=lambda: now)[0].admissions

    def generate(self, admission):
        job = next(j for j in self.store.load(admission.key).jobs if j.id == admission.job_id)
        context = prepare_context(self.store, admission.key, job.id, self.adapter, BOUNDS)
        provider = ScriptedProvider([final(job.action)], model=MODEL)
        outcome = run_job(self.store, admission.key, job.id, provider, RUN,
                          identity=IDENTITY, language="fr", prepared_context=context,
                          context_source=self.adapter)
        self.assertEqual(outcome.code, RunCode.READY)
        self.assertEqual(len(provider.calls), 1)
        self.generations.append(job.id)

    def test_discovery_generation_publication_poll_restart_new_note_for_issue_and_mr(self):
        for kind, endpoint in ((Kind.ISSUE, "issues"), (Kind.MR_MAIN, "merge_requests")):
            with self.subTest(kind=kind):
                self.api.add(kind=endpoint, notes=[discussion(note(1, "Initial question"))])
                first = next(a for a in self.poll() if a.key.kind is kind)
                self.assertIsNotNone(first.job_id)
                self.generate(first)
                published = self.publisher.deliver(self.store, first.key, first.job_id, publish=True)
                self.assertEqual(published.code, "confirmed")
                original = self.store.load(first.key).jobs[0]
                self.assertEqual(original.status, JobStatus.PUBLISHED)
                self.assertEqual((original.turns, original.commands, original.attempts), (1, 0, 1))
                self.assertEqual(original.runtime.output_reserved, RUN.response_bytes)
                before_effects, before_generations = len(self.api.effects), len(self.generations)
                for _ in range(2):
                    idle = next(a for a in self.poll() if a.key == first.key)
                    self.assertEqual((idle.decision.action, idle.job_id), (Action.WAIT, None))
                self.restart()
                idle = next(a for a in self.poll() if a.key == first.key)
                self.assertEqual(idle.decision.action, Action.WAIT)
                self.assertEqual(self.store.load(first.key).jobs, (original,))
                self.assertEqual((len(self.api.effects), len(self.generations)),
                                 (before_effects, before_generations))

                # Même code, nouvelle question : chat pour MR, analyse pour issue.
                number = max(r.id for r in self.api.effects) + 1
                self.api.discussions[1, endpoint, 42].append(discussion(note(number, "Follow-up")))
                next_time = NOW + timedelta(seconds=10)
                second = next(a for a in self.poll(next_time) if a.key == first.key)
                self.assertNotEqual(second.job_id, first.job_id)
                self.assertEqual(second.decision.action,
                                 Action.REPLY if kind is Kind.MR_MAIN else Action.ANALYZE)
                second_job = self.store.load(first.key).jobs[-1]
                self.assertEqual((second_job.turns, second_job.commands, second_job.attempts), (0, 0, 0))
                self.assertEqual(second_job.expires_at, next_time + timedelta(seconds=JOBS.seconds))
                self.assertEqual(self.store.load(first.key).jobs[0], original)
                self.generate(second)
                self.assertEqual(self.publisher.deliver(
                    self.store, second.key, second.job_id, publish=True).code, "confirmed")
                final_jobs = self.store.load(first.key).jobs
                self.assertEqual(final_jobs[0], original)  # budgets/réservations/échéance inchangés
                self.assertEqual(len(final_jobs), 2)
                self.assertEqual(sum(j.turns for j in final_jobs), 2)
                self.assertEqual(sum(j.runtime.output_reserved for j in final_jobs), 2 * RUN.response_bytes)
                self.assertEqual(len({j.receipt for j in final_jobs}), 2)
                self.assertEqual(len([r for r in self.api.effects if r.key == first.key]), 2)
                self.assertEqual(next(a for a in self.poll() if a.key == first.key).decision.action,
                                 Action.WAIT)

    def test_lost_response_blocks_poll_then_reconciles_after_restart_without_effect_replay(self):
        self.api.add()
        first = self.poll()[0]
        self.generate(first)
        self.adapter.lose_response = True
        self.assertEqual(self.publisher.deliver(
            self.store, first.key, first.job_id, publish=True).code, "uncertain")
        uncertain = self.store.load(first.key).jobs[0]
        self.assertEqual(len(self.api.effects), 1)
        self.assertEqual(self.poll()[0].decision.reason, "reconciliation_required")
        self.restart()
        self.store.recover(first.key)
        self.assertEqual(self.poll()[0].decision.reason, "reconciliation_required")
        self.assertEqual(self.publisher.deliver(
            self.store, first.key, first.job_id, publish=True).code, "confirmed")
        stored = self.store.load(first.key).jobs[0]
        self.assertEqual((stored.turns, stored.runtime, stored.expires_at),
                         (uncertain.turns, uncertain.runtime, uncertain.expires_at))
        self.assertEqual(self.poll()[0].decision.action, Action.WAIT)
        self.assertEqual((len(self.api.effects), len(self.generations)), (1, 1))

    def test_pending_follow_up_survives_restart_without_new_job_or_budget(self):
        self.api.add()
        first = self.poll()[0]
        self.generate(first)
        self.publisher.deliver(self.store, first.key, first.job_id, publish=True)
        self.api.discussions[1, "merge_requests", 42].append(discussion(note(1000, "New question")))
        pending = self.poll()[0]
        before = self.store.load(pending.key).jobs
        self.restart()
        repeated = self.poll(NOW + timedelta(seconds=10))[0]
        self.assertEqual(repeated.job_id, pending.job_id)
        self.assertEqual(self.store.load(pending.key).jobs, before)
        self.assertEqual(len(self.api.effects), 1)
        self.assertEqual(len(self.generations), 1)

    def test_new_note_during_generation_obsoletes_issue_and_mr_without_post(self):
        for kind, endpoint in ((Kind.ISSUE, "issues"), (Kind.MR_MAIN, "merge_requests")):
            with self.subTest(kind=kind):
                self.api.add(kind=endpoint, notes=[discussion(note(1, "Initial question"))])
                admitted = next(a for a in self.poll() if a.key.kind is kind)
                original = self.store.load(admitted.key).jobs[-1]
                context = prepare_context(
                    self.store, admitted.key, original.id, self.adapter, BOUNDS)
                provider = ScriptedProvider([final(original.action)], model=MODEL)
                generate = provider.generate
                def intervening_note(*args, **kwargs):
                    result = generate(*args, **kwargs)
                    self.api.discussions[1, endpoint, 42].append(
                        discussion(note(1000, "Arrived during generation")))
                    return result
                with patch.object(provider, "generate", side_effect=intervening_note):
                    outcome = run_job(
                        self.store, admitted.key, original.id, provider, RUN,
                        identity=IDENTITY, language="fr", prepared_context=context,
                        context_source=self.adapter)
                self.assertEqual(outcome.code, RunCode.OBSOLETE)
                self.assertIsNone(outcome.body)
                stored = self.store.load(admitted.key).jobs[-1]
                self.assertEqual(stored.status, JobStatus.OBSOLETE)
                self.assertIsNone(stored.result)
                self.assertIsNone(stored.intent)
                self.assertEqual((stored.turns, stored.commands, stored.attempts), (1, 0, 1))
                self.assertEqual(stored.runtime.output_reserved, RUN.response_bytes)
                self.assertEqual(stored.expires_at, original.expires_at)
                self.assertEqual(len(provider.calls), 1)
                self.assertEqual(self.store.load(admitted.key).history.handled, frozenset())
                with self.assertRaises(PublicationError):
                    self.publisher.deliver(
                        self.store, admitted.key, original.id, publish=True)
                self.assertEqual(self.api.effects, [])
                self.restart()
                self.assertEqual(self.store.load(admitted.key).jobs[-1], stored)
                refreshed = next(a for a in self.poll() if a.key == admitted.key)
                self.assertNotEqual(refreshed.job_id, original.id)
                self.assertEqual(self.store.load(admitted.key).jobs[0], stored)
                self.assertEqual(self.api.effects, [])

    def test_mutation_between_complete_reconciliation_scans_keeps_uncertainty_without_post(self):
        for iid, mutation in ((45, "append"), (46, "edit")):
            with self.subTest(mutation=mutation):
                self.api.add(iid=iid, notes=[
                    discussion(note(i, f"Question {i}")) for i in (1, 2, 3)])
                admitted = next(a for a in self.poll() if a.key.iid == iid)
                self.generate(admitted)
                self.adapter.lose_response = True
                self.assertEqual(self.publisher.deliver(
                    self.store, admitted.key, admitted.job_id, publish=True).code, "uncertain")
                before = self.store.load(admitted.key).jobs[-1]
                effects = list(self.api.effects)
                original_notes = self.adapter.notes
                visited, changed = [], False
                def mutate_at_boundary(key, **kwargs):
                    nonlocal changed
                    result = original_notes(key, **kwargs)
                    visited.append((result.page, result.next_page, result.total))
                    if result.next_page is None and not changed:
                        # Premier scan complet déjà construit ; aucun résultat
                        # ni métadonnée de page n'est falsifié par le test.
                        changed = True
                        groups = self.api.discussions[1, "merge_requests", iid]
                        if mutation == "append":
                            groups.append(discussion(note(1000, "Between scans")))
                        else:
                            groups[0]["notes"][0]["body"] = "Edited between scans"
                    return result
                with patch.object(self.adapter, "notes", side_effect=mutate_at_boundary):
                    outcome = self.publisher.deliver(
                        self.store, admitted.key, admitted.job_id, publish=True)
                self.assertEqual(outcome.code, "uncertain")
                self.assertIsNone(outcome.receipt)
                self.assertTrue(changed)
                self.assertEqual([row[0] for row in visited],
                                 [1, 2, 1, 2, 3] if mutation == "append" else [1, 2, 1, 2])
                self.assertEqual(sum(row[1] is None for row in visited), 2)
                self.assertEqual(self.api.effects, effects)
                self.assertEqual(self.store.load(admitted.key).jobs[-1], before)
                self.assertEqual(before.status, JobStatus.UNCERTAIN)
                self.assertIsNone(before.receipt)
                self.assertEqual(self.store.load(admitted.key).history.handled, frozenset())
                self.assertEqual(next(a for a in self.poll() if a.key == admitted.key).decision.reason,
                                 "reconciliation_required")
                self.restart()
                self.assertEqual(self.store.load(admitted.key).jobs[-1], before)
                # Inventaire désormais stable : confirmer l'effet unique existant,
                # pas relancer l'envoi. La mutation n'a pas modifié notre note.
                self.assertEqual(self.publisher.deliver(
                    self.store, admitted.key, admitted.job_id, publish=True).code, "confirmed")
                self.assertEqual(self.api.effects, effects)
                confirmed = self.store.load(admitted.key).jobs[-1]
                self.assertEqual((confirmed.turns, confirmed.runtime, confirmed.expires_at),
                                 (before.turns, before.runtime, before.expires_at))

    def assert_publication_obsolete_without_post_or_budget_reset(self, admission, before, history):
        """Vérifie le job complet, pas seulement le code de sortie du publisher."""
        with patch.object(self.adapter, "post", wraps=self.adapter.post) as post:
            outcome = self.publisher.deliver(
                self.store, admission.key, admission.job_id, publish=True)
        self.assertEqual(outcome.code, "obsolete")
        self.assertIsNone(outcome.receipt)
        post.assert_not_called()
        after = self.store.load(admission.key).jobs[-1]
        self.assertEqual(after, replace(before, status=JobStatus.OBSOLETE))
        self.assertEqual((after.turns, after.commands, after.attempts), (1, 0, 1))
        self.assertEqual(after.runtime.output_reserved, RUN.response_bytes)
        self.assertIsNone(after.intent)
        self.assertIsNone(after.receipt)
        self.assertEqual(self.store.load(admission.key).history, history)
        self.assertEqual(self.api.effects, [])
        self.restart()
        self.assertEqual(self.store.load(admission.key).jobs[-1], after)
        with patch.object(self.adapter, "post", wraps=self.adapter.post) as post:
            with self.assertRaises(PublicationError):
                self.publisher.deliver(
                    self.store, admission.key, admission.job_id, publish=True)
        post.assert_not_called()
        self.assertEqual(self.store.load(admission.key).jobs[-1], after)

    def test_changed_head_base_or_start_during_prepublication_read_prevents_post(self):
        for iid, ref in enumerate(("head_sha", "base_sha", "start_sha"), 70):
            with self.subTest(ref=ref):
                self.api.add(iid=iid)
                admitted = next(a for a in self.poll() if a.key.iid == iid)
                self.generate(admitted)
                before = self.store.load(admitted.key).jobs[-1]
                history = self.store.load(admitted.key).history
                self.assertEqual(before.status, JobStatus.READY)
                current = self.adapter.current
                def mutate(key, **kwargs):
                    self.api.resources[1, "merge_requests", iid]["diff_refs"][ref] = "f" * 40
                    return current(key, **kwargs)
                # Mutation après génération, au point de relecture du publisher.
                with patch.object(self.adapter, "current", side_effect=mutate) as reread:
                    self.assert_publication_obsolete_without_post_or_budget_reset(
                        admitted, before, history)
                    reread.assert_called_once()

    def test_closed_issue_closed_mr_or_merged_mr_at_prepublication_read_prevents_post(self):
        for iid, (kind, state) in enumerate((
                ("issues", "closed"), ("merge_requests", "closed"),
                ("merge_requests", "merged")), 75):
            with self.subTest(kind=kind, state=state):
                self.api.add(kind=kind, iid=iid, notes=[discussion(note(1, "Question"))])
                admitted = next(a for a in self.poll() if a.key.iid == iid)
                self.generate(admitted)
                before = self.store.load(admitted.key).jobs[-1]
                history = self.store.load(admitted.key).history
                current = self.adapter.current
                def mutate(key, **kwargs):
                    self.api.resources[1, kind, iid]["state"] = state
                    return current(key, **kwargs)
                with patch.object(self.adapter, "current", side_effect=mutate) as reread:
                    self.assert_publication_obsolete_without_post_or_budget_reset(
                        admitted, before, history)
                    reread.assert_called_once()

    def test_foreign_target_returned_at_publication_cannot_redirect_effect(self):
        for iid, foreign in enumerate(("iid", "kind", "project"), 80):
            with self.subTest(foreign=foreign):
                self.api.add(iid=iid)
                admitted = next(a for a in self.poll() if a.key.iid == iid
                                and a.key.kind is Kind.MR_MAIN and a.key.project == 1)
                self.generate(admitted)
                before = self.store.load(admitted.key).jobs[-1]
                history = self.store.load(admitted.key).history
                if foreign == "iid":
                    self.api.add(iid=900 + iid)
                    wrong_key = replace(admitted.key, iid=900 + iid)
                elif foreign == "kind":
                    self.api.add(kind="issues", iid=iid, notes=[discussion(note(1, "Other issue"))])
                    wrong_key = replace(admitted.key, kind=Kind.ISSUE)
                else:
                    self.api.add(project=2, iid=iid)
                    wrong_key = replace(admitted.key, project=2)
                # Le double renvoie un vrai snapshot d'une autre ressource,
                # pas un objet incomplet qui échouerait sur un autre contrôle.
                current = self.adapter.current
                wrong_snapshot = current(wrong_key)
                self.assertEqual(wrong_snapshot.key, wrong_key)
                with patch.object(self.adapter, "current", return_value=wrong_snapshot) as reread:
                    self.assert_publication_obsolete_without_post_or_budget_reset(
                        admitted, before, history)
                    reread.assert_called_once()

    def test_hostile_provider_suffixes_fail_full_chain_without_post_or_refund(self):
        suffixes = (
            "\n// Signed-by: @intruder (agent-other)",
            "\n" + IDENTITY.signature + "\nTrailing provider text",
            "\n" + IDENTITY.signature + "\n/close",
            "\r\n \t/merge",
            "\n// Signed-by: @support_bot (agent-other)",
        )
        for iid, suffix in enumerate(suffixes, 90):
            with self.subTest(suffix=suffix):
                self.api.add(iid=iid)
                admitted = next(a for a in self.poll() if a.key.iid == iid)
                pending = self.store.load(admitted.key).jobs[-1]
                context = prepare_context(
                    self.store, admitted.key, pending.id, self.adapter, BOUNDS)
                response = final(pending.action)
                data = json.loads(response.payload)
                last_section = next(reversed(data["result"]["sections"]))
                data["result"]["sections"][last_section] += suffix
                provider = ScriptedProvider(
                    [replace(response, payload=json.dumps(data).encode())], model=MODEL)
                outcome = run_job(
                    self.store, admitted.key, pending.id, provider, RUN,
                    identity=IDENTITY, language="fr", prepared_context=context,
                    context_source=self.adapter)
                self.assertEqual(outcome.code, RunCode.INVALID)
                self.assertIsNone(outcome.body)
                failed = self.store.load(admitted.key).jobs[-1]
                self.assertEqual(failed.status, JobStatus.FAILED)
                self.assertEqual((failed.turns, failed.commands, failed.attempts), (1, 0, 1))
                self.assertEqual(failed.runtime.output_reserved, RUN.response_bytes)
                self.assertEqual(failed.expires_at, pending.expires_at)
                self.assertIsNone(failed.result)
                self.assertIsNone(failed.intent)
                self.assertIsNone(failed.receipt)
                self.assertEqual(len(provider.calls), 1)
                history = self.store.load(admitted.key).history
                self.assertEqual(history.handled, frozenset())
                with patch.object(self.adapter, "post", wraps=self.adapter.post) as post:
                    with self.assertRaises(PublicationError):
                        self.publisher.deliver(
                            self.store, admitted.key, pending.id, publish=True)
                post.assert_not_called()
                self.assertEqual(self.store.load(admitted.key).jobs[-1], failed)
                self.assertEqual(self.api.effects, [])
                self.restart()
                self.assertEqual(self.store.load(admitted.key).jobs[-1], failed)
                self.assertEqual(self.store.load(admitted.key).history, history)
