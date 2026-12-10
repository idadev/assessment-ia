"""Configuration, inventaire et budget commun ; états et secrets fictifs seulement."""
from dataclasses import replace
from datetime import datetime, timedelta, timezone
import hashlib
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from support_e3 import APP
from gitlab_budget import SharedBudget
from gitlab_config import AgentIdentity, ConfigError, GitLabConfig
from gitlab_daemon_config import DaemonConfig, load_daemon_config, parse_daemon_config
from gitlab_live import LiveError
from gitlab_policy import Action, Decision, Kind
from gitlab_runtime import RuntimeErrorClosed
from gitlab_store import ConversationKey, JobStatus, Message, Store, StoreError


class DaemonStateTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(dir="/tmp/opencode")
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.settings = DaemonConfig(
            GitLabConfig("https://gitlab.example", (1, 2), AgentIdentity("bot", "support"), "FAKE"),
            "FAKE", "test/model", "0.01", self.root / "state",
            self.root / "checkouts", self.root / "results")
        self.settings.data_dir.mkdir(mode=0o700)
        self.instance = hashlib.sha256(self.settings.gitlab.url.encode()).hexdigest()
        self.keys = (ConversationKey(self.instance, 1, Kind.ISSUE, 42),
                     ConversationKey(self.instance, 2, Kind.MR_MAIN, 42))

    def job(self, store, key):
        store.create(key)
        job = store.schedule(
            key, Decision(Action.ANALYZE, "fixture", "fixture", "fixture"),
            revision="a" * 40, prompt_version="fixture",
            identity=self.settings.gitlab.identity,
            expires_at=datetime.now(timezone.utc) + timedelta(minutes=5),
            turn_limit=2, command_limit=0)
        store.start(key, job.id)
        store.reserve(key, job.id, "turns")
        return job

    def test_shared_reservations_survive_restart_and_target_switch(self):
        root = self.settings.data_dir / "conversations"
        with Store(root) as store, SharedBudget(self.settings, store) as shared:
            first = self.job(store, self.keys[0])
            shared.bind(self.keys[0]).reserve(first.id, {"reserved_usd": "0.006"})
            store.finish_run(self.keys[0], first.id, status=JobStatus.INTERRUPTED)
        with Store(root) as store, SharedBudget(self.settings, store) as shared:
            self.assertEqual(str(shared.reserved()), "0.006")
            second = self.job(store, self.keys[1])
            with self.assertRaises(RuntimeErrorClosed):
                shared.bind(self.keys[1]).reserve(second.id, {"reserved_usd": "0.006"})
            self.assertEqual(str(shared.reserved()), "0.006")
            store.finish_run(self.keys[1], second.id, status=JobStatus.FAILED)

    def test_budget_write_failure_prevents_reservation_success_and_never_refunds(self):
        with Store(self.settings.data_dir / "conversations") as store:
            with SharedBudget(self.settings, store) as shared:
                job = self.job(store, self.keys[0])
                with patch.object(shared.store, "_write", side_effect=OSError("synthetic")):
                    with self.assertRaises(StoreError):
                        shared.bind(self.keys[0]).reserve(job.id, {"reserved_usd": "0.001"})
                store.finish_run(self.keys[0], job.id, status=JobStatus.INTERRUPTED)

    def test_changed_key_model_ceiling_or_projects_cannot_reset_ledger(self):
        root = self.settings.data_dir / "conversations"
        with Store(root) as store, SharedBudget(self.settings, store):
            pass
        for change in (
                {"api_key": "OTHER"}, {"model": "test/other"}, {"ceiling": "0.02"},
                {"gitlab": replace(self.settings.gitlab, projects=(1,))}):
            with self.subTest(change=tuple(change)):
                with Store(root) as store:
                    with self.assertRaises(StoreError):
                        with SharedBudget(replace(self.settings, **change), store):
                            pass

    def test_absent_ledger_on_existing_conversations_is_not_created(self):
        root = self.settings.data_dir / "conversations"
        with Store(root) as store:
            store.create(self.keys[0])
            with self.assertRaises(LiveError):
                with SharedBudget(self.settings, store):
                    pass
        self.assertFalse((self.settings.data_dir / "budget").exists())

    def test_duplicate_reservation_and_foreign_identity_are_refused(self):
        with Store(self.settings.data_dir / "conversations") as store:
            with SharedBudget(self.settings, store) as shared:
                job = self.job(store, self.keys[0])
                bound = shared.bind(self.keys[0])
                bound.reserve(job.id, {"reserved_usd": "0.001"})
                with self.assertRaises(LiveError):
                    bound.reserve(job.id, {"reserved_usd": "0.001"})
                with self.assertRaises(LiveError):
                    shared.bind(ConversationKey(self.instance, 3, Kind.ISSUE, 42))
                store.finish_run(self.keys[0], job.id, status=JobStatus.FAILED)

    def test_inventory_is_complete_private_and_preserves_recovery_counters(self):
        root = self.settings.data_dir / "conversations"
        with Store(root) as store:
            job = self.job(store, self.keys[0])
            store.create(self.keys[1])
        with Store(root) as store:
            self.assertEqual(store.keys(), self.keys)
            record = store.recover(self.keys[0])
            self.assertEqual(record.jobs[0].status, JobStatus.INTERRUPTED)
            self.assertEqual(record.jobs[0].turns, 1)
            self.assertEqual(record.jobs[0].expires_at, job.expires_at)
            (root / "foreign").symlink_to(self.root)
            with self.assertRaises(StoreError):
                store.keys()

    def test_private_config_no_env_expansion_and_no_target_selector(self):
        raw = b'''
[gitlab]
url = "https://gitlab.example"
token = "FAKE"
projects = [1, 2]
[agent]
username = "bot"
name = "support"
[llm]
api_key = "FAKE"
model = "test/model"
budget_usd = "0.01"
language = "fr"
criteria = []
dedicated = true
synthetic = true
[service]
data_dir = "state"
checkout_dir = "checkouts"
output_dir = "results"
interval_seconds = 30
backoff_initial = 2
backoff_max = 60
'''
        settings = parse_daemon_config(raw, base=self.root)
        self.assertEqual(settings.gitlab.projects, (1, 2))
        path = self.root / "config.toml"
        path.write_bytes(raw)
        path.chmod(0o600)
        self.assertEqual(load_daemon_config(path), settings)
        path.chmod(0o644)
        with self.assertRaises(ConfigError):
            load_daemon_config(path)
        with self.assertRaises(ConfigError):
            parse_daemon_config(raw.replace(b'projects = [1, 2]', b'projects = [1, 2]\nmr_iid = 42'),
                                base=self.root)
        with self.assertRaises(ConfigError):
            parse_daemon_config(raw.replace(b'synthetic = true', b'synthetic = false'), base=self.root)

    def test_storage_roots_must_not_overlap(self):
        with self.assertRaises(ConfigError):
            replace(self.settings, checkout_dir=self.settings.data_dir / "checkout")
        with self.assertRaises(ConfigError):
            replace(self.settings, output_dir=self.settings.data_dir)
