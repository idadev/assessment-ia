"""Horloge virtuelle et composants partagés simulés ; zéro attente réelle."""
from dataclasses import replace
from datetime import timedelta
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from support_e3 import APP
from gitlab_collect import CollectionError, GitLabReader, ReadCode
from gitlab_doubles import ScriptedExecutor, ScriptedExecutorFactory, ScriptedProvider
from gitlab_runtime import ToolReply
from gitlab_service import ServiceError, ServiceLimits, serve
from gitlab_store import Store, StoreError, JobStatus
from test_gitlab_context import BOUNDS
from test_gitlab_integrated import SharedAdapter, SharedGitLab
from test_gitlab_poll import CONFIG, IDENTITY, INSTANCE, JOBS, LIMITS, NOW, discussion, note
from test_gitlab_runtime import MODEL, RUN, command, final


class Clock:
    def __init__(self):
        self.value = 0
        self.stopped = False
        self.waits = []
        self.on_wait = None

    def now(self):
        return NOW + timedelta(seconds=self.value)

    def wait(self, seconds, *, cancelled):
        self.waits.append(seconds)
        if self.on_wait:
            self.on_wait()
        if not cancelled():
            self.value += seconds


class Providers:
    simulated = True

    def __init__(self):
        self.calls = []
        self.response = None

    def make(self, job):
        provider = ScriptedProvider(
            [self.response if self.response is not None else final(job.action)], model=MODEL)
        self.calls.append(provider)
        return provider


SERVICE = ServiceLimits(3, 100, 5, 2, 6, 100)


class ServiceTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(dir="/tmp/opencode")
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name) / "work"
        self.api = SharedGitLab()
        self.api.simulated = True
        self.clock = Clock()
        self.providers = Providers()

    def serve(self, **kwargs):
        from gitlab_publish import Publisher, PublicationLimits
        self.adapter = SharedAdapter(self.api)
        self.adapter.lose_response = kwargs.pop("lose_response", False)
        store = Store(self.root, now=self.clock.now)
        params = dict(
            job_limits=JOBS, run_limits=RUN, context_limits=BOUNDS, limits=SERVICE,
            language="fr", clock=lambda: self.clock.value, wait=self.clock.wait,
            now=self.clock.now, cancelled=lambda: self.clock.stopped)
        params.update(kwargs)
        return serve(CONFIG, store, GitLabReader(self.api, LIMITS), self.adapter,
                     self.providers, Publisher(CONFIG, self.adapter,
                     PublicationLimits(10, 2, 32768, 5), monotonic=lambda: self.clock.value),
                     **params)

    def jobs(self):
        from gitlab_policy import Kind
        from gitlab_store import ConversationKey
        with Store(self.root, now=self.clock.now) as store:
            return store.load(ConversationKey(INSTANCE, 1, Kind.MR_MAIN, 42)).jobs

    def test_cadence_prepare_default_and_restart_preserve_job(self):
        self.api.add()
        result = self.serve()
        self.assertEqual(result.reason, "cycle_limit")
        self.assertEqual(self.clock.waits, [5, 5])
        self.assertEqual(sum(c.generated for c in result.cycles), 1)
        self.assertEqual(sum(c.delivered for c in result.cycles), 1)
        self.assertEqual(self.api.effects, [])
        original = self.jobs()
        self.assertEqual(original[0].status, JobStatus.PREPARED)
        self.serve()
        self.assertEqual(self.jobs(), original)
        self.assertEqual(len(self.providers.calls), 1)

    def test_lost_response_next_cycle_reconciles_without_generation_or_repost(self):
        self.api.add()
        self.serve(publish=True, lose_response=True)
        original = self.jobs()
        self.assertEqual(original[0].status, JobStatus.PUBLISHED)
        self.assertEqual(len(self.api.effects), 1)
        self.serve(publish=True)
        self.assertEqual(self.jobs(), original)
        self.assertEqual(len(self.providers.calls), 1)
        self.assertEqual(len(self.api.effects), 1)

    def test_restart_then_new_note_retains_old_reservations(self):
        self.api.add()
        self.serve(publish=True)
        old = self.jobs()[0]
        self.api.discussions[1, "merge_requests", 42].append(discussion(note(1000, "Follow-up")))
        self.serve(publish=True)
        jobs = self.jobs()
        self.assertEqual(jobs[0], old)
        self.assertEqual(len(jobs), 2)
        self.assertEqual(sum(j.turns for j in jobs), 2)
        self.assertEqual(len(self.api.effects), 2)

    def test_backoff_caps_and_resets_after_success(self):
        from gitlab_service import poll_once
        calls = []
        failures = {0, 1, 2, 4}
        def flaky(*args, **kwargs):
            index = len(calls)
            calls.append(self.clock.value)
            if index in failures:
                raise CollectionError(ReadCode.RATE_LIMIT)
            return poll_once(*args, **kwargs)
        with patch("gitlab_service.poll_once", side_effect=flaky):
            result = self.serve(limits=replace(SERVICE, cycles=6))
        self.assertEqual(calls, [0, 2, 6, 12, 17, 19])
        self.assertEqual(self.clock.waits, [2, 4, 6, 5, 2])
        self.assertEqual(result.reason, "cycle_limit")

    def test_authentication_is_fatal_and_lock_released(self):
        with patch("gitlab_service.poll_once", side_effect=CollectionError(ReadCode.AUTHENTICATION)):
            result = self.serve()
        self.assertEqual(result.reason, "stopped:read:authentication")
        self.assertEqual(self.clock.waits, [])
        with Store(self.root):
            pass

    def test_deadline_and_cancellable_wait(self):
        result = self.serve(limits=replace(SERVICE, seconds=3))
        self.assertEqual(result.reason, "deadline")
        self.assertEqual(self.clock.value, 3)
        self.clock.on_wait = lambda: setattr(self.clock, "stopped", True)
        result = self.serve()
        self.assertEqual(result.reason, "cancelled")
        with Store(self.root):
            pass

    def test_lock_is_held_during_wait_and_released_on_callback_exception(self):
        def check_lock():
            with self.assertRaises(StoreError):
                with Store(self.root):
                    pass
            raise RuntimeError("Synthetic callback failure")
        self.clock.on_wait = check_lock
        with self.assertRaises(RuntimeError):
            self.serve()
        with Store(self.root):
            pass

    def test_stalled_wait_and_live_transport_refused(self):
        with self.assertRaises(ServiceError):
            self.serve(wait=lambda *a, **k: None)
        self.api.simulated = False
        with self.assertRaises(ServiceError):
            self.serve()

    def test_cancel_during_generation_does_not_resume_or_refund(self):
        self.api.add()
        original_make = self.providers.make
        def make(job):
            provider = original_make(job)
            generate = provider.generate
            def stop(*args, **kwargs):
                self.clock.stopped = True
                return generate(*args, **kwargs)
            provider.generate = stop
            return provider
        with patch.object(self.providers, "make", side_effect=make):
            result = self.serve(publish=True)
        self.assertEqual(result.reason, "cancelled")
        before = self.jobs()
        self.assertEqual(before[0].status, JobStatus.INTERRUPTED)
        self.assertEqual(before[0].turns, 1)
        self.assertEqual(before[0].runtime.output_reserved, RUN.response_bytes)
        self.clock.stopped = False
        self.serve(publish=True)
        self.assertEqual(self.jobs(), before)
        self.assertEqual(len(self.providers.calls), 1)
        self.assertEqual(self.api.effects, [])

    def test_unrecovered_running_job_is_not_implicitly_recovered(self):
        self.api.add()
        from gitlab_poll import poll_once
        with Store(self.root, now=self.clock.now) as store:
            a = poll_once(CONFIG, GitLabReader(self.api, LIMITS), store, JOBS,
                          now=self.clock.now)[0].admissions[0]
            store.start(a.key, a.job_id)
        before = self.jobs()
        self.serve(publish=True)
        self.assertEqual(self.jobs(), before)
        self.assertEqual(self.providers.calls, [])
        self.assertEqual(self.api.effects, [])

    def test_reader_cancelled_signal_stops_without_another_cycle(self):
        with patch("gitlab_service.poll_once", side_effect=CollectionError(ReadCode.CANCELLED)) as poll:
            result = self.serve()
        self.assertEqual(result.reason, "cancelled")
        self.assertEqual(poll.call_count, 1)
        self.assertEqual(self.clock.waits, [])

    def test_start_to_start_cadence_subtracts_collection_duration(self):
        from gitlab_service import poll_once
        starts = []
        def slow(*args, **kwargs):
            starts.append(self.clock.value)
            result = poll_once(*args, **kwargs)
            self.clock.value += 2
            return result
        with patch("gitlab_service.poll_once", side_effect=slow):
            self.serve()
        self.assertEqual(starts, [0, 5, 10])
        self.assertEqual(self.clock.waits, [3, 3])

    def test_deadline_during_generation_interrupts_without_post(self):
        self.api.add()
        make = self.providers.make
        def expired(job):
            provider = make(job)
            generate = provider.generate
            def finish_late(*args, **kwargs):
                result = generate(*args, **kwargs)
                self.clock.value = 5
                return result
            provider.generate = finish_late
            return provider
        with patch.object(self.providers, "make", side_effect=expired):
            result = self.serve(publish=True, limits=replace(SERVICE, seconds=3))
        self.assertEqual(result.reason, "deadline")
        self.assertEqual(self.api.effects, [])
        self.assertEqual(self.jobs()[0].status, JobStatus.INTERRUPTED)
        self.assertEqual(self.jobs()[0].turns, 1)

    def test_executor_factory_closes_on_exception_and_store_unlocks(self):
        class Factory:
            simulated = True
            profile = "fixture-v1"
            closed = False
            def __enter__(self):
                return self
            def __exit__(self, *_):
                self.closed = True
        factory = Factory()
        with patch("gitlab_service.poll_once", side_effect=RuntimeError("Synthetic failure")):
            with self.assertRaises(RuntimeError):
                self.serve(executor_factory=factory)
        self.assertTrue(factory.closed)
        with Store(self.root):
            pass

    def test_invalid_limits_and_clock_are_refused(self):
        for change in (dict(cycles=0), dict(seconds=True), dict(backoff_initial=7)):
            with self.assertRaises(ServiceError):
                replace(SERVICE, **change)
        with self.assertRaises(ServiceError):
            self.serve(clock=lambda: float("nan"))

    def test_uncertain_publication_reconciles_after_service_restart_without_reset(self):
        self.api.add()
        self.serve(publish=True, lose_response=True, limits=replace(SERVICE, cycles=1))
        before = self.jobs()[0]
        self.assertEqual(before.status, JobStatus.UNCERTAIN)
        self.serve(publish=True)
        after = self.jobs()[0]
        self.assertEqual(after.status, JobStatus.PUBLISHED)
        self.assertEqual((after.runtime, after.turns, after.commands, after.attempts, after.expires_at,
                          after.intent), (before.runtime, before.turns, before.commands,
                          before.attempts, before.expires_at, before.intent))
        self.assertEqual(len(self.api.effects), 1)
        self.assertEqual(len(self.providers.calls), 1)

    def test_context_retry_preserves_pending_job_and_original_deadline(self):
        from gitlab_service import prepare_context
        from gitlab_context import ContextError
        self.api.add()
        jobs = []
        def flaky(store, key, job_id, *args, **kwargs):
            jobs.append(store.load(key).jobs[0])
            if len(jobs) == 1:
                raise ContextError("source_error")
            return prepare_context(store, key, job_id, *args, **kwargs)
        with patch("gitlab_service.prepare_context", side_effect=flaky):
            result = self.serve()
        self.assertEqual(result.cycles[0].code, "context:source_error")
        self.assertEqual(jobs[0], jobs[1])
        self.assertEqual(self.jobs()[0].expires_at, jobs[0].expires_at)
        self.assertEqual(len(self.providers.calls), 1)

    def test_cancel_during_scripted_tool_closes_handle_and_factory_without_replay(self):
        class Factory(ScriptedExecutorFactory):
            closed = False
            handles_closed_on_exit = False

            def __enter__(self):
                return self

            def __exit__(self, *_):
                self.handles_closed_on_exit = all(handle.closed for handle in self.instances)
                self.closed = True

        self.api.add()
        self.providers.response = command()
        factory = Factory([ToolReply(0, b"synthetic tool reply")])
        run = ScriptedExecutor.run

        def stop(handle, *args, **kwargs):
            self.assertFalse(kwargs["cancelled"]())
            result = run(handle, *args, **kwargs)
            self.clock.stopped = True
            self.assertTrue(kwargs["cancelled"]())
            return result

        with patch.object(ScriptedExecutor, "run", autospec=True, side_effect=stop):
            result = self.serve(publish=True, executor_factory=factory)
        self.assertEqual(result.reason, "cancelled")
        job = self.jobs()[0]  # Rouvre le Store : son verrou a bien été relâché.
        self.assertEqual(job.status, JobStatus.INTERRUPTED)
        self.assertEqual((job.turns, job.commands, job.attempts), (1, 1, 1))
        self.assertEqual(job.runtime.output_reserved, RUN.response_bytes + RUN.tool_output_bytes)
        self.assertIsNone(job.result)
        self.assertIsNone(job.intent)
        self.assertEqual(len(factory.instances), 1)
        handle, = factory.instances
        self.assertEqual(handle.target.job_id, job.id)
        self.assertEqual(len(handle.calls), 1)
        self.assertTrue(factory.closed)
        self.assertTrue(factory.handles_closed_on_exit)

        self.clock.stopped = False
        restarted_factory = Factory([])
        self.serve(publish=True, executor_factory=restarted_factory)
        self.assertEqual(self.jobs(), (job,))
        self.assertEqual(restarted_factory.instances, [])
        self.assertEqual(len(self.providers.calls), 1)
        self.assertEqual(len(self.providers.calls[0].calls), 1)
        self.assertEqual(self.api.effects, [])
