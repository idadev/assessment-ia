"""Durabilité et reprise locales sur données synthétiques, sans API ni secrets."""

from dataclasses import replace
from datetime import datetime, timedelta, timezone
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import tomllib
import unittest
from unittest.mock import patch

from support_e3 import APP
from gitlab_config import AgentIdentity
from gitlab_policy import Action, Decision, History, Kind, render_comment
from gitlab_store import (
    ConversationKey, Intent, JobStatus, Message, Record, Store, StoreBusy, StoreError,
    _toml,
)


NOW = datetime(2026, 11, 17, 12, tzinfo=timezone.utc)
IDENTITY = AgentIdentity("support_bot", "support")
SHA = "a" * 40
KEY = ConversationKey("a" * 64, 1, Kind.MR_MAIN, 42)
BODY = render_comment("Rapport fictif", IDENTITY)


class StoreTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(dir="/tmp/opencode")
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name) / "work"
        self.store = Store(self.root, now=lambda: NOW).__enter__()
        self.addCleanup(lambda: self.store.close())
        self.store.create(KEY)

    def reopen(self):
        self.store.close()
        self.store = Store(self.root, now=lambda: NOW).__enter__()
        return self.store

    def state_path(self, key=KEY):
        return self.root.joinpath(*key.parts, "state.toml")

    def schedule(self, key=KEY, trigger="initial", turns=2, commands=1):
        decision = Decision(Action.AUDIT, "test", trigger)
        return self.store.schedule(
            key, decision, revision=SHA, prompt_version="v1/double",
            identity=IDENTITY, expires_at=NOW + timedelta(minutes=5),
            turn_limit=turns, command_limit=commands,
        )

    def ready(self, key=KEY, trigger="initial"):
        job = self.schedule(key, trigger)
        self.store.start(key, job.id)
        self.store.record_result(key, job.id, BODY)
        return job

    def test_round_trip_unicode_multiline_and_toml_looking_content(self):
        body = 'Français 🐍\n"quotes"\\path\t\x01\n[gitlab]\nprojects = []'
        self.store.append_message(KEY, Message("note:1", "user", body))
        self.assertEqual(self.reopen().load(KEY).messages, (Message("note:1", "user", body),))
        self.assertEqual(self.state_path().stat().st_mode & 0o777, 0o600)
        self.assertEqual(self.root.stat().st_mode & 0o777, 0o700)

    def test_all_non_nul_ascii_controls_round_trip_with_unicode(self):
        body = "".join(chr(n) for n in (*range(1, 32), 127)) + " Français 🐍"
        self.store.append_message(KEY, Message("note:controls", "user", body))
        self.assertEqual(self.reopen().load(KEY).messages[0].body, body)

    def test_missing_persisted_fields_never_restore_constructor_defaults(self):
        job = self.schedule()
        self.store.start(KEY, job.id)
        self.store.reserve(KEY, job.id, "turns")
        original = self.state_path().read_text()
        for field in ("version", "turns", "commands", "attempts", "handled"):
            data = tomllib.loads(original)
            if field == "version":
                del data[field]
            elif field == "handled":
                del data["history"][field]
            else:
                del data["jobs"][0][field]
            changed = "\n".join(f"{name} = {_toml(value)}" for name, value in data.items()) + "\n"
            with self.subTest(field=field):
                self.assertNotEqual(changed, original)
                self.state_path().write_text(changed)
                with self.assertRaises(StoreError):
                    self.store.load(KEY)
                self.assertEqual(self.state_path().read_text(), changed)
        self.state_path().write_text(original)
        self.assertEqual(self.store.load(KEY).jobs[0].turns, 1)

    def test_wrong_collection_types_fail_closed_even_when_empty(self):
        original = self.state_path().read_text()
        for old, new in (("messages = []", "messages = {}"),
                         ("jobs = []", 'jobs = ""'),
                         ('"handled" = []', '"handled" = ""')):
            with self.subTest(field=old):
                changed = original.replace(old, new)
                self.assertNotEqual(changed, original)
                self.state_path().write_text(changed)
                with self.assertRaises(StoreError):
                    self.store.load(KEY)
        self.state_path().write_text(original)

    def test_key_isolation_across_kind_project_instance_iid(self):
        others = (replace(KEY, project=2), replace(KEY, iid=43),
                  replace(KEY, instance="b" * 64), replace(KEY, kind=Kind.ISSUE))
        self.store.append_message(KEY, Message("note:1", "user", "Seulement MR 42"))
        for key in others:
            self.store.create(key)
            self.assertEqual(self.store.load(key).messages, ())

    def test_conversation_capacity_never_deletes_existing_state(self):
        self.store.max_conversations = 1
        original = self.state_path().read_bytes()
        self.assertEqual(self.store.create(KEY).key, KEY)
        with self.assertRaises(StoreError):
            self.store.create(replace(KEY, iid=43))
        self.assertEqual(self.state_path().read_bytes(), original)
        self.assertFalse(self.root.joinpath(*replace(KEY, iid=43).parts).exists())

    def test_second_writer_same_process_and_other_process_refused(self):
        with self.assertRaises(StoreBusy):
            with Store(self.root):
                self.fail("Deux écrivains actifs")
        script = (
            "import sys; from pathlib import Path; "
            f"sys.path.insert(0, {str(APP)!r}); "
            "from gitlab_store import Store, StoreBusy\n"
            "try:\n"
            f" with Store(Path({str(self.root)!r})): raise SystemExit(10)\n"
            "except StoreBusy: raise SystemExit(23)\n"
        )
        result = subprocess.run([sys.executable, "-I", "-B", "-c", script],
                                env={"PATH": os.defpath}, capture_output=True, timeout=5)
        self.assertEqual(result.returncode, 23, result.stderr)
        inode = (self.root / ".lock").stat().st_ino
        self.reopen()
        self.assertEqual((self.root / ".lock").stat().st_ino, inode)

    def test_corrupt_unknown_and_extra_schema_preserved(self):
        original = self.state_path().read_bytes()
        for raw in (b"not toml !!", original.replace(b"schema = 1", b"schema = 2"),
                    original.replace(b"schema = 1", b"schema = true"),
                    original + b'extra = "unknown"\n'):
            with self.subTest(raw=raw[:40]):
                self.state_path().write_bytes(raw)
                with self.assertRaises(StoreError):
                    self.store.create(KEY)
                self.assertEqual(self.state_path().read_bytes(), raw)
        self.state_path().write_bytes(original)
        self.assertEqual(self.store.load(KEY).version, 0)

    def test_existing_conversation_without_file_is_not_reset(self):
        self.state_path().unlink()
        with self.assertRaises(StoreError):
            self.store.create(KEY)
        self.assertFalse(self.state_path().exists())

    def test_symlink_and_hardlink_state_refused(self):
        outside = Path(self.temporary.name) / "outside"
        outside.write_text("FAKE_MARKER")
        self.state_path().unlink()
        self.state_path().symlink_to(outside)
        with self.assertRaises(StoreError):
            self.store.load(KEY)
        self.assertEqual(outside.read_text(), "FAKE_MARKER")
        self.state_path().unlink()
        outside.unlink()
        self.state_path().write_text('schema = 1')
        os.link(self.state_path(), outside)
        with self.assertRaises(StoreError):
            self.store.load(KEY)

    def test_symlink_parent_does_not_escape_work(self):
        other = replace(KEY, instance="b" * 64)
        outside = Path(self.temporary.name) / "outside"
        outside.mkdir()
        (self.root / other.instance).symlink_to(outside, target_is_directory=True)
        with self.assertRaises(StoreError):
            self.store.create(other)
        self.assertEqual(list(outside.iterdir()), [])

    def test_root_symlink_and_public_directory_refused(self):
        link = Path(self.temporary.name) / "link"
        link.symlink_to(self.root, target_is_directory=True)
        with self.assertRaises(StoreError):
            with Store(link):
                self.fail("Root lien accepté")
        self.store.close()
        self.root.chmod(0o755)
        with self.assertRaises(StoreError):
            with Store(self.root):
                self.fail("Root public accepté")
        self.root.chmod(0o700)

    def test_invalid_keys_and_record_invariants_refused(self):
        for build in (lambda: replace(KEY, instance="../outside"),
                      lambda: replace(KEY, project=True),
                      lambda: replace(KEY, iid=-1),
                      lambda: replace(KEY, kind=Kind.MR_DISCUSSION),
                      lambda: Record(KEY, version=True),
                      lambda: Message("note", "system-untrusted", "x"),
                      lambda: Message("note", "user", "\ud800")):
            with self.assertRaises(StoreError):
                build()

    def test_state_identity_and_stale_version_refused(self):
        record = self.store.load(KEY)
        self.store.append_message(KEY, Message("note:1", "user", "nouveau"))
        with self.assertRaises(StoreError):
            self.store._save(record)
        data = self.state_path().read_text()
        self.state_path().write_text(data.replace('"iid" = 42', '"iid" = 43'))
        with self.assertRaises(StoreError):
            self.store.load(KEY)

    def test_oversized_read_and_write_fail_without_reset(self):
        original = self.state_path().read_bytes()
        self.store.max_bytes = len(original) + 5
        with self.assertRaises(StoreError):
            self.store.append_message(KEY, Message("note:1", "user", "x" * 500))
        self.assertEqual(self.state_path().read_bytes(), original)
        self.state_path().write_bytes(b"x" * (self.store.max_bytes + 1))
        with self.assertRaises(StoreError):
            self.store.load(KEY)

    def test_failed_fsync_keeps_old_file_and_poisoned_instance(self):
        original = self.state_path().read_bytes()
        with patch("gitlab_store.os.fsync", side_effect=OSError("FAKE_IO_ERROR")):
            with self.assertRaises(StoreError):
                self.store.append_message(KEY, Message("n", "user", "nouveau"))
        self.assertEqual(self.state_path().read_bytes(), original)
        with self.assertRaises(StoreError):
            self.store.load(KEY)
        self.assertEqual(self.reopen().load(KEY).messages, ())

    def test_temporary_name_collision_never_removes_an_unowned_file(self):
        sibling = self.state_path().parent / (".pending-" + "c" * 32)
        sibling.write_text("SYNTHETIC_OTHER_WRITER")
        with patch("gitlab_store.secrets.token_hex", return_value="c" * 32):
            with self.assertRaises(StoreError):
                self.store.append_message(KEY, Message("n", "user", "nouveau"))
        self.assertTrue(sibling.exists())
        self.assertEqual(sibling.read_text(), "SYNTHETIC_OTHER_WRITER")
        self.assertEqual(self.reopen().load(KEY).messages, ())

    def test_cursor_collection_must_be_an_array_not_an_empty_table(self):
        path = self.root / "cursor.toml"
        path.write_text("schema = 1\ncursors = {}\n")
        path.chmod(0o600)
        with self.assertRaises(StoreError):
            self.store.cursor(KEY.instance, KEY.project)
        self.assertEqual(path.read_text(), "schema = 1\ncursors = {}\n")

    def test_failure_after_replace_requires_reopening_and_reads_new_state(self):
        real_replace = os.replace

        def after(*args, **kwargs):
            real_replace(*args, **kwargs)
            raise OSError("FAKE_REPLY_LOST_AFTER_RENAME")
        with patch("gitlab_store.os.replace", side_effect=after):
            with self.assertRaises(StoreError):
                self.store.append_message(KEY, Message("n", "user", "nouveau"))
        with self.assertRaises(StoreError):
            self.store.load(KEY)
        self.assertEqual(self.reopen().load(KEY).messages[0].body, "nouveau")

    def test_process_crash_before_and_after_replace_keeps_complete_snapshot(self):
        self.store.close()
        for stage in ("before", "after"):
            script = (
                "import os,sys; from pathlib import Path; "
                f"sys.path.insert(0, {str(APP)!r}); "
                "from gitlab_store import Store, ConversationKey, Message; "
                "from gitlab_policy import Kind\n"
                f"key=ConversationKey({'a'*64!r},1,Kind.MR_MAIN,42)\n"
                "real=os.replace\n"
                "def crash(*args,**kwargs):\n"
                + (" real(*args,**kwargs)\n" if stage == "after" else "")
                + " os._exit(73)\n"
                + f"with Store(Path({str(self.root)!r})) as store:\n"
                " os.replace=crash\n"
                f" store.append_message(key,Message('synthetic','user',{stage!r}))\n"
            )
            result = subprocess.run([sys.executable, "-I", "-B", "-c", script],
                                    env={"PATH": os.defpath}, capture_output=True, timeout=5)
            self.assertEqual(result.returncode, 73, result.stderr)
            with Store(self.root) as reopened:
                bodies = [m.body for m in reopened.load(KEY).messages]
                self.assertEqual(bodies, [] if stage == "before" else ["after"])
        # Un orphelin n'est jamais pris comme snapshot à rejouer.
        self.assertTrue(list(self.state_path().parent.glob(".pending-*")))

    def test_schedule_is_durable_and_idempotent(self):
        job = self.schedule()
        self.assertEqual(self.schedule().id, job.id)
        self.assertEqual(self.reopen().load(KEY).jobs[0].id, job.id)
        with self.assertRaises(StoreError):
            self.schedule(trigger="another")

    def test_reservation_precedes_effect_and_survives_restart(self):
        job = self.schedule(turns=1)
        self.store.start(KEY, job.id)
        self.store.reserve(KEY, job.id, "turns")
        self.reopen()
        record = self.store.recover(KEY)
        self.assertEqual(record.jobs[0].status, JobStatus.INTERRUPTED)
        self.assertEqual(record.jobs[0].turns, 1)
        self.store.start(KEY, job.id)
        with self.assertRaises(StoreError):
            self.store.reserve(KEY, job.id, "turns")
        self.assertEqual(self.store.load(KEY).jobs[0].attempts, 2)

    def test_single_running_job_across_conversations(self):
        other = replace(KEY, project=2)
        self.store.create(other)
        first, second = self.schedule(), self.schedule(other)
        self.store.start(KEY, first.id)
        with self.assertRaises(StoreBusy):
            self.store.start(other, second.id)
        self.store.interrupt(KEY, first.id)
        self.store.start(other, second.id)
        with self.assertRaises(StoreError):
            self.store.recover(KEY)

    def test_expiry_and_zero_shell_budget(self):
        job = self.schedule(commands=0)
        self.store.start(KEY, job.id)
        with self.assertRaises(StoreError):
            self.store.reserve(KEY, job.id, "commands")
        self.store.now = lambda: NOW + timedelta(hours=1)
        with self.assertRaises(StoreError):
            self.store.reserve(KEY, job.id, "turns")
        self.store.interrupt(KEY, job.id)
        with self.assertRaises(StoreError):
            self.store.start(KEY, job.id)

    def test_prepared_result_and_ack_are_one_commit(self):
        job = self.ready()
        version = self.store.load(KEY).version
        record = self.store.complete_prepared(KEY, job.id)
        self.assertEqual(record.version, version + 1)
        self.assertEqual(record.jobs[0].status, JobStatus.PREPARED)
        self.assertIn("initial", record.history.handled)
        self.assertEqual(record.history.last_audit_revision, SHA)
        self.assertIsNone(record.jobs[0].receipt)
        with self.assertRaises(StoreError):
            self.store.schedule(
                KEY, Decision(Action.AUDIT, "test", "initial"), revision=SHA,
                prompt_version="v2", identity=IDENTITY,
                expires_at=NOW + timedelta(minutes=5), turn_limit=5, command_limit=1)

    def test_inherited_store_handle_cannot_be_used_by_another_process(self):
        with patch("gitlab_store.os.getpid", return_value=os.getpid() + 100):
            with self.assertRaises(StoreError):
                self.store.load(KEY)

    def test_commands_and_signature_budgets_do_not_change_on_same_job_schedule(self):
        job = self.schedule()
        self.store.start(KEY, job.id)
        self.store.reserve(KEY, job.id, "commands")
        same = self.schedule(turns=999, commands=999)
        self.assertEqual((same.id, same.command_limit, same.commands), (job.id, 1, 1))

    def test_atomic_completion_failure_never_exposes_status_without_ack(self):
        job = self.ready()
        real_replace = os.replace

        def lost_ack(*args, **kwargs):
            real_replace(*args, **kwargs)
            raise OSError("FAKE_FSYNC_FAILURE")
        with patch("gitlab_store.os.replace", side_effect=lost_ack):
            with self.assertRaises(StoreError):
                self.store.complete_prepared(KEY, job.id)
        record = self.reopen().load(KEY)
        self.assertEqual(record.jobs[0].status, JobStatus.PREPARED)
        self.assertIn("initial", record.history.handled)

    def test_state_contains_final_intent_and_result_when_temporary_checkout_disappears(self):
        job = self.ready()
        intent = self.store.begin_publication(KEY, job.id, identity=IDENTITY, revision=SHA).intent
        temporary_checkout = Path(self.temporary.name) / "checkout"
        temporary_checkout.mkdir()
        temporary_checkout.rmdir()
        record = self.reopen().recover(KEY)
        self.assertEqual(record.jobs[0].result, BODY)
        self.assertEqual(record.jobs[0].intent, intent)
        self.assertEqual(record.jobs[0].status, JobStatus.UNCERTAIN)

    def test_publication_recovery_never_replays_or_acknowledges(self):
        job = self.ready()
        published = self.store.begin_publication(KEY, job.id, identity=IDENTITY, revision=SHA)
        self.assertEqual(published.status, JobStatus.PUBLISHING)
        self.assertIsNotNone(published.intent)
        record = self.reopen().recover(KEY)
        self.assertEqual(record.jobs[0].status, JobStatus.UNCERTAIN)
        self.assertNotIn("initial", record.history.handled)
        for action in (lambda: self.store.start(KEY, job.id),
                       lambda: self.store.begin_publication(KEY, job.id, identity=IDENTITY, revision=SHA),
                       lambda: self.store.abandon(KEY, job.id),
                       lambda: self.schedule(trigger="another")):
            with self.assertRaises(StoreError):
                action()

    def test_receipt_and_completed_keys_atomic_after_reconciliation(self):
        job = self.ready()
        intent = self.store.begin_publication(KEY, job.id, identity=IDENTITY, revision=SHA).intent
        self.reopen().recover(KEY)
        with self.assertRaises(StoreError):
            self.store.confirm_publication(KEY, job.id, receipt=99,
                                           digest="wrong", correlation=intent.correlation)
        version = self.store.load(KEY).version
        record = self.store.confirm_publication(
            KEY, job.id, receipt=99, digest=intent.digest, correlation=intent.correlation)
        self.assertEqual(record.version, version + 1)
        self.assertEqual(record.jobs[0].receipt, 99)
        self.assertIn("initial", record.history.handled)
        self.assertEqual(record.history.previous_last_id, 99)
        self.assertEqual(record.history.last_response_id, 99)

    def test_invalid_or_unsigned_result_cannot_be_published(self):
        job = self.schedule()
        self.store.start(KEY, job.id)
        self.store.record_result(KEY, job.id, "/merge\n\n" + IDENTITY.signature)
        with self.assertRaises(StoreError):
            self.store.begin_publication(KEY, job.id, identity=IDENTITY, revision=SHA)
        self.assertEqual(self.store.load(KEY).jobs[0].status, JobStatus.READY)
        self.assertNotIn("initial", self.store.load(KEY).history.handled)

    def test_changed_identity_or_revision_cannot_reuse_prepared_approval(self):
        job = self.ready()
        for identity, revision in ((AgentIdentity("other_bot", "other"), SHA),
                                   (IDENTITY, "b" * 40)):
            with self.assertRaises(StoreError):
                self.store.begin_publication(KEY, job.id, identity=identity, revision=revision)
        self.assertEqual(self.store.load(KEY).jobs[0].status, JobStatus.READY)

    def test_cursor_requires_durable_jobs_and_cannot_go_backwards(self):
        job = self.schedule()
        self.assertIsNone(self.store.cursor(KEY.instance, KEY.project))
        with self.assertRaises(StoreError):
            self.store.advance_cursor(KEY.instance, KEY.project, NOW, ((KEY, "missing"),))
        self.assertIsNone(self.store.cursor(KEY.instance, KEY.project))
        self.store.advance_cursor(KEY.instance, KEY.project, NOW, ((KEY, job.id),))
        self.assertEqual(self.reopen().cursor(KEY.instance, KEY.project), NOW)
        with self.assertRaises(StoreError):
            self.store.advance_cursor(KEY.instance, KEY.project, NOW - timedelta(seconds=1), ())
        with self.assertRaises(StoreError):
            self.store.advance_cursor(KEY.instance, 2, NOW, ((KEY, job.id),))

    def test_corrupted_cursor_not_silently_reset(self):
        path = self.root / "cursor.toml"
        path.write_text('schema = 2\ncursors = []\n')
        path.chmod(0o600)
        before = path.read_bytes()
        with self.assertRaises(StoreError):
            self.store.advance_cursor(KEY.instance, KEY.project, NOW, ())
        self.assertEqual(path.read_bytes(), before)

    def test_toml_excessive_nesting_fails_closed(self):
        raw = b"x = " + b"[" * 2000 + b"1" + b"]" * 2000
        self.state_path().write_bytes(raw)
        with self.assertRaises(StoreError):
            self.store.load(KEY)
        self.assertEqual(self.state_path().read_bytes(), raw)

    def test_abandon_is_not_a_way_to_clear_uncertain_effects_or_budgets(self):
        job = self.schedule()
        self.store.start(KEY, job.id)
        self.store.reserve(KEY, job.id, "commands")
        ended = self.store.abandon(KEY, job.id, obsolete=True)
        self.assertEqual(ended.status, JobStatus.OBSOLETE)
        self.assertEqual(ended.commands, 1)
        self.assertNotIn("initial", self.store.load(KEY).history.handled)
        self.assertNotEqual(self.schedule(trigger="new-input").id, job.id)
