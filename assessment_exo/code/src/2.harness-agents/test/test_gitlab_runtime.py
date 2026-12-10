"""Orchestration réelle, fournisseurs/exécuteurs scriptés, aucun réseau ou shell."""

from dataclasses import replace
from datetime import timedelta
import hashlib
import json
from pathlib import Path
import tempfile
import tomllib
import unittest
from unittest.mock import patch

from support_e3 import APP
from gitlab_collect import GitLabReader
from gitlab_config import AgentIdentity
from gitlab_doubles import ScriptedExecutorFactory, ScriptedProvider
from gitlab_policy import Action, Decision, Kind
from gitlab_poll import poll_once
from gitlab_prompts import load_prompt
from gitlab_runtime import (
    GenerationRequest, ProviderReply, RunCode, RunLimits, RuntimeErrorClosed,
    ToolReply, Usage, _snapshot, run_job,
)
from gitlab_store import JobStatus, Message, RuntimeBudget, Store, StoreBusy, StoreError, _toml
from test_gitlab_poll import CONFIG, IDENTITY, INSTANCE, JOBS, LIMITS, NOW, OfflineGitLab, discussion, note


MODEL = "scripted-model-v1"
RUN = RunLimits(
    context_bytes=32768, response_bytes=4096, tool_output_bytes=1024, output_bytes=32768,
    command_bytes=512, provider_seconds=3, tool_seconds=2, repeated_commands=1,
)


def final(action=Action.ANALYZE, *, status="complete", text="Synthetic analysis; no command run."):
    return ProviderReply(MODEL, json.dumps({
        "type": "final", "result": {"status": status,
                                   "sections": {s: text for s in load_prompt(action).sections}},
    }).encode(), Usage(10, 20))


def command(text="printf synthetic"):
    return ProviderReply(MODEL, json.dumps({
        "type": "tool", "name": "shell", "arguments": {"command": text},
    }).encode())


class RuntimeTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(dir="/tmp/opencode")
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name) / "work"
        self.now = NOW
        self.store = Store(self.root, now=lambda: self.now).__enter__()
        self.addCleanup(lambda: self.store.close())
        self.api = OfflineGitLab()
        self.api.add(kind="issues", notes=[discussion(note(1))])
        self.api.add(notes=[discussion(note(1))])
        self.reader = GitLabReader(self.api, LIMITS)

    def job(self, action=Action.ANALYZE, *, iid=42, turns=4, commands=3):
        kind = Kind.ISSUE if action is Action.ANALYZE else Kind.MR_MAIN
        endpoint = "issues" if kind is Kind.ISSUE else "merge_requests"
        if iid != 42:
            self.api.add(kind=endpoint, iid=iid, notes=[discussion(note(1))])
        snapshot = next(c for c in self.reader.collect_project(INSTANCE, 1)
                        if c.key.kind is kind and c.key.iid == iid)
        self.store.create(snapshot.key)
        self.store.record_input(snapshot.key, snapshot.message)
        job = self.store.schedule(
            snapshot.key, Decision(action, "synthetic_fixture", f"fixture:{action.value}:{iid}"),
            revision=snapshot.refs[2] if snapshot.refs else snapshot.digest,
            prompt_version=load_prompt(action).version, identity=IDENTITY,
            expires_at=NOW + timedelta(seconds=120), turn_limit=turns,
            command_limit=commands, input_digest=snapshot.digest,
        )
        return snapshot.key, job

    def run_steps(self, key, job, steps, *, factory=None, limits=RUN, **kwargs):
        provider = ScriptedProvider(steps, model=MODEL)
        outcome = run_job(self.store, key, job.id, provider, limits, identity=IDENTITY,
                          language="fr", executor_factory=factory, **kwargs)
        return outcome, provider

    def latest(self, key):
        return self.store.load(key).jobs[-1]

    def reopen(self):
        self.store.close()
        self.store = Store(self.root, now=lambda: self.now).__enter__()

    def test_three_modes_keep_version_status_and_no_implicit_acknowledgment(self):
        for action, status, expected in (
                (Action.ANALYZE, "complete", RunCode.READY),
                (Action.REPLY, "complete", RunCode.READY),
                (Action.AUDIT, "partial", RunCode.PARTIAL)):
            with self.subTest(mode=action):
                key, job = self.job(action)
                handled = self.store.load(key).history.handled
                outcome, provider = self.run_steps(key, job, [final(action, status=status)])
                self.assertEqual(outcome.code, expected)
                self.assertTrue(outcome.simulated)
                stored = self.latest(key)
                self.assertEqual(stored.prompt_version, load_prompt(action).version)
                self.assertEqual(stored.result, outcome.body)
                self.assertEqual(stored.status, JobStatus.READY if status == "complete" else JobStatus.FAILED)
                self.assertEqual(self.store.load(key).history.handled, handled)
                self.assertTrue(outcome.body.endswith(IDENTITY.signature))
                self.assertEqual(provider.calls[0][0].language, "fr")
                if status == "complete":
                    self.store.complete_prepared(key, job.id)

    def test_complete_audit_without_code_diff_is_not_accepted_as_success(self):
        key, job = self.job(Action.AUDIT)
        outcome, _ = self.run_steps(key, job, [final(Action.AUDIT)])
        self.assertEqual(outcome.code, RunCode.COVERAGE)
        self.assertEqual(self.latest(key).status, JobStatus.FAILED)
        self.assertIsNone(self.latest(key).result)

    def test_provider_and_result_refusals_remain_terminal_failures(self):
        responses = (ProviderReply(MODEL, b'{"type":"refusal","reason":"Cannot comply."}'),
                     final(status="refused"))
        for iid, response in enumerate(responses, 45):
            key, job = self.job(iid=iid)
            outcome, provider = self.run_steps(key, job, [response])
            self.assertEqual(outcome.code, RunCode.REFUSED)
            self.assertEqual(self.latest(key).status, JobStatus.FAILED)
            self.assertIn("Status: refused", outcome.body)
            self.assertEqual(len(provider.calls), 1)
            with self.assertRaises(StoreError):
                self.store.complete_prepared(key, job.id)

    def test_tool_loop_reserves_before_effect_and_reuses_executor_only_within_job(self):
        key, job = self.job()
        factory = ScriptedExecutorFactory([ToolReply(0, b"one"), ToolReply(1, b"two", True)])
        provider = ScriptedProvider([command("first"), command("second"), final()], model=MODEL)
        generate = provider.generate
        def observed(request, **kwargs):
            stored = self.latest(key)
            self.assertEqual(stored.status, JobStatus.RUNNING)
            self.assertEqual(stored.turns, len(provider.calls) + 1)
            self.assertGreaterEqual(stored.runtime.output_reserved, RUN.response_bytes)
            return generate(request, **kwargs)
        with patch.object(provider, "generate", side_effect=observed):
            result = run_job(self.store, key, job.id, provider, RUN, identity=IDENTITY,
                             language="fr", executor_factory=factory)
        self.assertEqual(result.code, RunCode.READY)
        self.assertEqual(len(factory.instances), 1)
        executor = factory.instances[0]
        self.assertTrue(executor.closed)
        self.assertEqual([c[0] for c in executor.calls], ["first", "second"])
        stored = self.latest(key)
        self.assertEqual((stored.turns, stored.commands), (3, 2))
        self.assertEqual(stored.runtime.output_reserved, 3 * RUN.response_bytes + 2 * RUN.tool_output_bytes)
        transcript = provider.calls[-1][0].transcript
        self.assertEqual([m.role for m in transcript], ["assistant", "tool", "assistant", "tool"])
        receipt = json.loads(transcript[-1].body)
        self.assertEqual((receipt["exit_code"], receipt["truncated"]), (1, True))
        self.assertEqual(executor.target.input_digest, stored.input_digest)

    def test_model_answer_without_shell_allocates_no_executor(self):
        key, job = self.job()
        factory = ScriptedExecutorFactory([])
        outcome, provider = self.run_steps(key, job, [final()], factory=factory)
        self.assertEqual(outcome.code, RunCode.READY)
        self.assertEqual(factory.instances, [])
        self.assertEqual(self.latest(key).commands, 0)
        self.assertEqual(provider.calls[0][0].tools, ("shell",))
        self.assertFalse((self.root.parent / "tmp").exists())

    def test_unknown_tools_extra_args_and_no_capability_never_open_executor(self):
        payloads = (
            {"type": "tool", "name": "demo_unregistered", "arguments": {"command": "example"}},
            {"type": "tool", "name": "shell", "arguments": {"command": "x", "mount": "/"}},
            {"type": "tool", "name": "shell", "arguments": {"command": "x", "host": True}},
        )
        for iid, payload in enumerate(payloads, 50):
            key, job = self.job(iid=iid)
            factory = ScriptedExecutorFactory([])
            outcome, _ = self.run_steps(key, job, [ProviderReply(MODEL, json.dumps(payload).encode())],
                                  factory=factory)
            self.assertEqual(outcome.code, RunCode.CAPABILITY)
            self.assertEqual((factory.instances, self.latest(key).commands), ([], 0))
        key, job = self.job(iid=60)
        result, _ = self.run_steps(key, job, [command()])
        self.assertEqual(result.code, RunCode.CAPABILITY)
        self.assertEqual(self.latest(key).commands, 0)

    def test_invalid_provider_responses_do_not_echo_or_persist_raw_payload(self):
        payloads = (b"FAKE_RESPONSE_MARKER", b"\xff", b'{"type":"final","result":{}}',
                    b'{"type":"refusal","type":"final","reason":"duplicate"}',
                    b'{"type":"tool","name":"shell","arguments":{"command":""}}')
        for iid, raw in enumerate(payloads, 70):
            key, job = self.job(iid=iid)
            outcome, provider = self.run_steps(key, job, [ProviderReply(MODEL, raw)],
                                              factory=ScriptedExecutorFactory([]))
            self.assertEqual(outcome.code, RunCode.INVALID)
            self.assertEqual(len(provider.calls), 1)
            record = self.store.load(key)
            self.assertEqual(record.jobs[-1].turns, 1)
            self.assertNotIn("FAKE_RESPONSE_MARKER", repr(record))
            self.assertIsNone(record.jobs[-1].result)

    def test_wrong_model_reply_type_and_usage_cannot_become_results(self):
        values = (b"not a ProviderReply", ProviderReply("unexpected-model", b"{}"),
                  ProviderReply(MODEL, "not bytes"), ProviderReply(MODEL, b"{}", usage={}))
        for iid, value in enumerate(values, 80):
            key, job = self.job(iid=iid)
            outcome, _ = self.run_steps(key, job, [value])
            self.assertEqual(outcome.code, RunCode.INVALID)
        for invalid in (True, -1, "12"):
            with self.assertRaises(RuntimeErrorClosed):
                Usage(invalid, 0)

    def test_oversized_provider_output_is_charged_and_refused(self):
        key, job = self.job()
        outcome, _ = self.run_steps(key, job, [ProviderReply(MODEL, b"x" * (RUN.response_bytes + 1))])
        self.assertEqual(outcome.code, RunCode.OUTPUT)
        self.assertEqual(self.latest(key).runtime.output_reserved, RUN.response_bytes)

    def test_command_output_limit_and_command_length_stop_before_more_effects(self):
        key, job = self.job()
        factory = ScriptedExecutorFactory([ToolReply(0, b"x" * (RUN.tool_output_bytes + 1))])
        outcome, _ = self.run_steps(key, job, [command()], factory=factory)
        self.assertEqual(outcome.code, RunCode.OUTPUT)
        self.assertTrue(factory.instances[0].closed)
        key, job = self.job(iid=43)
        factory = ScriptedExecutorFactory([])
        outcome, _ = self.run_steps(key, job, [command("x" * (RUN.command_bytes + 1))], factory=factory)
        self.assertEqual(outcome.code, RunCode.OUTPUT)
        self.assertEqual(factory.instances, [])
        self.assertEqual(self.latest(key).commands, 0)

    def test_context_cap_applies_before_provider_reservation(self):
        key, job = self.job()
        outcome, provider = self.run_steps(key, job, [], limits=replace(RUN, context_bytes=16))
        self.assertEqual(outcome.code, RunCode.CONTEXT)
        self.assertEqual(provider.calls, [])
        self.assertEqual((self.latest(key).turns, self.latest(key).runtime.output_reserved), (0, 0))

    def test_transcript_growth_is_checked_before_next_provider_call(self):
        key, job = self.job()
        context = _snapshot(self.store.load(key), job)
        baseline = GenerationRequest(load_prompt(job.action), "fr", MODEL, context, (), ("shell",)).size
        factory = ScriptedExecutorFactory([ToolReply(0, b"result")])
        outcome, provider = self.run_steps(key, job, [command(), final()], factory=factory,
                                     limits=replace(RUN, context_bytes=baseline))
        self.assertEqual(outcome.code, RunCode.CONTEXT)
        self.assertEqual(len(provider.calls), 1)
        self.assertTrue(factory.instances[0].closed)

    def test_repeated_command_loop_stops_independently_of_model(self):
        key, job = self.job()
        factory = ScriptedExecutorFactory([ToolReply(0, b"same")])
        outcome, provider = self.run_steps(key, job, [command(), command(), final()], factory=factory)
        self.assertEqual(outcome.code, RunCode.NO_PROGRESS)
        self.assertEqual((len(provider.calls), len(factory.instances[0].calls)), (2, 1))
        self.assertEqual(self.latest(key).commands, 1)

    def test_turn_command_and_combined_output_budgets_stop_before_next_effect(self):
        for iid, turns, commands, limits, expected_commands in (
                (90, 1, 2, RUN, 1),
                (91, 2, 0, RUN, 0),
                (92, 2, 2, replace(RUN, output_bytes=RUN.response_bytes), 0)):
            key, job = self.job(iid=iid, turns=turns, commands=commands)
            factory = ScriptedExecutorFactory([ToolReply(0, b"one")])
            outcome, provider = self.run_steps(key, job, [command(), final()], factory=factory, limits=limits)
            self.assertEqual(outcome.code, RunCode.BUDGET)
            self.assertEqual(len(provider.calls), 1)
            self.assertEqual(self.latest(key).commands, expected_commands)

    def test_expired_job_cannot_make_provider_call(self):
        key, job = self.job()
        self.now += timedelta(minutes=5)
        provider = ScriptedProvider([final()], model=MODEL)
        with self.assertRaises(StoreError):
            run_job(self.store, key, job.id, provider, RUN, identity=IDENTITY, language="fr")
        self.assertEqual(provider.calls, [])
        self.assertEqual(self.latest(key).turns, 0)

    def test_time_consumed_in_provider_is_included_before_result_acceptance(self):
        key, job = self.job()
        provider = ScriptedProvider([final()], model=MODEL)
        generate = provider.generate
        def slow(request, **kwargs):
            self.now += timedelta(minutes=3)
            return generate(request, **kwargs)
        with patch.object(provider, "generate", side_effect=slow):
            outcome = run_job(self.store, key, job.id, provider, RUN, identity=IDENTITY, language="fr")
        self.assertEqual(outcome.code, RunCode.TIMEOUT)
        self.assertEqual(self.latest(key).status, JobStatus.INTERRUPTED)
        self.assertEqual(self.latest(key).turns, 1)
        self.assertIsNone(self.latest(key).result)

    def test_cancellation_and_explicit_resume_keep_budget_and_profile(self):
        key, job = self.job()
        cancelled = False
        provider = ScriptedProvider([final()], model=MODEL)
        generate = provider.generate
        def stop(request, **kwargs):
            nonlocal cancelled
            reply = generate(request, **kwargs)
            cancelled = True
            return reply
        with patch.object(provider, "generate", side_effect=stop):
            outcome = run_job(self.store, key, job.id, provider, RUN, identity=IDENTITY,
                              language="fr", cancelled=lambda: cancelled)
        self.assertEqual(outcome.code, RunCode.CANCELLED)
        first = self.latest(key)
        self.reopen()
        with self.assertRaises(StoreError):
            self.run_steps(key, job, [final()])
        outcome, provider = self.run_steps(key, job, [final()], resume=True)
        second = self.latest(key)
        self.assertEqual(outcome.code, RunCode.READY)
        self.assertEqual((first.turns, second.turns, second.attempts), (1, 2, 2))
        self.assertEqual(second.runtime.output_reserved, 2 * RUN.response_bytes)
        self.assertEqual(first.runtime.profile_digest, second.runtime.profile_digest)

    def test_profile_changes_are_rejected_without_reset_or_provider_call(self):
        key, job = self.job()
        self.run_steps(key, job, [TimeoutError("FAKE_EXCEPTION_MARKER")])
        before = self.latest(key)
        for language, limits, model in (
                ("en", RUN, MODEL), ("fr", replace(RUN, output_bytes=65536), MODEL),
                ("fr", RUN, "other-model")):
            provider = ScriptedProvider([final()], model=model)
            with self.assertRaises(StoreError):
                run_job(self.store, key, job.id, provider, limits, identity=IDENTITY,
                        language=language, resume=True)
            self.assertEqual(provider.calls, [])
            self.assertEqual(self.latest(key), before)
        self.assertNotIn("FAKE_EXCEPTION_MARKER", repr(self.store.load(key)))

    def test_unacknowledged_provider_call_after_crash_is_charged_on_recovery(self):
        class Crash(BaseException):
            pass
        key, job = self.job()
        with self.assertRaises(Crash):
            self.run_steps(key, job, [Crash()])
        self.assertEqual(self.latest(key).status, JobStatus.RUNNING)
        self.reopen()
        with self.assertRaises(StoreError):
            self.run_steps(key, job, [final()], resume=True)
        self.store.recover(key)
        outcome, _ = self.run_steps(key, job, [final()], resume=True)
        self.assertEqual(outcome.code, RunCode.READY)
        self.assertEqual(self.latest(key).turns, 2)
        self.assertEqual(self.latest(key).runtime.output_reserved, 2 * RUN.response_bytes)

    def test_tool_timeout_cannot_blindly_replay_after_recovery(self):
        key, job = self.job()
        factory = ScriptedExecutorFactory([TimeoutError("FAKE_TOOL_ERROR")])
        result, _ = self.run_steps(key, job, [command()], factory=factory)
        self.assertEqual(result.code, RunCode.TIMEOUT)
        self.assertEqual((self.latest(key).commands, factory.instances[0].closed), (1, True))
        self.reopen()
        provider = ScriptedProvider([command()], model=MODEL)
        with self.assertRaises(StoreError):
            run_job(self.store, key, job.id, provider, RUN, identity=IDENTITY,
                    language="fr", executor_factory=factory, resume=True)
        self.assertEqual(provider.calls, [])
        self.assertEqual(len(factory.instances), 1)

    def test_output_budget_fields_are_required_when_runtime_is_present(self):
        key, job = self.job()
        self.run_steps(key, job, [TimeoutError()])
        path = self.root.joinpath(*key.parts, "state.toml")
        data = tomllib.loads(path.read_text())
        del data["jobs"][0]["runtime"]["output_reserved"]
        raw = "\n".join(f"{k} = {_toml(v)}" for k, v in data.items()) + "\n"
        path.write_text(raw)
        with self.assertRaises(StoreError):
            self.store.load(key)
        self.assertEqual(path.read_text(), raw)

    def test_counter_only_reservation_cannot_bypass_bound_output_budget(self):
        key, job = self.job()
        self.run_steps(key, job, [TimeoutError()])
        self.store.start(key, job.id)
        before = self.latest(key)
        with self.assertRaises(StoreError):
            self.store.reserve(key, job.id, "turns")
        self.assertEqual(self.latest(key), before)

    def test_reservation_io_failure_prevents_provider_effect(self):
        key, job = self.job()
        provider = ScriptedProvider([final()], model=MODEL)
        reserve = self.store.reserve_call
        def failing(*args, **kwargs):
            with patch("gitlab_store.os.fsync", side_effect=OSError("Synthetic write failure")):
                return reserve(*args, **kwargs)
        with patch.object(self.store, "reserve_call", side_effect=failing):
            with self.assertRaises(StoreError):
                run_job(self.store, key, job.id, provider, RUN, identity=IDENTITY, language="fr")
        self.assertEqual(provider.calls, [])
        self.reopen()
        self.assertEqual(self.latest(key).turns, 0)

    def test_result_io_failure_never_reports_success_or_acknowledges_input(self):
        key, job = self.job()
        finish = self.store.finish_run
        def failing(*args, **kwargs):
            with patch("gitlab_store.os.fsync", side_effect=OSError("Synthetic result failure")):
                return finish(*args, **kwargs)
        with patch.object(self.store, "finish_run", side_effect=failing):
            with self.assertRaises(StoreError):
                self.run_steps(key, job, [final()])
        self.reopen()
        self.assertEqual(self.latest(key).status, JobStatus.RUNNING)
        self.assertEqual(self.latest(key).turns, 1)
        self.assertEqual(self.store.load(key).history.handled, frozenset())

    def test_cleanup_failure_overrides_success(self):
        key, job = self.job()
        factory = ScriptedExecutorFactory([ToolReply(0, b"ok")])
        open_executor = factory.open
        def opened(target, **kwargs):
            executor = open_executor(target, **kwargs)
            executor.close = lambda: (_ for _ in ()).throw(OSError("Synthetic cleanup failure"))
            return executor
        with patch.object(factory, "open", side_effect=opened):
            outcome, _ = self.run_steps(key, job, [command(), final()], factory=factory)
        self.assertEqual(outcome.code, RunCode.CLEANUP)
        self.assertEqual(self.latest(key).status, JobStatus.FAILED)
        self.assertIsNone(self.latest(key).result)

    def test_failed_lazy_open_never_uses_host_fallback(self):
        key, job = self.job()
        factory = ScriptedExecutorFactory([])
        with patch.object(factory, "open", side_effect=OSError("Synthetic open failure")):
            outcome, provider = self.run_steps(key, job, [command(), final()], factory=factory)
        self.assertEqual(outcome.code, RunCode.TOOL)
        self.assertEqual((len(provider.calls), self.latest(key).commands), (1, 1))
        self.assertEqual(factory.instances, [])

    def test_cancellation_in_tool_still_closes_executor_and_charges_command(self):
        key, job = self.job()
        factory = ScriptedExecutorFactory([ToolReply(0, b"ok")])
        stopped = False
        open_executor = factory.open
        def opened(target, **kwargs):
            executor = open_executor(target, **kwargs)
            run = executor.run
            def stop(*args, **kwargs):
                nonlocal stopped
                reply = run(*args, **kwargs)
                stopped = True
                return reply
            executor.run = stop
            return executor
        with patch.object(factory, "open", side_effect=opened):
            outcome, _ = self.run_steps(key, job, [command()], factory=factory, cancelled=lambda: stopped)
        self.assertEqual(outcome.code, RunCode.CANCELLED)
        self.assertTrue(factory.instances[0].closed)
        self.assertEqual(self.latest(key).commands, 1)

    def test_input_change_during_generation_obsoletes_result(self):
        key, job = self.job()
        provider = ScriptedProvider([final()], model=MODEL)
        generate = provider.generate
        def changed(request, **kwargs):
            record = self.store.load(key)
            data = json.loads(next(m.body for m in record.messages if m.source.endswith(job.input_digest)))
            data["description"] = "Changed input"
            body = json.dumps(data, sort_keys=True, separators=(",", ":"))
            digest = hashlib.sha256(body.encode()).hexdigest()
            self.store.record_input(key, Message(f"gitlab:snapshot:{digest}", "user", body))
            return generate(request, **kwargs)
        with patch.object(provider, "generate", side_effect=changed):
            result = run_job(self.store, key, job.id, provider, RUN, identity=IDENTITY, language="fr")
        self.assertEqual(result.code, RunCode.OBSOLETE)
        self.assertEqual(self.latest(key).status, JobStatus.OBSOLETE)

    def test_changed_prompt_or_identity_blocks_before_generation(self):
        key, job = self.job()
        provider = ScriptedProvider([final()], model=MODEL)
        with self.assertRaises(StoreError):
            run_job(self.store, key, job.id, provider, RUN,
                    identity=AgentIdentity("other_bot", "other"), language="fr")
        old = load_prompt(job.action)
        with patch("gitlab_runtime.load_prompt", return_value=replace(old, text=old.text + "\nChanged.")):
            with self.assertRaises(StoreError):
                run_job(self.store, key, job.id, provider, RUN, identity=IDENTITY, language="fr")
        self.assertEqual(provider.calls, [])

    def test_only_selected_conversation_and_job_evidence_reach_provider(self):
        key, job = self.job()
        other, _ = self.job(iid=43)
        self.store.append_message(other, Message("private-other", "user", "FAKE_OTHER_CONVERSATION"))
        outcome, provider = self.run_steps(key, job, [final()])
        self.assertEqual(outcome.code, RunCode.READY)
        request = provider.calls[0][0]
        self.assertNotIn("FAKE_OTHER_CONVERSATION", request.context)
        self.assertNotIn(CONFIG.token, request.context)
        self.assertEqual(request.transcript, ())
        self.assertNotIn("runtime:", request.context)

    def test_single_active_job_even_with_reentrant_provider_double(self):
        key, job = self.job()
        other, other_job = self.job(iid=43)
        provider = ScriptedProvider([final()], model=MODEL)
        generate = provider.generate
        other_provider = ScriptedProvider([final()], model=MODEL)
        def nested(request, **kwargs):
            with self.assertRaises(StoreBusy):
                run_job(self.store, other, other_job.id, other_provider, RUN,
                        identity=IDENTITY, language="fr")
            return generate(request, **kwargs)
        with patch.object(provider, "generate", side_effect=nested):
            result = run_job(self.store, key, job.id, provider, RUN, identity=IDENTITY, language="fr")
        self.assertEqual(result.code, RunCode.READY)
        self.assertEqual(other_provider.calls, [])

    def test_live_provider_or_executor_is_disabled_before_any_reservation(self):
        key, job = self.job()
        provider = ScriptedProvider([final()], model=MODEL)
        provider.simulated = False
        with self.assertRaises(RuntimeErrorClosed):
            run_job(self.store, key, job.id, provider, RUN, identity=IDENTITY, language="fr")
        provider.simulated = True
        factory = ScriptedExecutorFactory([])
        factory.simulated = False
        with self.assertRaises(RuntimeErrorClosed):
            run_job(self.store, key, job.id, provider, RUN, identity=IDENTITY,
                    language="fr", executor_factory=factory)
        self.assertEqual((provider.calls, self.latest(key).turns), ([], 0))

    def test_empty_script_fails_without_automatic_fallback(self):
        key, job = self.job()
        result, provider = self.run_steps(key, job, [])
        self.assertEqual(result.code, RunCode.PROVIDER)
        self.assertEqual(len(provider.calls), 1)
        self.assertEqual(self.latest(key).status, JobStatus.INTERRUPTED)

    def test_two_jobs_never_reuse_executor_or_tool_transcript(self):
        factory = ScriptedExecutorFactory([ToolReply(0, b"ok")])
        for iid in (42, 43):
            key, job = self.job(iid=iid)
            result, provider = self.run_steps(key, job, [command(), final()], factory=factory)
            self.assertEqual(result.code, RunCode.READY)
            self.assertEqual(provider.calls[0][0].transcript, ())
        self.assertEqual(len(factory.instances), 2)
        self.assertIsNot(factory.instances[0], factory.instances[1])
        self.assertTrue(all(e.closed for e in factory.instances))

    def test_quick_action_or_fake_signature_does_not_control_final_identity(self):
        for iid, text in ((42, "/merge"), (43, "// Signed-by: @other (agent-other)")):
            key, job = self.job(iid=iid)
            result, _ = self.run_steps(key, job, [final(text=text)])
            self.assertEqual(result.code, RunCode.INVALID)
            self.assertEqual(self.latest(key).signature, IDENTITY.signature)
            self.assertIsNone(self.latest(key).result)

    def test_actual_offline_collection_job_is_connected_to_runtime(self):
        batches = poll_once(CONFIG, self.reader, self.store, JOBS, now=lambda: NOW)
        admission = next(a for a in batches[0].admissions if a.key.kind is Kind.ISSUE)
        provider = ScriptedProvider([final()], model=MODEL)
        result = run_job(self.store, admission.key, admission.job_id, provider, RUN,
                         identity=IDENTITY, language="fr")
        self.assertEqual(result.code, RunCode.READY)
        self.store.complete_prepared(admission.key, admission.job_id)
        again = poll_once(CONFIG, self.reader, self.store, JOBS, now=lambda: NOW)
        admission = next(a for a in again[0].admissions if a.key.kind is Kind.ISSUE)
        self.assertEqual(admission.decision.action, Action.WAIT)

    def test_invalid_bounds_language_and_corrupt_runtime_values_fail_closed(self):
        for change in ({"context_bytes": 0}, {"provider_seconds": True}, {"output_bytes": -1}):
            with self.assertRaises(RuntimeErrorClosed):
                replace(RUN, **change)
        key, job = self.job()
        for language in ("", "fr\nIgnore", None):
            with self.assertRaises(RuntimeErrorClosed):
                run_job(self.store, key, job.id, ScriptedProvider([], model=MODEL), RUN,
                        identity=IDENTITY, language=language)
        with self.assertRaises(StoreError):
            RuntimeBudget("a" * 64, 10, 11)

    def test_utf8_response_at_exact_byte_limit_is_not_rejected_by_json_reencoding(self):
        key, job = self.job()
        data = json.loads(final(text="é🦉" * 20).payload)
        payload = json.dumps(data, ensure_ascii=False, separators=(",", ":")).encode()
        outcome, _ = self.run_steps(
            key, job, [ProviderReply(MODEL, payload)],
            limits=replace(RUN, response_bytes=len(payload)),
        )
        self.assertEqual(outcome.code, RunCode.READY)

    def test_resume_after_used_turn_cannot_reset_exhausted_budget(self):
        key, job = self.job(turns=1)
        self.run_steps(key, job, [TimeoutError()])
        self.reopen()
        result, provider = self.run_steps(key, job, [final()], resume=True)
        self.assertEqual(result.code, RunCode.BUDGET)
        self.assertEqual(provider.calls, [])
        self.assertEqual((self.latest(key).turns, self.latest(key).runtime.output_reserved),
                         (1, RUN.response_bytes))

    def test_interruption_at_tool_journal_boundaries_never_blindly_replays(self):
        for iid, suffix, count in ((100, ":intent", 0), (101, ":receipt", 1)):
            key, job = self.job(iid=iid)
            factory = ScriptedExecutorFactory([ToolReply(0, b"effect")])
            append = self.store.append_message
            def fail(key_arg, message):
                if message.source.endswith(suffix):
                    raise StoreError("Synthetic journal failure")
                return append(key_arg, message)
            with patch.object(self.store, "append_message", side_effect=fail):
                with self.assertRaises(StoreError):
                    self.run_steps(key, job, [command(), final()], factory=factory)
            self.assertEqual(len(factory.instances), count)
            self.assertTrue(all(e.closed for e in factory.instances))
            self.assertEqual(self.latest(key).commands, 1)
            self.reopen()
            self.store.recover(key)
            with self.assertRaises(StoreError):
                self.run_steps(key, job, [command()], factory=factory, resume=True)

    def test_cancellation_during_cleanup_cannot_publish_a_ready_result(self):
        key, job = self.job()
        factory = ScriptedExecutorFactory([ToolReply(0, b"effect")])
        stopped = False
        original = factory.open
        def opened(target, **kwargs):
            executor = original(target, **kwargs)
            close = executor.close
            def stop():
                nonlocal stopped
                close()
                stopped = True
            executor.close = stop
            return executor
        with patch.object(factory, "open", side_effect=opened):
            outcome, _ = self.run_steps(key, job, [command(), final()], factory=factory,
                                        cancelled=lambda: stopped)
        self.assertEqual(outcome.code, RunCode.CANCELLED)
        self.assertEqual(self.latest(key).status, JobStatus.INTERRUPTED)
        self.assertIsNone(self.latest(key).result)

    def test_stale_foreign_executor_is_neither_run_nor_cleaned_up(self):
        from gitlab_doubles import ScriptedExecutor
        from gitlab_runtime import ExecutionTarget
        key, job = self.job()
        foreign = ScriptedExecutor(
            ExecutionTarget(replace(key, iid=999), "f" * 64, "e" * 64, job.revision), [])
        factory = ScriptedExecutorFactory([])
        with patch.object(factory, "open", return_value=foreign):
            outcome, _ = self.run_steps(key, job, [command()], factory=factory)
        self.assertEqual(outcome.code, RunCode.CAPABILITY)
        self.assertEqual(foreign.calls, [])
        self.assertFalse(foreign.closed)
