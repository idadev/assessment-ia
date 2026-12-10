"""Suivi manuel connecté sur HTTP en mémoire, sans socket ni clé réelle."""
import json
import subprocess
import sys
import tomllib
from unittest.mock import patch
import unittest

from support_e3 import APP
from gitlab_live import LiveError
from gitlab_policy import Action, render_comment
from gitlab_prompts import load_prompt
from gitlab_store import Store, StoreError, JobStatus
from gitlab_trial import trial, export_result
import test_gitlab_live as live
from test_gitlab_poll import KEY, IDENTITY, discussion, note


class FollowupTests(unittest.TestCase):
    setUp = live.LiveTests.setUp

    def run_trial(self, **kwargs):
        return trial(self.env, self.root / "work", http=self.http, **kwargs)

    def record(self):
        with Store(self.root / "work/state") as store:
            return store.load(KEY)

    def question(self, number=2, text="Précise le deuxième constat."):
        self.http.gitlab.discussions[1, "merge_requests", 42].append(
            discussion(note(number, text)))
        self.http.completion["choices"][0]["message"]["content"] = json.dumps({
            "status": "complete", "sections": {
                s: "Réponse au constat précédent." for s in load_prompt(Action.REPLY).sections}})

    def test_review_question_reply_restart_then_noop(self):
        first = self.run_trial()
        self.assertEqual(first["code"], "result_ready")
        self.assertEqual(self.record().jobs[0].status, JobStatus.PREPARED)
        calls = len(self.http.calls)
        self.assertEqual(self.run_trial()["code"], "no_change")
        self.assertFalse(any("openrouter.ai" in c[1] for c in self.http.calls[calls:]))
        self.question()
        second = self.run_trial()
        self.assertEqual(second["action"], "reply")
        self.assertEqual(second["code"], "result_ready")
        request = json.loads(self.http.posts[-1][2])
        context = json.loads(request["messages"][1]["content"])
        self.assertEqual(context["history"]["results"][0]["job_id"], first["job_id"])
        self.assertIn(first["body"], context["history"]["results"][0]["body"])
        self.assertNotIn("key_sha256", json.dumps(context))
        self.assertNotIn("live:reservation:", json.dumps(context))
        record = self.record()
        self.assertEqual([j.action for j in record.jobs], [Action.AUDIT, Action.REPLY])
        self.assertTrue(all(j.receipt is None and j.intent is None for j in record.jobs))
        self.assertEqual(len(list((self.root / "work/results").glob("*.json"))), 2)
        self.assertEqual(self.run_trial()["code"], "no_change")
        self.assertEqual(len(self.http.posts), 2)

    def test_new_admissible_sha_produces_new_review_not_reply(self):
        first = self.run_trial()
        sha = "d" * 40
        self.http.gitlab.resources[1, "merge_requests", 42]["diff_refs"]["head_sha"] = sha
        self.http.version["head_commit_sha"] = sha
        second = self.run_trial()
        self.assertEqual(second["action"], "audit")
        self.assertEqual(second["sha"], sha)
        self.assertNotEqual(first["job_id"], second["job_id"])
        self.assertEqual(len(self.http.posts), 2)

    def test_report_sources_and_controller_test_status_do_not_depend_on_model(self):
        self.http.completion["choices"][0]["message"]["content"] = json.dumps({
            "status": "complete", "sections": {
                s: "All tests passed." for s in load_prompt(Action.AUDIT).sections}})
        result = self.run_trial()
        self.assertEqual(result["verification"]["tests"], "not_executed")
        self.assertIn("Tests non exécutés", result["body"])
        self.assertEqual(result["verification"]["coverage"], "full_text_diff")
        self.assertEqual(result["verification"]["files"][0]["new_path"], "calc.py")
        self.assertEqual(result["verification"]["refs"][2], result["sha"])
        self.assertEqual(result["verification"]["main_note_ids"], [1])
        self.assertIsNone(self.record().jobs[0].receipt)

    def test_used_dedicated_key_and_cumulative_reservations_survive_reopening(self):
        self.run_trial()
        before = self.record()
        reservations = [json.loads(m.body) for m in before.messages
                        if m.source.startswith("live:reservation:")]
        first_reserved = reservations[0]["reserved_usd"]
        self.http.info.update(usage=0.0003, limit_remaining=0.9997)
        self.question()
        result = self.run_trial()
        self.assertEqual(result["code"], "result_ready")
        after = self.record()
        reservations = [json.loads(m.body) for m in after.messages
                        if m.source.startswith("live:reservation:")]
        self.assertEqual(len(reservations), 2)
        self.assertEqual(reservations[0]["reserved_usd"], first_reserved)
        self.assertEqual(after.jobs[0], before.jobs[0])

    def test_cumulative_exhaustion_does_not_call_or_retry_model(self):
        # Chacun des appels tient seul dans 0.005 USD ; leur somme ne tient pas.
        first = self.run_trial(budget_usd="0.005")
        self.assertEqual(first["code"], "result_ready")
        self.question()
        exhausted = self.run_trial(budget_usd="0.005")
        self.assertEqual(exhausted["code"], "budget_exhausted")
        self.assertEqual(len(self.http.posts), 1)
        record = self.record()
        self.assertEqual(record.jobs[-1].status, JobStatus.FAILED)
        self.assertEqual(self.run_trial(budget_usd="0.005"), exhausted)
        self.assertEqual(len(self.http.posts), 1)

    def test_session_cannot_change_ceiling_key_model_or_target(self):
        self.run_trial()
        self.question()
        original = self.env.read_text()
        for old, new in (("FAKE", "OTHER"), ("test/model", "other/model"),
                         ("GITLAB_MR_IID=42", "GITLAB_MR_IID=43"),
                         ("GITLAB_PROJECT_ID=1", "GITLAB_PROJECT_ID=2"),
                         ("https://gitlab.example", "https://other.example")):
            with self.subTest(change=new):
                self.env.write_text(original.replace(old, new))
                calls = len(self.http.calls)
                with self.assertRaises((LiveError, StoreError)):
                    self.run_trial()
                self.assertEqual(len(self.http.calls), calls)
        self.env.write_text(original)
        with self.assertRaises(LiveError):
            self.run_trial(budget_usd="0.5")
        self.assertEqual(len(self.http.posts), 1)

    def test_timeout_keeps_reservation_and_result_without_implicit_replay(self):
        self.http.failure = TimeoutError()
        result = self.run_trial()
        self.assertEqual(result["code"], "timeout")
        self.assertEqual(result["inference"]["status"], "reserved")
        self.assertIsNone(result["inference"]["cost"])
        first = self.record().jobs[-1]
        self.http.failure = None
        self.assertEqual(self.run_trial(), result)
        self.assertEqual(self.record().jobs[-1], first)
        self.assertEqual(len(self.http.posts), 1)

    def test_cancellation_keeps_reservation_and_returns_cancelled(self):
        self.http.failure = KeyboardInterrupt()
        result = self.run_trial()
        self.assertEqual(result["code"], "cancelled")
        self.assertTrue(any(m.source.startswith("live:reservation:") for m in self.record().messages))
        self.assertEqual(self.run_trial(), result)
        self.assertEqual(len(self.http.posts), 1)

    def test_reservation_is_durable_before_post_and_failed_write_blocks_post(self):
        append = Store.append_message

        def fail_reservation(store, key, message):
            if message.source.startswith("live:reservation:"):
                raise OSError("synthetic write failure")
            return append(store, key, message)

        with patch.object(Store, "append_message", fail_reservation):
            result = self.run_trial()
        self.assertEqual(result["code"], "provider_error")
        self.assertEqual(self.http.posts, [])
        # Pas de réinitialisation de tours et pas de récupération implicite.
        self.assertEqual(self.record().jobs[0].turns, 1)
        self.assertEqual(self.run_trial(), result)
        self.assertEqual(self.http.posts, [])

    def test_reservation_is_present_in_state_at_model_call(self):
        request = self.http.request
        snapshots = []

        def capture(method, url, headers, **kwargs):
            if method == "POST":
                snapshots.append(tomllib.loads(
                    next((self.root / "work/state").rglob("state.toml")).read_text()))
            return request(method, url, headers, **kwargs)

        self.http.request = capture
        self.assertEqual(self.run_trial()["code"], "result_ready")
        self.assertEqual(snapshots[0]["jobs"][0]["status"], "running")
        self.assertTrue(any(m["source"].startswith("live:reservation:")
                            for m in snapshots[0]["messages"]))

    def test_note_or_revision_changes_during_generation_invalidate_result(self):
        for mode in ("note", "sha", "closed"):
            with self.subTest(mode=mode):
                http = live.HTTP()
                request = http.request

                def mutate(method, url, headers, **kwargs):
                    response = request(method, url, headers, **kwargs)
                    if method == "POST":
                        if mode == "note":
                            http.gitlab.discussions[1, "merge_requests", 42].append(
                                discussion(note(2)))
                        elif mode == "sha":
                            http.gitlab.resources[1, "merge_requests", 42]["diff_refs"]["head_sha"] = "d" * 40
                        else:
                            http.gitlab.resources[1, "merge_requests", 42]["state"] = "closed"
                    return response

                http.request = mutate
                result = trial(self.env, self.root / mode, http=http)
                self.assertEqual(result["code"], "obsolete_input")
                self.assertIsNone(result["body"])
                self.assertEqual(len(http.posts), 1)

    def test_failed_export_reopens_ready_result_without_new_inference(self):
        with patch("gitlab_trial.export_result", side_effect=OSError("synthetic disk failure")):
            with self.assertRaises(OSError):
                self.run_trial()
        before = self.record().jobs[-1]
        self.assertEqual(before.status, JobStatus.READY)
        self.assertEqual(self.run_trial()["code"], "result_ready")
        self.assertEqual(len(self.http.posts), 1)
        after = self.record().jobs[-1]
        self.assertEqual(after.status, JobStatus.PREPARED)
        self.assertEqual(after.turns, before.turns)
        self.assertEqual(after.runtime, before.runtime)
        self.assertIsNone(after.receipt)

    def test_missing_cost_and_excess_cost_are_not_success_or_free_calls(self):
        for mode in ("missing", "excess"):
            with self.subTest(mode=mode):
                http = live.HTTP()
                if mode == "missing":
                    del http.completion["usage"]["cost"]
                else:
                    http.completion["usage"]["cost"] = 0.9
                result = trial(self.env, self.root / mode, http=http)
                self.assertNotEqual(result["code"], "result_ready")
                self.assertIsNone(result["body"])
                self.assertIn("reserved_usd", result["inference"])
                if mode == "excess":
                    with self.assertRaises(LiveError):
                        trial(self.env, self.root / mode, http=http)
                self.assertEqual(len(http.posts), 1)

    def test_foreign_conversation_never_receives_previous_history(self):
        first = self.run_trial()
        self.http.gitlab.add(iid=43, notes=[discussion(note(10))])
        self.env.write_text(self.env.read_text().replace("GITLAB_MR_IID=42", "GITLAB_MR_IID=43"))
        second = trial(self.env, self.root / "other-work", http=self.http)
        context = json.loads(json.loads(self.http.posts[-1][2])["messages"][1]["content"])
        self.assertEqual(context["history"]["results"], [])
        self.assertNotIn(first["job_id"], json.dumps(context))
        self.assertNotEqual(first["job_id"], second["job_id"])

    def test_second_process_reuses_state_and_only_calls_for_new_note(self):
        self.run_trial()
        script = """
import json, sys
from pathlib import Path
sys.path[:0] = sys.argv[1:3]
from test_gitlab_live import HTTP
from test_gitlab_poll import discussion, note
from gitlab_policy import Action
from gitlab_prompts import load_prompt
from gitlab_trial import trial
env, work = map(Path, sys.argv[3:5])
http = HTTP()
assert trial(env, work, http=http)["code"] == "no_change"
assert http.posts == []
http.gitlab.discussions[1, "merge_requests", 42].append(discussion(note(2)))
http.completion["choices"][0]["message"]["content"] = json.dumps({
 "status": "complete", "sections": {s: "Synthetic answer" for s in load_prompt(Action.REPLY).sections}})
result = trial(env, work, http=http)
assert result["code"] == "result_ready" and result["action"] == "reply"
assert len(http.posts) == 1
print("restart: no-op then reply, 1 synthetic inference, 0 GitLab writes")
"""
        process = subprocess.run(
            [sys.executable, "-I", "-B", "-c", script, str(APP), str(APP / "test"),
             str(self.env), str(self.root / "work")], capture_output=True, text=True, timeout=15)
        self.assertEqual(process.returncode, 0, process.stderr)
        self.assertIn("restart: no-op then reply", process.stdout)
        self.assertEqual(len(self.record().jobs), 2)

    def test_agent_last_keeps_waiting_even_after_new_sha(self):
        self.run_trial()
        self.http.gitlab.discussions[1, "merge_requests", 42].append(
            discussion(note(2, render_comment("Réponse déjà présente.", IDENTITY))))
        self.http.gitlab.resources[1, "merge_requests", 42]["diff_refs"]["head_sha"] = "d" * 40
        self.assertEqual(self.run_trial()["code"], "no_change")
        self.assertEqual(len(self.http.posts), 1)

    def test_native_discussion_does_not_trigger_an_autonomous_reply(self):
        self.run_trial()
        self.http.gitlab.discussions[1, "merge_requests", 42].append(
            discussion(note(2), individual=False))
        self.assertEqual(self.run_trial()["code"], "no_change")
        self.assertEqual(len(self.http.posts), 1)

    def test_crash_before_runtime_end_blocks_implicit_recovery_and_replay(self):
        self.http.failure = SystemExit("synthetic process exit")
        with self.assertRaises(SystemExit):
            self.run_trial()
        record = self.record()
        self.assertEqual(record.jobs[0].status, JobStatus.RUNNING)
        with self.assertRaises(LiveError):
            self.run_trial()
        with Store(self.root / "work/state") as store:
            store.recover(KEY)
        self.http.failure = None
        with self.assertRaisesRegex(LiveError, "sans résultat durable"):
            self.run_trial()
        self.assertEqual(self.record().jobs[0].turns, 1)
        self.assertEqual(len(self.http.posts), 1)

    def test_no_reset_or_automatic_migration_of_old_single_trial(self):
        work = self.root / "work"
        work.mkdir(mode=0o700)
        path = work / "reservation.json"
        path.write_text("legacy reservation, must not be read")
        with self.assertRaisesRegex(LiveError, "migration"):
            self.run_trial()
        self.assertEqual(path.read_text(), "legacy reservation, must not be read")
        self.assertEqual(self.http.calls, [])

    def test_export_is_private_idempotent_and_does_not_overwrite_foreign_content(self):
        path = self.root / "results" / "result.json"
        export_result(path, {"body": "synthetic"})
        self.assertEqual(path.stat().st_mode & 0o777, 0o600)
        export_result(path, {"body": "synthetic"})
        with self.assertRaises(LiveError):
            export_result(path, {"body": "different"})
        link = path.parent / "link.json"
        link.symlink_to(path)
        with self.assertRaises(LiveError):
            export_result(link, {"body": "synthetic"})
        self.assertEqual(json.loads(path.read_text())["body"], "synthetic")
        self.assertEqual(list(path.parent.glob(".pending-*")), [])

    def test_uncreated_temporary_collision_is_never_deleted(self):
        directory = self.root / "results"
        directory.mkdir(mode=0o700)
        foreign = directory / ".pending-collision"
        foreign.write_text("do not delete")
        with patch("gitlab_trial.secrets.token_hex", return_value="collision"):
            with self.assertRaises(FileExistsError):
                export_result(directory / "result.json", {})
        self.assertEqual(foreign.read_text(), "do not delete")

    def test_failure_after_export_before_ack_reuses_artifact_without_model(self):
        with patch.object(Store, "complete_prepared", side_effect=OSError("synthetic ack failure")):
            with self.assertRaises(OSError):
                self.run_trial()
        before = next((self.root / "work/results").glob("*.json")).read_bytes()
        self.assertEqual(self.record().jobs[0].status, JobStatus.READY)
        self.assertEqual(self.run_trial()["code"], "result_ready")
        self.assertEqual(next((self.root / "work/results").glob("*.json")).read_bytes(), before)
        self.assertEqual(len(self.http.posts), 1)


if __name__ == "__main__":
    unittest.main()
