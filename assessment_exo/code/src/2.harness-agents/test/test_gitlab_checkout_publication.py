"""Cycle du double scripté et publication simulée sur un inventaire partagé."""
from dataclasses import replace
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from support_e3 import APP
from gitlab_collect import GitLabReader
from gitlab_context import prepare_context
from gitlab_doubles import ScriptedExecutor, ScriptedExecutorFactory, ScriptedProvider
from gitlab_policy import Action
from gitlab_poll import poll_once
from gitlab_publish import Publisher, PublicationError, PublicationLimits
from gitlab_runtime import ExecutionTarget, RunCode, ToolReply, run_job
from gitlab_store import Store, JobStatus, StoreError
from test_gitlab_context import BOUNDS
from test_gitlab_integrated import SharedAdapter, SharedGitLab
from test_gitlab_poll import CONFIG, IDENTITY, JOBS, LIMITS, NOW, discussion, note
from test_gitlab_runtime import MODEL, RUN, command, final


class CheckoutPublicationTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(dir="/tmp/opencode")
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.store = Store(self.root / "work", now=lambda: NOW).__enter__()
        self.addCleanup(lambda: self.store.close())
        self.api = SharedGitLab()
        self.api.add()
        self.factory = ScriptedExecutorFactory([ToolReply(0, b"one"), ToolReply(0, b"two")])
        self.providers = []
        self.attach()

    def attach(self):
        self.adapter = SharedAdapter(self.api)
        self.publisher = Publisher(CONFIG, self.adapter, PublicationLimits(10, 2, 32768, 5))

    def restart(self):
        self.store.close()
        self.store = Store(self.root / "work", now=lambda: NOW).__enter__()
        self.attach()

    def poll(self):
        return poll_once(CONFIG, GitLabReader(self.api, LIMITS), self.store,
                         replace(JOBS, turns=3, commands=2), now=lambda: NOW)[0].admissions[0]

    def run_with_tools(self, admission):
        context = prepare_context(
            self.store, admission.key, admission.job_id, self.adapter, BOUNDS)
        job = next(j for j in self.store.load(admission.key).jobs if j.id == admission.job_id)
        provider = ScriptedProvider([command("first"), command("second"), final(job.action)], model=MODEL)
        self.providers.append(provider)
        outcome = run_job(
            self.store, admission.key, admission.job_id, provider, RUN,
            identity=IDENTITY, language="fr", prepared_context=context,
            context_source=self.adapter, executor_factory=self.factory)
        self.assertEqual(len(provider.calls), 3)
        handle = self.factory.instances[-1]
        self.assertEqual(handle.target, ExecutionTarget(
            admission.key, job.id, job.input_digest, job.revision))
        self.assertEqual([cmd for cmd, _, _ in handle.calls], ["first", "second"])
        return outcome

    def test_handle_closes_before_post_receipt_survives_restart_and_next_job_has_fresh_handle(self):
        first = self.poll()
        self.assertEqual(self.run_with_tools(first).code, RunCode.READY)
        first_handle, = self.factory.instances
        original_post = self.adapter.post

        def post_after_cleanup(*args, **kwargs):
            self.assertTrue(first_handle.closed)
            job = self.store.load(first.key).jobs[0]
            self.assertEqual(job.status, JobStatus.PUBLISHING)
            self.assertEqual(job.intent.body, args[1])
            return original_post(*args, **kwargs)
        with patch.object(self.adapter, "post", side_effect=post_after_cleanup):
            self.assertEqual(self.publisher.deliver(
                self.store, first.key, first.job_id, publish=True).code, "confirmed")
        published = self.store.load(first.key).jobs[0]
        self.assertEqual((published.turns, published.commands, published.attempts), (3, 2, 1))
        self.assertEqual(published.runtime.output_reserved,
                         3 * RUN.response_bytes + 2 * RUN.tool_output_bytes)
        self.restart()
        self.assertEqual(self.store.load(first.key).jobs[0], published)
        self.assertEqual(self.poll().decision.action, Action.WAIT)
        self.api.discussions[1, "merge_requests", 42].append(discussion(note(1000, "Follow-up")))
        second = self.poll()
        self.assertEqual(second.decision.action, Action.REPLY)
        self.assertNotEqual(first.job_id, second.job_id)
        self.assertEqual(self.run_with_tools(second).code, RunCode.READY)
        self.assertEqual(len(self.factory.instances), 2)
        second_handle = self.factory.instances[-1]
        self.assertIsNot(first_handle, second_handle)
        self.assertTrue(first_handle.closed)
        self.assertTrue(second_handle.closed)
        self.assertEqual(self.publisher.deliver(
            self.store, second.key, second.job_id, publish=True).code, "confirmed")
        self.assertEqual(self.store.load(first.key).jobs[0], published)
        self.assertEqual(len(self.api.effects), 2)
        self.assertEqual(len({j.receipt for j in self.store.load(first.key).jobs}), 2)

    def test_failed_receipt_commit_after_handle_closure_reconciles_without_reexecution(self):
        first = self.poll()
        self.assertEqual(self.run_with_tools(first).code, RunCode.READY)
        handle, = self.factory.instances
        self.assertTrue(handle.closed)
        with patch.object(self.store, "confirm_publication", side_effect=StoreError("Synthetic I/O")):
            with self.assertRaises(StoreError):
                self.publisher.deliver(self.store, first.key, first.job_id, publish=True)
        interrupted = self.store.load(first.key).jobs[0]
        # Le rapprochement a déjà marqué l'effet incertain avant de tenter
        # la sauvegarde du reçu ; l'échec ne doit pas effacer cette transition.
        self.assertEqual(interrupted.status, JobStatus.UNCERTAIN)
        self.assertIsNotNone(interrupted.intent)
        self.assertIsNone(interrupted.receipt)
        self.assertEqual(len(self.api.effects), 1)
        tool_calls = tuple(handle.calls)
        provider, = self.providers
        provider_calls = tuple(provider.calls)
        self.restart()
        self.store.recover(first.key)
        self.assertEqual(self.poll().decision.reason, "reconciliation_required")
        self.assertEqual(self.publisher.deliver(
            self.store, first.key, first.job_id, publish=True).code, "confirmed")
        current = self.store.load(first.key).jobs[0]
        self.assertEqual((current.intent, current.runtime, current.turns, current.commands,
                          current.attempts, current.expires_at),
                         (interrupted.intent, interrupted.runtime, interrupted.turns,
                          interrupted.commands, interrupted.attempts, interrupted.expires_at))
        self.assertEqual(current.receipt, self.api.effects[0].id)
        self.assertEqual(len(self.api.effects), 1)
        self.assertEqual(self.factory.instances, [handle])
        self.assertEqual(tuple(handle.calls), tool_calls)
        self.assertEqual(self.providers, [provider])
        self.assertEqual(tuple(provider.calls), provider_calls)
        self.assertEqual(self.poll().decision.action, Action.WAIT)

    def test_failed_handle_closure_blocks_publication_and_recovery_does_not_reset_budget(self):
        first = self.poll()
        with patch.object(ScriptedExecutor, "close", autospec=True,
                          side_effect=OSError("Synthetic handle close failure")) as close:
            self.assertEqual(self.run_with_tools(first).code, RunCode.CLEANUP)
        failed = self.store.load(first.key).jobs[0]
        self.assertEqual(failed.status, JobStatus.FAILED)
        self.assertIsNone(failed.result)
        self.assertIsNone(failed.intent)
        handle, = self.factory.instances
        close.assert_called_once_with(handle)
        self.assertFalse(handle.closed)
        with self.assertRaises(PublicationError):
            self.publisher.deliver(self.store, first.key, first.job_id, publish=True)
        self.restart()
        self.store.recover(first.key)
        deferred = self.poll()
        self.assertEqual((deferred.decision.action, deferred.decision.reason),
                         (Action.DEFER, "terminal_job_not_retried"))
        self.assertEqual(self.store.load(first.key).jobs[0], failed)
        self.assertEqual((failed.turns, failed.commands, failed.attempts), (3, 2, 1))
        self.assertEqual(failed.runtime.output_reserved,
                         3 * RUN.response_bytes + 2 * RUN.tool_output_bytes)
        self.assertEqual(self.factory.instances, [handle])
        self.assertEqual(len(self.providers), 1)
        self.assertEqual(self.api.effects, [])
