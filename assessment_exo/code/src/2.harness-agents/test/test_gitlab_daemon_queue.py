"""Bascule SQLite et coupures de processus sur HTTP synthétique uniquement."""
from contextlib import closing, redirect_stderr, redirect_stdout
from dataclasses import replace
from datetime import datetime, timezone
from decimal import Decimal
import fcntl
import io
import json
import os
from pathlib import Path
import shutil
import sqlite3
import stat
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from support_e3 import APP
from daemon_fixtures import (
    Clock, DaemonHTTP, SyntheticRepository, key, read_database, read_lines, reservations,
    review_final, scope_registry, settings,
)
from gitlab_collect import GitLabReader, ReadResponse
from gitlab_daemon import serve_daemon
from gitlab_jobs import load_daemon_prompt
from gitlab_live import LiveError
from gitlab_policy import Action, Kind
from gitlab_queue import DB_NAME, FINANCIAL_STOPS, RECEIPT_BYTES, SQLiteQueue, _require_novelty, novelty_id
from gitlab_queue_admission import admit_project
from gitlab_queue_types import Failed, Interrupted, Pending, Prepared, ResultReady
from gitlab_store import StoreError


class DurableQueueTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(dir="/tmp/opencode")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        registry = scope_registry(self.root)
        registry.start()
        self.addCleanup(registry.stop)
        self.settings = settings(self.root)
        self.http = DaemonHTTP()
        self.clock = Clock()
        guard = patch("gitlab_live.HTTPS.request", side_effect=AssertionError("Real HTTP forbidden"))
        guard.start()
        self.addCleanup(guard.stop)

    def serve(self, *, fetcher=None):
        return serve_daemon(self.settings, http=self.http, clock=self.clock,
                            wait=self.clock.wait, max_cycles=1, fetcher=fetcher)

    def crash(self, phase, *, initialize=True):
        script = """
import os
from pathlib import Path
import sys
from unittest.mock import patch
sys.path[:0] = sys.argv[1:3]
from daemon_fixtures import Clock, DaemonHTTP, scope_registry, settings
from gitlab_daemon import serve_daemon
import gitlab_queue
from gitlab_queue import SQLiteQueue
root, phase = Path(sys.argv[3]), sys.argv[4]
http, clock = DaemonHTTP(), Clock()
config = settings(root)
if sys.argv[5] == "init":
    with scope_registry(root):
        SQLiteQueue.initialize_new_scope(config)
for iid in (42, 43):
    http.add(iid=iid)
if phase in {"post", "before-post"}:
    http.new_note(body="@support_bot précision ?")
if phase == "commit":
    original = SQLiteQueue.advance_cursor
    def cut(self, *args):
        original(self, *args)
        os._exit(77)  # Les INSERT et le curseur n'ont pas été commités.
    boundary = patch.object(SQLiteQueue, "advance_cursor", cut)
elif phase == "claim":
    boundary = patch("gitlab_daemon.process_job", side_effect=lambda *_a, **_k: os._exit(77))
elif phase == "before-post":
    original = SQLiteQueue.reserve_inference
    def cut(self, *args):
        assert original(self, *args) is True
        assert not http.posts
        os._exit(77)
    boundary = patch.object(SQLiteQueue, "reserve_inference", cut)
elif phase == "before-reservation-commit":
    original = gitlab_queue._advance_scope
    def cut(mark):
        original(mark)
        assert not http.posts
        os._exit(77)
    boundary = patch.object(gitlab_queue, "_advance_scope", cut)
else:
    http.post_hook = lambda *_: os._exit(77)  # Réservation commitée, aucun reçu.
    boundary = patch("gitlab_agent.main")
with boundary, scope_registry(root), \
        patch("gitlab_live.HTTPS.request", side_effect=AssertionError("Real HTTP forbidden")):
    serve_daemon(config, http=http, clock=clock, wait=clock.wait, max_cycles=1)
"""
        run = subprocess.run([sys.executable, "-I", "-B", "-c", script, str(APP),
                              str(Path(__file__).parent), str(self.root), phase,
                              "init" if initialize else "existing"],
                             timeout=15, capture_output=True, text=True)
        self.assertEqual(run.returncode, 77, run.stderr)

    def test_process_crash_rolls_back_a_project_batch_and_cursor(self):
        self.crash("commit")
        with SQLiteQueue(self.settings) as store:
            self.assertEqual(store.keys(), ())
            self.assertEqual(store.pending(), ())
            self.assertIsNone(store.cursor(store.instance, 1))
            self.assertEqual(store.reserved(), 0)

    def test_process_crash_after_batch_keeps_the_whole_queue_in_order(self):
        self.crash("claim")
        with SQLiteQueue(self.settings) as store:
            order = store.pending()
            self.assertEqual([k.iid for k, _ in order], [42, 43])
            self.assertIsNotNone(store.cursor(store.instance, 1))
            for k, job_id in order:
                self.assertIsInstance(store.job(k, job_id).state, Pending)
        for iid in (42, 43):
            self.http.add(iid=iid)
        self.assertEqual(self.serve(), "cycle_limit")
        self.assertEqual([json.loads(row["messages"][1]["content"])["snapshot"]["iid"]
                          for row in self.http.requests], [42, 43])
        with SQLiteQueue(self.settings) as store:
            self.assertEqual(store.pending(), ())
            for k, job_id in order:
                self.assertIsInstance(store.job(k, job_id).state, Prepared)

    def test_transient_collection_failure_does_not_let_a_later_project_pass(self):
        self.settings = settings(self.root, projects=(1, 2))
        SQLiteQueue.initialize_new_scope(self.settings)
        self.http.add(project=1, iid=42)
        reader = GitLabReader(self.http.gitlab, self.settings.read_limits)
        with SQLiteQueue(self.settings) as store:
            collected = reader.collect_project(store.instance, 1)
            admit_project(store, 1, collected, store.now(), load_daemon_prompt)
            oldest, = store.pending()
            first_cursor = store.cursor(store.instance, 1)
            self.assertIsNotNone(first_cursor)
        self.http.add(project=2, iid=43)

        def get(path, *_):
            if path == "/projects/1/issues":
                return ReadResponse(429, b"", {})

        self.http.get_hook = get
        events = []
        self.assertEqual(serve_daemon(self.settings, http=self.http, clock=self.clock, wait=self.clock.wait,
                                      max_cycles=1, on_cycle=lambda _, event: events.append(event)), "cycle_limit")
        self.assertEqual(events[0]["code"], "read:rate_limit")
        self.assertEqual(len(self.http.posts), 0)
        with SQLiteQueue(self.settings) as store:
            pending = store.pending()
            self.assertEqual([target for target, _ in pending], [key(), key(project=2, iid=43)])
            self.assertEqual(pending[0], oldest)
            self.assertEqual(store.cursor(store.instance, 1), first_cursor)
            self.assertIsNotNone(store.cursor(store.instance, 2))
            for target, job_id in pending:
                job = store.job(target, job_id)
                self.assertIsInstance(job.state, Pending)
                self.assertEqual((job.attempts, job.turns), (0, 0))
            self.assertEqual(store.reserved(), 0)

        self.http.get_hook = None
        self.assertEqual(self.serve(), "cycle_limit")
        snapshots = [json.loads(row["messages"][1]["content"])["snapshot"] for row in self.http.requests]
        self.assertEqual([(snapshot["project"], snapshot["iid"]) for snapshot in snapshots], [(1, 42), (2, 43)])
        with SQLiteQueue(self.settings) as store:
            self.assertEqual(store.pending(), ())
            for target, job_id in pending:
                self.assertIsInstance(store.job(target, job_id).state, Prepared)

    def test_incompatible_head_stays_deferred_during_project_collection_failure(self):
        self.settings = settings(self.root, projects=(1, 2))
        SQLiteQueue.initialize_new_scope(self.settings)
        self.http.add(project=1, iid=42)
        reader = GitLabReader(self.http.gitlab, self.settings.read_limits)

        def old_prompt(kind, action):
            prompt = load_daemon_prompt(kind, action)
            return replace(prompt, text=prompt.text + "\nAncienne version synthétique.")

        with SQLiteQueue(self.settings) as store:
            collected = reader.collect_project(store.instance, 1)
            admit_project(store, 1, collected, store.now(), old_prompt)
            _, job_id = store.pending()[0]
            oldest = store.job(key(), job_id)
        with self.assertLogs("gitlab_daemon", "WARNING"):
            self.assertEqual(self.serve(), "cycle_limit")
        self.assertEqual(len(self.http.posts), 0)

        def get(path, *_):
            if path == "/projects/1/issues":
                return ReadResponse(429, b"", {})

        self.http.get_hook = get
        self.http.add(project=2, iid=43)
        with self.assertLogs("gitlab_daemon", "WARNING") as logs:
            self.assertEqual(self.serve(), "cycle_limit")
        self.assertIn("version du prompt incompatible", "\n".join(logs.output))
        self.assertEqual(len(self.http.posts), 1)
        snapshot = json.loads(self.http.requests[0]["messages"][1]["content"])["snapshot"]
        self.assertEqual((snapshot["project"], snapshot["iid"]), (2, 43))
        with SQLiteQueue(self.settings) as store:
            self.assertEqual(store.job(key(), job_id), oldest)
            self.assertIsInstance(store.load(key(project=2, iid=43)).jobs[0].state, Prepared)
        self.assertNotIn(job_id, [reservation.job_id for reservation in reservations(self.settings.data_dir)])

    def test_process_crash_after_reservation_before_dispatch_never_replays_the_active_job(self):
        self.crash("before-post")
        path = self.settings.data_dir / DB_NAME
        with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as observer:
            reservations = observer.execute("SELECT job_id,turn FROM budget_reservations").fetchall()
            self.assertEqual(len(reservations), 1)
            self.assertEqual(observer.execute("SELECT * FROM budget_receipts").fetchall(), [])
        for iid in (42, 43):
            self.http.add(iid=iid)
        self.http.new_note(body="@support_bot précision ?")
        self.assertEqual(self.serve(), "cycle_limit")
        self.assertEqual(len(self.http.posts), 1)
        with SQLiteQueue(self.settings) as store:
            job, = store.load(key()).jobs
            self.assertIsInstance(job.state, Interrupted)
            self.assertEqual((job.id, job.turns), reservations[0])
            self.assertFalse(store.load(key()).history.handled)
            self.assertIsInstance(store.load(key(iid=43)).jobs[0].state, Prepared)
        self.http.gitlab.resources[1, "issues", 42]["updated_at"] = "2026-11-19T13:42:00+00:00"
        self.assertEqual(self.serve(), "cycle_limit")
        self.assertEqual(len(self.http.posts), 1, "La même mention ne doit pas rejouer sous un nouvel ID.")
        self.http.new_note(number=3, body="@support_bot autre question ?")
        self.assertEqual(self.serve(), "cycle_limit")
        self.assertEqual(len(self.http.posts), 2)
        with SQLiteQueue(self.settings) as store:
            self.assertEqual(len(store.load(key()).jobs), 2)
            self.assertIsInstance(store.load(key()).jobs[-1].state, Prepared)

    def test_ordinary_restart_refuses_invalid_running_deadline_without_mutation(self):
        self.crash("before-post")
        reserved, = reservations(self.settings.data_dir)
        signal, = (self.root / ".scope-registry" / FINANCIAL_STOPS).iterdir()
        self.assertEqual(signal.read_bytes(), b"ok")
        path = self.settings.data_dir / DB_NAME
        with closing(sqlite3.connect(path)) as db, db:
            db.execute("UPDATE jobs SET deadline='invalid' WHERE id=?", (reserved.job_id,))
        before = path.read_bytes()
        self.http.add()
        self.http.add(iid=43)
        self.http.new_note(body="@support_bot précision ?")
        with self.assertRaisesRegex(StoreError, "Horodatage de la file invalide"):
            self.serve()
        self.assertEqual(self.http.calls, [])
        self.assertEqual(path.read_bytes(), before)
        self.assertEqual(signal.read_bytes(), b"ok")
        self.assertEqual(reservations(self.settings.data_dir), [reserved])

    def test_process_crash_during_post_blocks_restart_while_settlement_is_pending(self):
        self.crash("post")
        reserved, = reservations(self.settings.data_dir)
        signal, = (self.root / ".scope-registry" / FINANCIAL_STOPS).iterdir()
        settlement = signal.read_bytes()
        self.assertTrue(settlement.startswith(b"pending:"))
        with read_database(self.settings.data_dir) as db:
            self.assertEqual(db.execute("SELECT status FROM jobs ORDER BY seq").fetchall(),
                             [("running",), ("pending",)])
            self.assertEqual(db.execute("SELECT COUNT(*) FROM budget_receipts").fetchone(), (0,))
        self.http.add()
        self.settings.output_dir.rmdir()
        with self.assertRaisesRegex(StoreError, "Règlement financier en attente"):
            self.serve()
        self.assertFalse(self.settings.output_dir.exists())
        self.assertEqual(self.http.calls, [])
        self.assertEqual(reservations(self.settings.data_dir), [reserved])
        self.assertEqual(signal.read_bytes(), settlement)
        with read_database(self.settings.data_dir) as db:
            self.assertEqual(db.execute("SELECT status,deadline,turns,attempts FROM jobs ORDER BY seq").fetchall(),
                             [("interrupted", None, 1, 1), ("pending", None, 0, 0)])
            self.assertEqual(db.execute("SELECT COUNT(*) FROM budget_receipts").fetchone(), (0,))
            self.assertEqual(db.execute("SELECT COUNT(*) FROM handled_events").fetchone(), (0,))
        with self.assertRaisesRegex(StoreError, "Règlement financier en attente"):
            self.serve()
        self.assertEqual(self.http.calls, [])
        self.assertEqual(signal.read_bytes(), settlement)

    def test_financial_signal_for_another_turn_refuses_recovery_without_http(self):
        self.crash("post")
        reserved, = reservations(self.settings.data_dir)
        signal, = (self.root / ".scope-registry" / FINANCIAL_STOPS).iterdir()
        self.http.add()
        for prefix in ("pending", "stopped:overrun"):
            with self.subTest(prefix=prefix):
                signal.write_text(f"{prefix}:{reserved.job_id}:{reserved.turn + 1}", encoding="ascii")
                with self.assertRaisesRegex(StoreError, "hors du tour enregistré"):
                    self.serve()
                self.assertEqual(self.http.calls, [])
                self.assertEqual(reservations(self.settings.data_dir), [reserved])
                with read_database(self.settings.data_dir) as db:
                    self.assertEqual(db.execute("SELECT status FROM jobs ORDER BY seq").fetchall(),
                                     [("running",), ("pending",)])

    def test_normal_start_with_new_paths_cannot_reset_a_committed_reservation(self):
        self.crash("before-post")
        original = reservations(self.settings.data_dir)
        self.assertEqual(len(original), 1)
        self.assertGreater(original[0].amount, 0)
        with read_database(self.settings.data_dir) as db:
            self.assertEqual(db.execute("SELECT status,turns FROM jobs WHERE id=?",
                                        (original[0].job_id,)).fetchone(), ("running", 1))
            self.assertEqual(db.execute("SELECT COUNT(*) FROM budget_receipts").fetchone(), (0,))
        self.assertEqual(list(self.settings.output_dir.iterdir()), [])
        self.assertEqual(list(self.settings.checkout_dir.iterdir()), [])

        fresh = self.root / "new"
        moved = replace(self.settings, data_dir=fresh / "data", output_dir=fresh / "reports",
                        checkout_dir=fresh / "checkouts")
        self.http.add()
        with self.assertRaisesRegex(StoreError, "initialis"):
            serve_daemon(moved, http=self.http, clock=self.clock, wait=self.clock.wait, max_cycles=1)
        self.assertEqual(self.http.calls, [])
        self.assertFalse(fresh.exists())
        for path in (moved.data_dir, moved.output_dir, moved.checkout_dir):
            path.mkdir(parents=True, mode=0o700)
        with self.assertRaisesRegex(StoreError, "initialis"):
            serve_daemon(moved, http=self.http, clock=self.clock, wait=self.clock.wait, max_cycles=1)
        self.assertEqual(self.http.calls, [])
        for path in (moved.data_dir, moved.output_dir, moved.checkout_dir):
            self.assertEqual(list(path.iterdir()), [])
        self.assertEqual(reservations(self.settings.data_dir), original)

    def test_explicit_initialization_refuses_existing_scope_on_three_new_paths(self):
        from gitlab_agent import main

        self.crash("before-post")
        original = reservations(self.settings.data_dir)
        self.assertEqual(len(original), 1)
        self.assertGreater(original[0].amount, 0)
        fresh = self.root / "other-storage"
        moved = replace(self.settings, data_dir=fresh / "data", output_dir=fresh / "reports",
                        checkout_dir=fresh / "checkouts")
        moved.output_dir.mkdir(mode=0o700, parents=True)
        with patch("gitlab_agent.load_daemon_config", return_value=moved), \
                patch("gitlab_live.HTTPS.request", side_effect=SystemExit("HTTP interdit")) as http, \
                redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
            code = main(["--init"])
        self.assertEqual(code, 2)
        http.assert_not_called()
        self.assertFalse((moved.data_dir / DB_NAME).exists())
        self.assertEqual(reservations(self.settings.data_dir), original)

        new_scope = replace(moved, gitlab=replace(moved.gitlab, projects=(2,)), api_key="OTHER_FAKE_KEY")
        for incompatible in (
            replace(moved, api_key=new_scope.api_key),
            replace(new_scope, api_key=moved.api_key),
        ):
            with self.assertRaisesRegex(StoreError, "déjà initialisé"):
                SQLiteQueue.initialize_new_scope(incompatible)
            self.assertFalse((moved.data_dir / DB_NAME).exists())
        with patch("gitlab_agent.load_daemon_config", return_value=new_scope), \
                patch("gitlab_live.HTTPS.request", side_effect=SystemExit("HTTP interdit")) as http, \
                redirect_stdout(io.StringIO()):
            self.assertEqual(main(["--init"]), 0)
        http.assert_not_called()
        with SQLiteQueue(new_scope) as store:
            self.assertEqual(store.keys(), ())
            self.assertEqual(store.reserved(), 0)

    def test_existing_database_without_its_scope_marker_stops_before_http(self):
        SQLiteQueue.initialize_new_scope(self.settings)
        marker, = (entry for entry in (self.root / ".scope-registry").iterdir() if entry.is_file())
        marker.rename(self.root / "retained-scope-marker")
        self.http.add()
        with self.assertRaisesRegex(StoreError, "Repère de périmètre absent"):
            self.serve()
        self.assertEqual(self.http.calls, [])
        self.assertTrue((self.settings.data_dir / DB_NAME).is_file())

    def test_replacement_database_at_registered_path_stops_before_http(self):
        self.crash("before-post")
        retained = self.root / "retained-state"
        self.settings.data_dir.rename(retained)
        reserved = reservations(retained)
        self.assertEqual(len(reserved), 1)
        alternate = self.root / "separate-account"
        alternate.mkdir()
        # Même configuration et même chemin, mais une initialisation indépendante.
        with scope_registry(alternate):
            SQLiteQueue.initialize_new_scope(self.settings)
        self.assertEqual(reservations(self.settings.data_dir), [])
        self.http.add()
        with self.assertRaisesRegex(StoreError, "identifiant d.initialisation"):
            self.serve()
        self.assertEqual(self.http.calls, [])
        self.assertEqual(reservations(retained), reserved)

    def test_restored_empty_backup_of_same_database_stops_before_http(self):
        SQLiteQueue.initialize_new_scope(self.settings)
        path = self.settings.data_dir / DB_NAME
        backup = self.root / "initial.sqlite3"
        shutil.copyfile(path, backup)

        self.crash("before-post", initialize=False)
        reserved = reservations(self.settings.data_dir)
        self.assertEqual(len(reserved), 1)
        self.assertGreater(reserved[0].amount, 0)
        with read_database(self.settings.data_dir) as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM budget_receipts").fetchone(), (0,))

        retained = self.root / "retained.sqlite3"
        shutil.copyfile(path, retained)
        shutil.copyfile(backup, path)
        self.assertEqual(reservations(self.settings.data_dir), [])
        self.http.add()
        with self.assertRaisesRegex(StoreError, "Réservations SQLite.*repère"):
            self.serve()
        self.assertEqual(self.http.calls, [])
        self.assertEqual(path.read_bytes(), backup.read_bytes())
        self.assertEqual(reservations(self.settings.data_dir), [])

        # Remettre la version actuelle rend de nouveau l'état financier lisible.
        shutil.copyfile(retained, path)
        with SQLiteQueue(self.settings) as store:
            self.assertEqual(store.reserved(), reserved[0].amount)

    def test_process_crash_between_registry_and_reservation_commit_blocks_restart(self):
        self.crash("before-reservation-commit")
        self.assertEqual(reservations(self.settings.data_dir), [])
        self.http.add()
        with self.assertRaisesRegex(StoreError, "Réservations SQLite.*repère"):
            self.serve()
        self.assertEqual(self.http.calls, [])

    def test_restoring_backup_without_overrun_receipt_cannot_clear_financial_stop(self):
        SQLiteQueue.initialize_new_scope(self.settings)
        path = self.settings.data_dir / DB_NAME
        backup = self.root / "reserved.sqlite3"
        self.http.add()
        self.http.cost = "0.9"

        registry = os.open(self.root / ".scope-registry", os.O_RDONLY | os.O_DIRECTORY)
        try:
            def save_before_receipt(*_):
                with read_database(self.settings.data_dir) as source, \
                        closing(sqlite3.connect(backup)) as target:
                    source.backup(target)
                # Une autre initialisation ne doit pas empêcher de noter le blocage.
                fcntl.flock(registry, fcntl.LOCK_EX | fcntl.LOCK_NB)

            self.http.post_hook = save_before_receipt
            with self.assertRaisesRegex(LiveError, "Coût déclaré supérieur"):
                self.serve()
        finally:
            os.close(registry)
        self.assertEqual(len(self.http.posts), 1)
        reserved, = reservations(self.settings.data_dir)
        self.assertLess(reserved.amount, Decimal(self.http.cost))
        with read_database(self.settings.data_dir) as db:
            self.assertEqual(db.execute("SELECT report_json FROM budget_receipts").fetchall(),
                             [('{"cost":"0.9"}',)])

        shutil.copyfile(backup, path)
        self.assertEqual(reservations(self.settings.data_dir), [reserved])
        with read_database(self.settings.data_dir) as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM budget_receipts").fetchone(), (0,))
        calls = self.http.calls.copy()
        with self.assertRaisesRegex(LiveError, "Coût déclaré supérieur"):
            self.serve()
        self.assertEqual(self.http.calls, calls)
        self.assertEqual(reservations(self.settings.data_dir), [reserved])
        with read_database(self.settings.data_dir) as db:
            self.assertEqual(db.execute("SELECT status,deadline FROM jobs").fetchall(), [("interrupted", None)])
            self.assertEqual(db.execute("SELECT COUNT(*) FROM budget_receipts").fetchone(), (0,))

    def test_financial_stop_survives_sqlite_receipt_write_failure(self):
        SQLiteQueue.initialize_new_scope(self.settings)
        with SQLiteQueue(self.settings) as store, store.transaction():
            store.db().execute("""CREATE TRIGGER deny_receipt BEFORE INSERT ON budget_receipts
                                  BEGIN SELECT RAISE(ABORT, 'synthetic failure'); END""")
        self.http.add()
        self.http.cost = "0.9"
        with self.assertRaises(StoreError):
            self.serve()
        self.assertEqual(len(self.http.posts), 1)
        reserved, = reservations(self.settings.data_dir)
        signal, = (self.root / ".scope-registry" / FINANCIAL_STOPS).iterdir()
        stopped = signal.read_bytes()
        self.assertEqual(stopped, f"stopped:overrun:{reserved.job_id}:{reserved.turn}".encode("ascii"))
        with read_database(self.settings.data_dir) as db:
            self.assertEqual(db.execute("SELECT status FROM jobs").fetchall(), [("running",)])
            self.assertEqual(db.execute("SELECT COUNT(*) FROM budget_receipts").fetchone(), (0,))
        self.settings.output_dir.rmdir()
        calls = self.http.calls.copy()
        for _ in range(2):
            with self.assertRaisesRegex(LiveError, "Coût déclaré supérieur"):
                self.serve()
            self.assertEqual(self.http.calls, calls)
            self.assertEqual(reservations(self.settings.data_dir), [reserved])
            self.assertEqual(signal.read_bytes(), stopped)
            with read_database(self.settings.data_dir) as db:
                self.assertEqual(db.execute("SELECT status,deadline,turns,attempts FROM jobs").fetchall(),
                                 [("interrupted", None, 1, 1)])
                self.assertEqual(db.execute("SELECT COUNT(*) FROM budget_receipts").fetchone(), (0,))
                self.assertEqual(db.execute("SELECT COUNT(*) FROM handled_events").fetchone(), (0,))

    def test_documented_invalid_cost_recovers_only_the_local_job(self):
        SQLiteQueue.initialize_new_scope(self.settings)
        self.http.add()
        self.http.add(iid=43)
        self.http.cost = "1.01"  # Hors bornes du journal SQLite : reçu d'anomalie.
        with self.assertRaisesRegex(LiveError, "Coût déclaré invalide"):
            self.serve()
        self.assertEqual(len(self.http.posts), 1)
        reserved, = reservations(self.settings.data_dir)
        signal, = (self.root / ".scope-registry" / FINANCIAL_STOPS).iterdir()
        stopped = f"stopped:invalid_cost:{reserved.job_id}:{reserved.turn}".encode("ascii")
        self.assertEqual(signal.read_bytes(), stopped)
        receipts = [(reserved.job_id, reserved.turn, '{"anomaly":"invalid_cost"}')]
        with read_database(self.settings.data_dir) as db:
            self.assertEqual(db.execute("SELECT status FROM jobs ORDER BY seq").fetchall(),
                             [("running",), ("pending",)])
            self.assertEqual(db.execute("SELECT job_id,turn,report_json FROM budget_receipts").fetchall(), receipts)
        calls = self.http.calls.copy()
        for _ in range(2):
            with self.assertRaisesRegex(LiveError, "Coût déclaré invalide"):
                self.serve()
            self.assertEqual(self.http.calls, calls)
            self.assertEqual(signal.read_bytes(), stopped)
            self.assertEqual(reservations(self.settings.data_dir), [reserved])
            with read_database(self.settings.data_dir) as db:
                self.assertEqual(db.execute("SELECT status,deadline,turns FROM jobs ORDER BY seq").fetchall(),
                                 [("interrupted", None, reserved.turn), ("pending", None, 0)])
                self.assertEqual(db.execute("SELECT job_id,turn,report_json FROM budget_receipts").fetchall(),
                                 receipts)
                self.assertEqual(db.execute("SELECT COUNT(*) FROM handled_events").fetchone(), (0,))

    def test_corrupt_receipt_or_conflicting_stop_refuses_job_recovery(self):
        self.crash("post")
        reserved, = reservations(self.settings.data_dir)
        signal, = (self.root / ".scope-registry" / FINANCIAL_STOPS).iterdir()
        self.http.add()
        for reason, receipt, diagnostic in (
            ("invalid_cost", '{"anomaly":"invalid_cost","cost":"0.9"}', "Coût déclaré invalide"),
            ("invalid_cost", '{"anomaly":"other","anomaly":"invalid_cost"}', "Coût déclaré invalide"),
            ("invalid_cost", '{"anomaly":"other"}', "Coût déclaré invalide"),
            ("overrun", '{"anomaly":"invalid_cost"}', "Coût déclaré invalide"),
            ("overrun", '{"cost":"0","cost":"0.9"}', "Coût déclaré invalide"),
            ("invalid_cost", '{"cost":"0"}', "Reçu et signal d'arrêt financier contradictoires"),
        ):
            with self.subTest(reason=reason, receipt=receipt):
                signal.write_text(f"stopped:{reason}:{reserved.job_id}:{reserved.turn}", encoding="ascii")
                with closing(sqlite3.connect(self.settings.data_dir / DB_NAME)) as db, db:
                    db.execute("INSERT OR REPLACE INTO budget_receipts VALUES (?,?,?)",
                               (reserved.job_id, reserved.turn, receipt))
                with self.assertRaisesRegex(LiveError, diagnostic):
                    self.serve()
                self.assertEqual(self.http.calls, [])
                with read_database(self.settings.data_dir) as db:
                    self.assertEqual(db.execute("SELECT status FROM jobs ORDER BY seq").fetchall(),
                                     [("running",), ("pending",)])

    def test_documented_invalid_cost_does_not_hide_a_conflicting_reservation(self):
        self.crash("post")
        reserved, = reservations(self.settings.data_dir)
        signal, = (self.root / ".scope-registry" / FINANCIAL_STOPS).iterdir()
        signal.write_text(f"stopped:invalid_cost:{reserved.job_id}:{reserved.turn}", encoding="ascii")
        with closing(sqlite3.connect(self.settings.data_dir / DB_NAME)) as db, db:
            amount, report = db.execute("SELECT reserved_usd, report_json FROM budget_reservations").fetchone()
            self.assertNotEqual(Decimal(amount), Decimal("0"))
            db.execute("UPDATE budget_reservations SET report_json=?", ('{"reserved_usd":"0",' + report[1:],))
            db.execute("INSERT INTO budget_receipts VALUES (?,?,?)",
                       (reserved.job_id, reserved.turn, '{"anomaly":"invalid_cost"}'))
        with self.assertRaisesRegex(LiveError, "Journal financier SQLite incohérent"):
            self.serve()
        self.assertEqual(self.http.calls, [])
        with read_database(self.settings.data_dir) as db:
            self.assertEqual(db.execute("SELECT status FROM jobs ORDER BY seq").fetchall(),
                             [("running",), ("pending",)])

    def test_financial_stop_does_not_recover_a_job_with_an_invalid_deadline(self):
        self.crash("post")
        reserved, = reservations(self.settings.data_dir)
        signal, = (self.root / ".scope-registry" / FINANCIAL_STOPS).iterdir()
        signal.write_text(f"stopped:overrun:{reserved.job_id}:{reserved.turn}", encoding="ascii")
        with closing(sqlite3.connect(self.settings.data_dir / DB_NAME)) as db, db:
            db.execute("UPDATE jobs SET deadline='invalid' WHERE id=?", (reserved.job_id,))
        with self.assertRaisesRegex(StoreError, "Horodatage de la file invalide"):
            self.serve()
        self.assertEqual(self.http.calls, [])
        self.assertEqual(reservations(self.settings.data_dir), [reserved])
        with read_database(self.settings.data_dir) as db:
            self.assertEqual(db.execute("SELECT status,deadline FROM jobs WHERE id=?",
                                        (reserved.job_id,)).fetchone(), ("running", "invalid"))

    def test_restoring_backup_after_signal_write_failure_still_blocks_http(self):
        import gitlab_queue

        SQLiteQueue.initialize_new_scope(self.settings)
        self.http.add()
        self.http.cost = "0.9"
        backup = self.root / "before-receipt.sqlite3"
        path = self.settings.data_dir / DB_NAME
        write = gitlab_queue._replace_private_file

        def fail_overrun_signal(directory, name, raw):
            if raw.startswith(b"stopped:overrun:"):
                raise OSError("synthetic signal write failure")
            write(directory, name, raw)

        def save_before_receipt(*_):
            with read_database(self.settings.data_dir) as source, \
                    closing(sqlite3.connect(backup)) as target:
                source.backup(target)

        self.http.post_hook = save_before_receipt
        with patch.object(gitlab_queue, "_replace_private_file", side_effect=fail_overrun_signal), \
                self.assertRaisesRegex(StoreError, "Signal d'arrêt financier"):
            self.serve()
        self.assertEqual(len(self.http.posts), 1)
        reserved = reservations(self.settings.data_dir)
        self.assertEqual(len(reserved), 1)
        with read_database(self.settings.data_dir) as db:
            self.assertEqual(db.execute("SELECT report_json FROM budget_receipts").fetchall(),
                             [('{"cost":"0.9"}',)])
        shutil.copyfile(backup, path)
        self.assertEqual(reservations(self.settings.data_dir), reserved)
        calls = self.http.calls.copy()
        with self.assertRaisesRegex(StoreError, "Règlement financier en attente"):
            self.serve()
        self.assertEqual(self.http.calls, calls)
        self.assertEqual(reservations(self.settings.data_dir), reserved)
        with read_database(self.settings.data_dir) as db:
            self.assertEqual(db.execute("SELECT status,deadline FROM jobs").fetchall(), [("interrupted", None)])
            self.assertEqual(db.execute("SELECT COUNT(*) FROM budget_receipts").fetchone(), (0,))

    def test_missing_financial_signal_is_not_recreated_on_startup(self):
        SQLiteQueue.initialize_new_scope(self.settings)
        stop, = (self.root / ".scope-registry" / FINANCIAL_STOPS).iterdir()
        stop.rename(self.root / "retained-financial-signal")
        self.http.add()
        with self.assertRaisesRegex(StoreError, "Signal d'arrêt financier absent"):
            self.serve()
        self.assertEqual(self.http.calls, [])
        self.assertFalse(stop.exists())

    def test_nonprivate_financial_directory_during_post_stops_before_more_http(self):
        SQLiteQueue.initialize_new_scope(self.settings)
        self.http.add(iid=42)
        self.http.add(iid=43)
        self.http.cost = "0.9"
        directory = self.root / ".scope-registry" / FINANCIAL_STOPS
        calls_at_post = []

        def change_permissions(*_):
            calls_at_post.extend(self.http.calls)
            directory.chmod(0o755)

        self.http.post_hook = change_permissions
        try:
            with self.assertRaisesRegex(StoreError, "Signal d'arrêt financier"):
                self.serve()
        finally:
            directory.chmod(0o700)
        self.assertEqual(len(self.http.posts), 1)
        self.assertEqual(self.http.calls, calls_at_post)
        reserved, = reservations(self.settings.data_dir)
        signal, = directory.iterdir()
        pending = signal.read_bytes()
        self.assertEqual(pending, f"pending:{reserved.job_id}:{reserved.turn}".encode("ascii"))
        receipt = (reserved.job_id, reserved.turn, '{"cost":"0.9"}')
        with read_database(self.settings.data_dir) as db:
            self.assertEqual(db.execute("SELECT job_id,turn,report_json FROM budget_receipts").fetchall(),
                             [receipt])
            before = db.execute("SELECT status,deadline FROM jobs ORDER BY seq").fetchall()
            self.assertEqual([status for status, _ in before], ["running", "pending"])
            self.assertIsNotNone(before[0][1])
        for _ in range(2):
            with self.assertRaisesRegex(LiveError, "Coût déclaré supérieur"):
                self.serve()
            self.assertEqual(self.http.calls, calls_at_post)
            self.assertEqual(signal.read_bytes(), pending)
            self.assertEqual(reservations(self.settings.data_dir), [reserved])
            with read_database(self.settings.data_dir) as db:
                self.assertEqual(db.execute("SELECT id,status,deadline,turns,attempts FROM jobs WHERE id=?",
                                            (reserved.job_id,)).fetchone(),
                                 (reserved.job_id, "interrupted", None, reserved.turn, 1))
                self.assertEqual(db.execute("SELECT status,deadline FROM jobs ORDER BY seq").fetchall(),
                                 [("interrupted", None), before[1]])
                self.assertEqual(db.execute("SELECT job_id,turn,report_json FROM budget_receipts").fetchall(),
                                 [receipt])

    def test_documented_overrun_does_not_hide_a_turn_without_reservation(self):
        self.crash("post")
        reserved, = reservations(self.settings.data_dir)
        with closing(sqlite3.connect(self.settings.data_dir / DB_NAME)) as db, db:
            db.execute("INSERT INTO budget_receipts VALUES (?,?,?)",
                       (reserved.job_id, reserved.turn, '{"cost":"0.9"}'))
            db.execute("UPDATE jobs SET turns=1 WHERE status='pending'")
        self.http.add()
        with self.assertRaisesRegex(LiveError, "Tour sans réservation financière"):
            self.serve()
        self.assertEqual(self.http.calls, [])
        with read_database(self.settings.data_dir) as db:
            self.assertEqual(db.execute("SELECT status,turns FROM jobs ORDER BY seq").fetchall(),
                             [("running", 1), ("pending", 1)])

    def test_documented_overrun_does_not_hide_a_missing_earlier_receipt(self):
        self.crash("post")
        reserved, = reservations(self.settings.data_dir)
        registry = self.root / ".scope-registry"
        marker, = (entry for entry in registry.iterdir() if entry.is_file())
        profile = json.loads(marker.read_text(encoding="utf-8"))
        profile["reservations"] = 2
        marker.write_text(json.dumps(profile), encoding="utf-8")
        signal, = (registry / FINANCIAL_STOPS).iterdir()
        signal.write_text(f"pending:{reserved.job_id}:2", encoding="ascii")
        with closing(sqlite3.connect(self.settings.data_dir / DB_NAME)) as db, db:
            db.execute("UPDATE jobs SET turns=2 WHERE id=?", (reserved.job_id,))
            db.execute("""INSERT INTO budget_reservations(job_id,turn,reserved_usd,report_json)
                          SELECT job_id,2,reserved_usd,report_json FROM budget_reservations WHERE job_id=?""",
                       (reserved.job_id,))
            db.execute("INSERT INTO budget_receipts VALUES (?,?,?)", (reserved.job_id, 2, '{"cost":"0.9"}'))
        self.http.add()
        with self.assertRaisesRegex(LiveError, "Tour précédent sans reçu financier"):
            self.serve()
        self.assertEqual(self.http.calls, [])
        with read_database(self.settings.data_dir) as db:
            self.assertEqual(db.execute("SELECT status,turns FROM jobs ORDER BY seq").fetchall(),
                             [("running", 2), ("pending", 0)])

    def test_registered_data_path_cannot_be_claimed_by_another_scope(self):
        SQLiteQueue.initialize_new_scope(self.settings)
        self.settings.data_dir.rename(self.root / "retained-state")
        other = replace(self.settings, gitlab=replace(self.settings.gitlab, projects=(2,)),
                        api_key="OTHER_FAKE_KEY")
        with self.assertRaisesRegex(StoreError, "Chemin d.état déjà enregistré"):
            SQLiteQueue.initialize_new_scope(other)
        self.assertFalse((other.data_dir / DB_NAME).exists())
        SQLiteQueue.initialize_new_scope(replace(other, data_dir=self.root / "other-state"))

    def test_no_post_if_ledger_has_room_for_the_reservation_but_not_its_receipt(self):
        SQLiteQueue.initialize_new_scope(self.settings)
        self.http.add()
        original = SQLiteQueue._reserve_financial_space

        def almost_full(store, report):
            profile, = store.db().execute("SELECT body FROM budget_profile").fetchone()
            limit = len(profile.encode()) + len(report.encode()) + RECEIPT_BYTES - 1
            with patch("gitlab_queue.MAX_BYTES", limit):
                original(store, report)

        with patch.object(SQLiteQueue, "_reserve_financial_space", almost_full), \
                self.assertRaisesRegex(StoreError, "Capacité financière"):
            self.serve()
        self.assertEqual(self.http.posts, [])
        with SQLiteQueue(self.settings) as store:
            self.assertEqual(store.load(key()).jobs[0].turns, 0)
            self.assertEqual(store.reserved(), 0)

    def test_interrupted_mentioned_mr_audit_ignores_metadata_but_accepts_new_head(self):
        SQLiteQueue.initialize_new_scope(self.settings)
        repo = SyntheticRepository(self.root)
        repo.attach(self.http)
        mr = self.http.add(kind="merge_requests")
        self.http.new_note(kind="merge_requests", body="@support_bot peux-tu auditer ?")
        target = key(kind=Kind.MR_MAIN)
        seen_reservations = []

        def interrupt_after_reservation(*_):
            seen_reservations.extend(reservations(self.settings.data_dir))
            raise KeyboardInterrupt

        self.http.post_hook = interrupt_after_reservation
        self.assertEqual(self.serve(fetcher=repo.fetch), "cancelled")
        with SQLiteQueue(self.settings) as store:
            initial, = store.load(target).jobs
            self.assertIsInstance(initial.state, Interrupted)
            self.assertEqual((initial.action, initial.revision, initial.turns),
                             (Action.AUDIT, repo.head, 1))
            self.assertFalse(store.load(target).history.handled)
            reserved = store.reserved()
        self.assertEqual(len(seen_reservations), 1)

        self.http.post_hook = None
        mr["updated_at"] = "2026-11-19T13:42:00+00:00"
        self.assertEqual(self.serve(fetcher=repo.fetch), "cycle_limit")
        self.assertEqual(len(self.http.posts), 1, "Même note et même head : pas de second audit.")
        with SQLiteQueue(self.settings) as store:
            job, = store.load(target).jobs
            self.assertEqual(job.id, initial.id)
            self.assertEqual(store.reserved(), reserved)
            self.assertFalse(store.load(target).history.handled)

        mr["sha"] = repo.base
        mr["diff_refs"]["head_sha"] = repo.base  # Autre commit du même dépôt synthétique.
        self.assertEqual(self.serve(fetcher=repo.fetch), "cycle_limit")
        self.assertEqual(len(self.http.posts), 2)
        with SQLiteQueue(self.settings) as store:
            old, new = store.load(target).jobs
            self.assertEqual(old.id, initial.id)
            self.assertEqual((new.action, new.revision), (Action.AUDIT, repo.base))
            self.assertIsInstance(new.state, Prepared)
        self.assertEqual(self.http.remote_writes, [])

    def test_legacy_root_is_refused_before_any_http_without_touching_files(self):
        from gitlab_agent import main

        old = self.settings.data_dir / "conversations"
        old.mkdir(parents=True, mode=0o700)
        old.parent.chmod(0o700)
        path = old / "cursor.toml"
        path.write_bytes(b"historical synthetic fixture")
        with self.assertRaisesRegex(StoreError, "ancien état TOML"):
            self.serve()
        with patch("gitlab_agent.load_daemon_config", return_value=self.settings), \
                patch("gitlab_live.HTTPS.request", side_effect=AssertionError("HTTP interdit")) as http, \
                redirect_stderr(io.StringIO()):
            self.assertEqual(main(["--init"]), 2)
        http.assert_not_called()
        self.assertEqual(self.http.calls, [])
        self.assertEqual(path.read_bytes(), b"historical synthetic fixture")
        self.assertEqual(tuple(old.parent.iterdir()), (old,))

    def test_unregistered_toml_scope_is_refused_without_proof_on_three_new_paths(self):
        from gitlab_agent import main
        from gitlab_budget import SharedBudget
        from gitlab_store import Store

        legacy = self.settings.data_dir
        legacy.mkdir(mode=0o700)
        with Store(legacy / "conversations") as conversations, SharedBudget(self.settings, conversations) as budget:
            project, = self.settings.gitlab.projects
            conversations.advance_cursor(budget.key.instance, project, datetime(2026, 1, 1, tzinfo=timezone.utc), ())
        files = {p.relative_to(legacy): p.read_bytes() for p in legacy.rglob("*") if p.is_file()}
        self.assertIn(Path("conversations/cursor.toml"), files)
        self.assertTrue(any(p.parts[0] == "budget" and p.name == "state.toml" for p in files))
        self.assertFalse((self.root / ".scope-registry").exists())

        for mode, arguments in (("resume", []), ("init", ["--init"])):
            fresh = self.root / f"other-storage-{mode}"
            moved = replace(self.settings, data_dir=fresh / "data", output_dir=fresh / "reports",
                            checkout_dir=fresh / "checkouts")
            with self.subTest(mode=mode), patch("gitlab_agent.load_daemon_config", return_value=moved), \
                    patch("gitlab_queue._require_novelty", _require_novelty), \
                    patch("gitlab_queue._novelty_source", return_value=(self.root / "approvals", os.geteuid())), \
                    patch("gitlab_live.HTTPS.request", side_effect=AssertionError("HTTP interdit")) as http, \
                    redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()) as errors:
                self.assertFalse((self.root / ".scope-registry").exists())
                code = main(arguments)
                http.assert_not_called()
                self.assertEqual(
                    {p.relative_to(legacy): p.read_bytes() for p in legacy.rglob("*") if p.is_file()}, files)
                self.assertEqual((code, (moved.data_dir / DB_NAME).exists()), (2, False))
                self.assertFalse(fresh.exists())
                self.assertFalse((self.root / ".scope-registry").exists())
                if mode == "init":
                    self.assertEqual(errors.getvalue(),
                                     "Agent arrêté : attestation de nouveauté absente ou invalide.\n")

    def test_init_checks_approval_before_any_write_and_allows_exact_attested_scope(self):
        from gitlab_agent import main

        approvals = self.root / "approvals"
        approvals.mkdir(mode=0o700)
        permit = approvals / novelty_id(self.settings)
        evidence = b"icdc-e3-new-scope-v1\n"
        fresh = self.root / "new"
        moved = replace(self.settings, data_dir=fresh / "data", output_dir=fresh / "reports",
                        checkout_dir=fresh / "checkouts")
        registry = self.root / ".scope-registry"
        with patch("gitlab_agent.load_daemon_config", return_value=moved), \
                patch("gitlab_queue._require_novelty", _require_novelty), \
                patch("gitlab_queue._novelty_source", return_value=(approvals, os.geteuid())), \
                patch("gitlab_live.HTTPS.request", side_effect=AssertionError("HTTP interdit")) as http, \
                redirect_stdout(io.StringIO()):
            def reject():
                with redirect_stderr(io.StringIO()) as errors:
                    self.assertEqual(main(["--init"]), 2)
                self.assertFalse(fresh.exists() or registry.exists())
                http.assert_not_called()
                self.assertEqual(errors.getvalue(),
                                 "Agent arrêté : attestation de nouveauté absente ou invalide.\n")

            with patch("gitlab_queue.os.geteuid", return_value=os.geteuid() + 1):
                other_uid = novelty_id(moved)
            for label, proof_id in (
                ("different UID", other_uid),
                ("different instance", novelty_id(replace(
                    moved, gitlab=replace(moved.gitlab, url="https://other.example")))),
                ("different projects", novelty_id(replace(moved, gitlab=replace(moved.gitlab, projects=(1, 2))))),
                ("different key", novelty_id(replace(moved, api_key="OTHER_FAKE_KEY"))),
            ):
                other = approvals / proof_id
                with self.subTest(approval=label):
                    other.write_bytes(evidence)
                    try:
                        # Seul le périmètre doit différer, quel que soit le umask.
                        other.chmod(0o644)
                        reject()
                        self.assertEqual(other.read_bytes(), evidence)
                    finally:
                        other.unlink()
            other = approvals / "unrelated"
            other.write_bytes(evidence)
            other.chmod(0o644)
            permit.symlink_to(other)
            with self.subTest(approval="symbolic link"):
                reject()
            permit.unlink()
            permit.write_bytes(evidence + b"extra")
            with self.subTest(approval="invalid content"):
                reject()
            permit.write_bytes(evidence)
            permit.chmod(0o662)
            with self.subTest(approval="writable by others"):
                reject()
            permit.chmod(0o644)
            approvals.chmod(0o722)
            with self.subTest(approval="writable directory"):
                reject()
            approvals.chmod(0o700)
            self.root.chmod(0o722)
            try:
                with self.subTest(approval="writable parent directory"):
                    reject()
            finally:
                self.root.chmod(0o700)
            moved.output_dir.mkdir(mode=0o700, parents=True)
            self.assertEqual(main(["--init"]), 0)
        http.assert_not_called()
        self.assertTrue((moved.data_dir / DB_NAME).is_file())
        permit.unlink()
        with patch("gitlab_queue._require_novelty", side_effect=AssertionError("Preuve non requise en reprise")), \
                SQLiteQueue(moved) as store:
            self.assertEqual(store.keys(), ())
            self.assertEqual(store.reserved(), 0)

    def test_root_cannot_initialize(self):
        from gitlab_agent import main

        with patch("gitlab_agent.load_daemon_config", return_value=self.settings), \
                patch("gitlab_queue._require_novelty", _require_novelty), \
                patch("gitlab_queue.os.geteuid", return_value=0), \
                patch("gitlab_live.HTTPS.request", side_effect=AssertionError("HTTP interdit")) as http, \
                redirect_stderr(io.StringIO()) as errors:
            self.assertEqual(main(["--init"]), 2)
        http.assert_not_called()
        self.assertEqual(errors.getvalue(), "Agent arrêté : --init sous root refusé ; utiliser le compte de service.\n")
        self.assertFalse(self.settings.data_dir.exists())
        self.assertFalse((self.root / ".scope-registry").exists())

    def test_missing_database_under_existing_sentinel_is_not_recreated(self):
        SQLiteQueue.initialize_new_scope(self.settings)
        path = self.settings.data_dir / DB_NAME
        path.rename(self.root / "retained.sqlite3")
        with self.assertRaisesRegex(StoreError, "Base SQLite absente"):
            self.serve()
        self.assertFalse(path.exists())
        self.assertEqual(self.http.calls, [])

    def test_source_changed_after_enqueue_obsoletes_the_job_before_any_post(self):
        SQLiteQueue.initialize_new_scope(self.settings)
        resource = self.http.add()
        original = SQLiteQueue.pending
        def mutate(store):
            queued = original(store)
            if queued:
                resource["description"] = "Changed before claim"
            return queued

        with patch.object(SQLiteQueue, "pending", mutate):
            self.assertEqual(self.serve(), "cycle_limit")
        self.assertEqual(self.http.posts, [])
        with SQLiteQueue(self.settings) as store:
            record = store.load(key())
            self.assertEqual(record.jobs[0].status.value, "obsolete")
            self.assertFalse(record.history.handled)

    def test_export_between_files_is_finished_without_new_reservation(self):
        SQLiteQueue.initialize_new_scope(self.settings)
        self.http.add()
        original = os.link
        def fail_markdown(src, dst, *args, **kwargs):
            if Path(dst).suffix == ".md":
                raise OSError("Synthetic export failure")
            return original(src, dst, *args, **kwargs)

        with patch("os.link", side_effect=fail_markdown), self.assertRaises(OSError):
            self.serve()
        existing, = self.settings.output_dir.rglob("*.json")
        previous = existing.read_bytes()
        self.assertFalse(existing.with_suffix(".md").exists())
        with SQLiteQueue(self.settings) as store:
            self.assertEqual(store.load(key()).jobs[0].status.value, "result_ready")
            self.assertFalse(store.load(key()).history.handled)
        self.assertEqual(self.serve(), "cycle_limit")
        self.assertEqual(existing.read_bytes(), previous)
        self.assertTrue(existing.with_suffix(".md").is_file())
        self.assertEqual(len(self.http.posts), 1)
        with SQLiteQueue(self.settings) as store:
            job, = store.load(key()).jobs
            self.assertIsInstance(job.state, Prepared)
            self.assertEqual(store.load(key()).history.handled, frozenset(job.keys))

    def test_oversized_rendered_mr_does_not_block_other_jobs_or_restart(self):
        criteria = tuple("[" * 1998 + f"{number:02}" for number in range(20))
        self.settings = replace(self.settings, criteria=criteria)
        SQLiteQueue.initialize_new_scope(self.settings)
        repo = SyntheticRepository(self.root)
        repo.attach(self.http)
        self.http.add(kind="merge_requests")
        final = review_final([repo.finding() for _ in range(10)])
        self.assertLess(len(json.dumps(final).encode()), 8192)
        self.http.script = [read_lines(), final]

        self.assertEqual(self.serve(fetcher=repo.fetch), "cycle_limit")
        target = key(kind=Kind.MR_MAIN)
        with SQLiteQueue(self.settings) as store:
            record = store.load(target)
            job, = record.jobs
            self.assertIsInstance(job.state, Failed)
            self.assertIsNone(job.result)
            self.assertEqual(json.loads(job.durable.encoded)["code"], "output_limit")
            self.assertFalse(record.history.handled)
            self.assertIsNone(record.history.last_audit_revision)
        report, = self.settings.output_dir.rglob("*.json")
        self.assertEqual(json.loads(report.read_bytes())["code"], "output_limit")
        self.assertEqual(report.with_suffix(".md").read_text(encoding="utf-8").count("output_limit"), 1)
        prior = reservations(self.settings.data_dir)
        self.assertEqual(len(prior), 2)
        self.http.add(iid=43)
        self.assertEqual(self.serve(fetcher=repo.fetch), "cycle_limit")
        self.assertEqual(len(self.http.posts), 3)
        self.assertEqual(reservations(self.settings.data_dir)[:2], prior)
        with SQLiteQueue(self.settings) as store:
            self.assertIsInstance(store.load(key(iid=43)).jobs[0].state, Prepared)

    def test_oversized_diagnostic_retains_timeout_without_acknowledgment(self):
        criteria = tuple('"' * 1998 + f"{number:02}" for number in range(20))
        self.assertGreater(len(json.dumps(criteria).encode()), 65536)
        self.settings = replace(self.settings, criteria=criteria)
        SQLiteQueue.initialize_new_scope(self.settings)
        self.http.add()

        with patch("gitlab_discovery.ProjectSource.current", side_effect=TimeoutError):
            self.assertEqual(self.serve(), "cycle_limit")
        with SQLiteQueue(self.settings) as store:
            record = store.load(key())
            job, = record.jobs
            self.assertIsInstance(job.state, Interrupted)
            self.assertFalse(record.history.handled)
        report, = self.settings.output_dir.rglob("*.json")
        result = json.loads(report.read_bytes())
        self.assertEqual(result["code"], "timeout")
        self.assertEqual(result["criteria"], {})
        self.assertIsNone(result["body"])
        self.assertIn("`timeout`", report.with_suffix(".md").read_text(encoding="utf-8"))
        self.assertEqual(self.http.posts, [])
        self.assertEqual(reservations(self.settings.data_dir), [])

    def test_visible_exports_wait_for_directory_sync_on_restart(self):
        SQLiteQueue.initialize_new_scope(self.settings)
        self.http.add()
        original_sync = os.fsync
        failures = []

        def fail_report_sync(fd):
            if stat.S_ISDIR(os.fstat(fd).st_mode):
                directory = Path(os.readlink(f"/proc/self/fd/{fd}"))
                if self.settings.output_dir in directory.parents and list(directory.glob("*.md")):
                    failures.append(directory)
                    raise OSError("Synthetic directory fsync failure")
            return original_sync(fd)

        with patch("gitlab_output.os.fsync", side_effect=fail_report_sync):
            for restart in (False, True):
                with self.subTest(restart=restart):
                    with self.assertRaisesRegex(OSError, "Synthetic directory fsync failure"):
                        self.serve()
                    with SQLiteQueue(self.settings) as store:
                        record = store.load(key())
                        self.assertIsInstance(record.jobs[0].state, ResultReady)
                        self.assertFalse(record.history.handled)
        self.assertEqual(len(failures), 2)
        report, = self.settings.output_dir.rglob("*.json")
        markdown = report.with_suffix(".md")
        contents = (report.read_bytes(), markdown.read_bytes())
        prior = reservations(self.settings.data_dir)
        self.assertEqual(len(prior), 1)
        self.assertEqual(self.serve(), "cycle_limit")
        self.assertEqual((report.read_bytes(), markdown.read_bytes()), contents)
        self.assertEqual(reservations(self.settings.data_dir), prior)
        self.assertEqual(len(self.http.posts), 1)
        with SQLiteQueue(self.settings) as store:
            record = store.load(key())
            self.assertIsInstance(record.jobs[0].state, Prepared)
            self.assertEqual(record.history.handled, frozenset(record.jobs[0].keys))

    def test_export_ancestor_sync_failure_keeps_result_unacknowledged(self):
        SQLiteQueue.initialize_new_scope(self.settings)
        self.http.add()
        target = key()
        root = self.settings.output_dir
        intermediate = root / target.instance
        self.assertFalse(intermediate.exists())
        original_sync = os.fsync

        def fail_intermediate(fd):
            if stat.S_ISDIR(os.fstat(fd).st_mode) and Path(os.readlink(f"/proc/self/fd/{fd}")) == intermediate:
                raise OSError("Synthetic ancestor fsync failure")
            return original_sync(fd)

        with patch("gitlab_output.os.fsync", side_effect=fail_intermediate):
            with self.assertRaisesRegex(OSError, "Synthetic ancestor fsync failure"):
                self.serve()
            report, = root.rglob("*.json")
            markdown = report.with_suffix(".md")
            contents = (report.read_bytes(), markdown.read_bytes())
            prior = reservations(self.settings.data_dir)
            self.assertEqual(len(prior), 1)
            calls = self.http.calls.copy()
            for _ in range(2):
                with SQLiteQueue(self.settings) as store:
                    record = store.load(target)
                    self.assertIsInstance(record.jobs[0].state, ResultReady)
                    self.assertFalse(record.history.handled)
                with self.assertRaisesRegex(OSError, "Synthetic ancestor fsync failure"):
                    self.serve()
                self.assertEqual(self.http.calls, calls)

        synced = []

        def observe_sync(fd):
            if stat.S_ISDIR(os.fstat(fd).st_mode):
                directory = Path(os.readlink(f"/proc/self/fd/{fd}"))
                if directory in root.parents:
                    raise OSError("Synthetic fsync failure above export root")
                synced.append(directory)
            return original_sync(fd)

        with patch("gitlab_output.os.fsync", side_effect=observe_sync):
            self.assertEqual(self.serve(), "cycle_limit")
        self.assertEqual(synced, [report.parent, report.parent,
                                  *(parent for parent in report.parent.parents if parent.is_relative_to(root))])
        self.assertEqual((report.read_bytes(), markdown.read_bytes()), contents)
        self.assertEqual(reservations(self.settings.data_dir), prior)
        self.assertEqual(len(self.http.posts), 1)
        with SQLiteQueue(self.settings) as store:
            record = store.load(target)
            self.assertIsInstance(record.jobs[0].state, Prepared)
            self.assertEqual(record.history.handled, frozenset(record.jobs[0].keys))

    def test_missing_export_root_is_never_created_by_init_or_resume(self):
        from gitlab_agent import main

        root = self.settings.output_dir
        root.mkdir(mode=0o700, exist_ok=True)
        root.rmdir()
        with self.assertRaisesRegex(LiveError, "Racine d'export absente"):
            SQLiteQueue.initialize_new_scope(self.settings)
        with patch("gitlab_agent.load_daemon_config", return_value=self.settings), \
                patch("gitlab_live.HTTPS.request", side_effect=AssertionError("HTTP interdit")) as http, \
                redirect_stderr(io.StringIO()) as errors:
            self.assertEqual(main(["--init"]), 2)
        http.assert_not_called()
        self.assertEqual(errors.getvalue(), "Agent arrêté : provisionner la racine privée des exports.\n")
        self.assertFalse(root.exists())
        self.assertFalse(self.settings.data_dir.exists())
        self.assertFalse((self.root / ".scope-registry").exists())

        root.mkdir(mode=0o700)
        SQLiteQueue.initialize_new_scope(self.settings)
        db = self.settings.data_dir / DB_NAME
        prior = db.read_bytes()
        root.rmdir()
        self.http.add()
        with self.assertRaisesRegex(LiveError, "Racine d'export absente"):
            self.serve()
        self.assertFalse(root.exists())
        self.assertEqual(db.read_bytes(), prior)
        self.assertEqual(self.http.calls, [])

    def test_replaced_export_tree_cannot_acknowledge_a_split_pair(self):
        SQLiteQueue.initialize_new_scope(self.settings)
        self.http.add()
        root = self.settings.output_dir
        retired = self.root / "retired-reports"
        original_link = os.link

        def replace_after_json(src, dst, *args, **kwargs):
            original_link(src, dst, *args, **kwargs)
            directory_fd = kwargs.get("dst_dir_fd")
            destination = Path(dst)
            if directory_fd is not None:
                destination = Path(os.readlink(f"/proc/self/fd/{directory_fd}")) / destination
            if destination.suffix == ".json" and destination.is_relative_to(root):
                relative = destination.parent.relative_to(root)
                root.rename(retired)
                directory = root
                directory.mkdir(mode=0o700)
                for part in relative.parts:
                    directory /= part
                    directory.mkdir(mode=0o700)

        with patch("gitlab_output.os.link", side_effect=replace_after_json), \
                self.assertRaisesRegex(LiveError, "Arborescence d'export modifiée"):
            self.serve()
        previous_json, = retired.rglob("*.json")
        previous_markdown = previous_json.with_suffix(".md")
        self.assertTrue(previous_markdown.is_file())
        self.assertEqual(list(root.rglob("*.json")), [])
        self.assertEqual(list(root.rglob("*.md")), [])
        with SQLiteQueue(self.settings) as store:
            record = store.load(key())
            job, = record.jobs
            self.assertIsInstance(job.state, ResultReady)
            self.assertFalse(record.history.handled)
        ledger = reservations(self.settings.data_dir)
        self.assertEqual(len(ledger), 1)
        self.assertEqual(self.serve(), "cycle_limit")
        report, = root.rglob("*.json")
        self.assertEqual(report.read_bytes(), previous_json.read_bytes())
        self.assertEqual(report.with_suffix(".md").read_bytes(), previous_markdown.read_bytes())
        self.assertEqual(reservations(self.settings.data_dir), ledger)
        self.assertEqual(len(self.http.posts), 1)
        with SQLiteQueue(self.settings) as store:
            record = store.load(key())
            prepared, = record.jobs
            self.assertEqual(prepared.id, job.id)
            self.assertIsInstance(prepared.state, Prepared)
            self.assertEqual(record.history.handled, frozenset(job.keys))

    def test_restored_identical_report_must_sync_its_data_before_acknowledgment(self):
        SQLiteQueue.initialize_new_scope(self.settings)
        self.http.add()
        with patch.object(SQLiteQueue, "complete_prepared", side_effect=OSError("Synthetic acknowledgment failure")), \
                self.assertRaisesRegex(OSError, "Synthetic acknowledgment failure"):
            self.serve()
        report, = self.settings.output_dir.rglob("*.json")
        markdown = report.with_suffix(".md")
        contents = (report.read_bytes(), markdown.read_bytes())
        # Restauration par copie : contenu identique, fichier pas synchronisé par E3.
        markdown.unlink()
        markdown.write_bytes(contents[1])
        markdown.chmod(0o400)
        prior = reservations(self.settings.data_dir)
        self.assertEqual(len(prior), 1)
        calls = self.http.calls.copy()
        original_sync = os.fsync

        def fail_restored_file(fd):
            if stat.S_ISREG(os.fstat(fd).st_mode) and Path(os.readlink(f"/proc/self/fd/{fd}")) == markdown:
                raise OSError("Synthetic restored file fsync failure")
            return original_sync(fd)

        with patch("gitlab_output.os.fsync", side_effect=fail_restored_file), \
                self.assertRaisesRegex(OSError, "Synthetic restored file fsync failure"):
            self.serve()
        self.assertEqual(self.http.calls, calls)
        with SQLiteQueue(self.settings) as store:
            record = store.load(key())
            self.assertIsInstance(record.jobs[0].state, ResultReady)
            self.assertFalse(record.history.handled)
        self.assertEqual(self.serve(), "cycle_limit")
        self.assertEqual((report.read_bytes(), markdown.read_bytes()), contents)
        self.assertEqual(reservations(self.settings.data_dir), prior)
        self.assertEqual(len(self.http.posts), 1)
        with SQLiteQueue(self.settings) as store:
            record = store.load(key())
            self.assertIsInstance(record.jobs[0].state, Prepared)
            self.assertEqual(record.history.handled, frozenset(record.jobs[0].keys))

    def test_prepared_write_failure_rolls_back_acknowledgment_after_both_exports(self):
        SQLiteQueue.initialize_new_scope(self.settings)
        with SQLiteQueue(self.settings) as store, store.transaction():
            store.db().execute("""CREATE TRIGGER deny_prepared BEFORE UPDATE OF status ON jobs
                                  WHEN NEW.status = 'prepared' AND EXISTS (
                                      SELECT 1 FROM handled_events WHERE conversation = NEW.conversation
                                  )
                                  BEGIN SELECT RAISE(ABORT, 'synthetic failure'); END""")
        self.http.add()
        with self.assertRaisesRegex(StoreError, "écriture SQLite échouée"):
            self.serve()
        report, = self.settings.output_dir.rglob("*.json")
        markdown = report.with_suffix(".md")
        exports = (report.read_bytes(), markdown.read_bytes())
        prior = reservations(self.settings.data_dir)
        self.assertEqual(len(prior), 1)
        with SQLiteQueue(self.settings) as store:
            record = store.load(key())
            job, = record.jobs
            self.assertIsInstance(job.state, ResultReady)
            self.assertTrue(job.keys)
            self.assertFalse(record.history.handled)
            with store.transaction():
                store.db().execute("DROP TRIGGER deny_prepared")
        self.assertEqual(self.serve(), "cycle_limit")
        self.assertEqual((report.read_bytes(), markdown.read_bytes()), exports)
        self.assertEqual(len(self.http.posts), 1)
        self.assertEqual(reservations(self.settings.data_dir), prior)
        with SQLiteQueue(self.settings) as store:
            record = store.load(key())
            prepared, = record.jobs
            self.assertEqual(prepared.id, job.id)
            self.assertIsInstance(prepared.state, Prepared)
            self.assertEqual(record.history.handled, frozenset(job.keys))
