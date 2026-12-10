"""Régressions de flux : file séquentielle et arrêt financier fermé."""
from datetime import datetime, timedelta, timezone
from dataclasses import replace
from decimal import Decimal
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from support_e3 import APP
from daemon_fixtures import (
    MODEL, Clock, DaemonHTTP, SyntheticRepository, issue_final, key, read_database,
    read_lines, reservations, scope_registry, settings, write_config,
)
from gitlab_collect import ReadResponse
from gitlab_daemon import serve_daemon
from gitlab_daemon_config import load_daemon_config
from gitlab_live import LiveError
from gitlab_policy import Kind
from gitlab_queue import FINANCIAL_STOPS, SQLiteQueue
from gitlab_store import JobStatus


class DaemonSafetyTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(dir="/tmp/opencode")
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        registry = scope_registry(self.root)
        registry.start()
        self.addCleanup(registry.stop)
        self.settings = settings(self.root)
        self.http, self.clock = DaemonHTTP(), Clock()
        guard = patch("gitlab_live.HTTPS.request", side_effect=AssertionError("Real HTTP forbidden"))
        guard.start()
        self.addCleanup(guard.stop)

    def test_queued_conversations_get_their_deadline_when_admitted_not_before_others_run(self):
        for iid in range(42, 46):
            self.http.add(iid=iid)
        instant = [datetime.now(timezone.utc)]
        self.http.post_hook = lambda *_: instant.__setitem__(0, instant[0] + timedelta(seconds=90))
        SQLiteQueue.initialize_new_scope(self.settings)
        serve_daemon(
            self.settings, http=self.http, clock=self.clock, wait=self.clock.wait,
            now=lambda: instant[0], max_cycles=1)
        self.assertEqual(len(self.http.posts), 4)
        with SQLiteQueue(self.settings) as store:
            self.assertTrue(all(store.load(k).jobs[0].status is JobStatus.PREPARED for k in store.keys()))

    def test_issue_changed_during_model_price_lookup_never_reserves_or_posts(self):
        issue = self.http.add()
        original_request = self.http.request
        tariff_reads = []

        def change_issue(method, url, *args, **kwargs):
            response = original_request(method, url, *args, **kwargs)
            if method == "GET" and url == "https://openrouter.ai/api/v1/models":
                tariff_reads.append(url)
                issue["description"] = "Description modifiée pendant la tarification."
            return response

        SQLiteQueue.initialize_new_scope(self.settings)
        with patch.object(self.http, "request", side_effect=change_issue):
            reason = serve_daemon(self.settings, http=self.http, clock=self.clock,
                                  wait=self.clock.wait, max_cycles=1)

        self.assertEqual(reason, "cycle_limit")
        self.assertEqual(len(tariff_reads), 1)
        self.assertEqual(len(self.http.posts), 0)
        self.assertEqual(reservations(self.settings.data_dir), [])
        with read_database(self.settings.data_dir) as db:
            self.assertEqual(db.execute("SELECT status, turns, output_reserved FROM jobs").fetchall(),
                             [(JobStatus.OBSOLETE.value, 0, 0)])
            self.assertEqual(db.execute("SELECT COUNT(*) FROM budget_receipts").fetchone(), (0,))
            self.assertEqual(db.execute("SELECT COUNT(*) FROM handled_events").fetchone(), (0,))

    def test_incoherent_reported_cost_stops_before_any_other_conversation(self):
        self.http.add(iid=42)
        self.http.add(iid=43)
        self.http.cost = "0.9"
        SQLiteQueue.initialize_new_scope(self.settings)
        with self.assertRaises(LiveError):
            serve_daemon(self.settings, http=self.http, clock=self.clock,
                         wait=self.clock.wait, max_cycles=1)
        self.assertEqual(len(self.http.posts), 1)
        # Le reçu incohérent empêche toute ouverture normale de la file.
        with read_database(self.settings.data_dir) as db:
            jobs = db.execute("""SELECT c.iid, j.status, j.attempts
                                 FROM jobs j JOIN conversations c ON c.id = j.conversation
                                 ORDER BY c.iid""").fetchall()
            self.assertEqual(jobs, [(42, JobStatus.RUNNING.value, 1),
                                    (43, JobStatus.PENDING.value, 0)])
            self.assertEqual(db.execute("SELECT COUNT(*) FROM handled_events").fetchone(), (0,))
        calls = self.http.calls.copy()
        with self.assertRaisesRegex(LiveError, "Coût déclaré supérieur"):
            serve_daemon(self.settings, http=self.http, clock=self.clock,
                         wait=self.clock.wait, max_cycles=1)
        self.assertEqual(self.http.calls, calls)
        self.assertEqual(len(self.http.posts), 1)

    def test_numeric_cost_above_reservation_by_less_than_float_precision_blocks_restart(self):
        self._check_numeric_overrun("generation-synthetic-numeric")

    def test_invalid_declared_cost_stops_daemon_and_restart(self):
        for index, value in enumerate((-1, "FICTITIOUS_BAD_COST", True, {"amount": "9"})):
            root = self.root / str(index)
            root.mkdir()
            with self.subTest(value=value), scope_registry(root):
                config, http, clock = settings(root), DaemonHTTP(), Clock()
                http.add(iid=42)
                http.add(iid=43)
                calls = []

                def invalid_cost(*_):
                    calls.extend(http.calls)
                    return self.cost_response({"cost": value})

                http.post_hook = invalid_cost
                SQLiteQueue.initialize_new_scope(config)
                for expected_status in ("running", "interrupted"):
                    with self.assertRaisesRegex(LiveError, "Coût déclaré invalide"):
                        serve_daemon(config, http=http, clock=clock, wait=clock.wait, max_cycles=1)
                    self.assertEqual(len(http.posts), 1)
                    self.assertEqual(http.calls, calls)
                    reserved, = reservations(config.data_dir)
                    self.assertGreater(reserved.amount, 0)
                    signal, = (root / ".scope-registry" / FINANCIAL_STOPS).iterdir()
                    self.assertEqual(signal.read_text(encoding="ascii"),
                                     f"stopped:invalid_cost:{reserved.job_id}:{reserved.turn}")
                    with read_database(config.data_dir) as db:
                        self.assertEqual(db.execute("SELECT job_id,turn,report_json FROM budget_receipts").fetchall(),
                                         [(reserved.job_id, reserved.turn, '{"anomaly":"invalid_cost"}')])
                        self.assertEqual(db.execute("SELECT status FROM jobs ORDER BY seq").fetchall(),
                                         [(expected_status,), ("pending",)])
                        self.assertEqual(db.execute("SELECT COUNT(*) FROM handled_events").fetchone(), (0,))

    def test_duplicate_provider_cost_stops_daemon_and_restart(self):
        for index, usage in enumerate((
            b'"usage":{"cost":-1,"cost":"0.0001","prompt_tokens":20,"completion_tokens":30}',
            br'"usage":{"cost":"0.9","co\u0073t":"0.0001","prompt_tokens":20,"completion_tokens":30}',
            b'"usage":{"cost":"0.9"},"usage":{"cost":"0.0001","prompt_tokens":20,"completion_tokens":30}',
        )):
            root = self.root / f"duplicate-{index}"
            root.mkdir()
            with self.subTest(usage=usage), scope_registry(root):
                config, http, clock = settings(root), DaemonHTTP(), Clock()
                http.add(iid=42)
                http.add(iid=43)
                calls_at_post = []
                response = self.cost_response({})
                body = response.body.replace(
                    b'"usage": {"prompt_tokens": 20, "completion_tokens": 30}', usage, 1)
                self.assertNotEqual(body, response.body)

                def duplicate_cost(*_):
                    calls_at_post.extend(http.calls)
                    return ReadResponse(200, body, {})

                http.post_hook = duplicate_cost
                SQLiteQueue.initialize_new_scope(config)
                for status in ("running", "interrupted"):
                    with self.assertRaisesRegex(LiveError, "Coût déclaré invalide"):
                        serve_daemon(config, http=http, clock=clock, wait=clock.wait, max_cycles=1)
                    self.assertEqual(http.calls, calls_at_post)
                    self.assertEqual(len(http.posts), 1)
                    reserved, = reservations(config.data_dir)
                    signal, = (root / ".scope-registry" / FINANCIAL_STOPS).iterdir()
                    self.assertEqual(signal.read_text(encoding="ascii"),
                                     f"stopped:invalid_cost:{reserved.job_id}:{reserved.turn}")
                    with read_database(config.data_dir) as db:
                        self.assertEqual(db.execute("SELECT job_id,turn,report_json FROM budget_receipts").fetchall(),
                                         [(reserved.job_id, reserved.turn, '{"anomaly":"invalid_cost"}')])
                        self.assertEqual(db.execute("SELECT status,result_json FROM jobs ORDER BY seq").fetchall(),
                                         [(status, None), ("pending", None)])
                        self.assertEqual(db.execute("SELECT COUNT(*) FROM handled_events").fetchone(), (0,))

    def test_absent_cost_keeps_unknown_receipt_without_financial_stop(self):
        self.http.add()
        self.http.post_hook = lambda *_: self.cost_response({})
        SQLiteQueue.initialize_new_scope(self.settings)
        self.assertEqual(serve_daemon(self.settings, http=self.http, clock=self.clock,
                                      wait=self.clock.wait, max_cycles=1), "cycle_limit")
        reserved, = reservations(self.settings.data_dir)
        self.assertGreater(reserved.amount, 0)
        signal, = (self.root / ".scope-registry" / FINANCIAL_STOPS).iterdir()
        self.assertEqual(signal.read_bytes(), b"ok")
        with read_database(self.settings.data_dir) as db:
            self.assertEqual(db.execute("SELECT job_id,turn,report_json FROM budget_receipts").fetchall(),
                             [(reserved.job_id, reserved.turn, '{"cost":null}')])
            self.assertEqual(db.execute("SELECT COUNT(*) FROM handled_events").fetchone(), (0,))
        with SQLiteQueue(self.settings) as store:
            self.assertEqual(store.reserved(), reserved.amount)

    def test_late_post_still_records_financial_anomaly_before_stopping(self):
        for index, cost in enumerate((-1, "0.9")):
            root = self.root / f"late-{index}"
            root.mkdir()
            with self.subTest(cost=cost), scope_registry(root):
                config, http, clock = settings(root), DaemonHTTP(), Clock()
                http.add(iid=42)
                http.add(iid=43)
                instant = [datetime.now(timezone.utc)]
                calls_at_post = []

                def late_reply(*_):
                    calls_at_post.extend(http.calls)
                    instant[0] += timedelta(seconds=config.job_seconds + 1)
                    return self.cost_response({"cost": cost})

                http.post_hook = late_reply
                SQLiteQueue.initialize_new_scope(config)
                reason = "invalid_cost" if cost == -1 else "overrun"
                receipt = {"anomaly": reason} if cost == -1 else {"cost": cost}
                diagnostic = "Coût déclaré invalide" if cost == -1 else "Coût déclaré supérieur"
                for status in ("running", "interrupted"):
                    with self.assertRaisesRegex(LiveError, diagnostic):
                        serve_daemon(config, http=http, clock=clock, wait=clock.wait,
                                     now=lambda: instant[0], max_cycles=1)
                    self.assertEqual(http.calls, calls_at_post)
                    self.assertEqual(len(http.posts), 1)
                    reserved, = reservations(config.data_dir)
                    signal, = (root / ".scope-registry" / FINANCIAL_STOPS).iterdir()
                    self.assertEqual(signal.read_text(encoding="ascii"),
                                     f"stopped:{reason}:{reserved.job_id}:{reserved.turn}")
                    with read_database(config.data_dir) as db:
                        row, = db.execute("SELECT job_id,turn,report_json FROM budget_receipts").fetchall()
                        self.assertEqual((row[0], row[1], json.loads(row[2])),
                                         (reserved.job_id, reserved.turn, receipt))
                        self.assertEqual(db.execute("SELECT status,result_json FROM jobs ORDER BY seq").fetchall(),
                                         [(status, None), ("pending", None)])
                        self.assertEqual(db.execute("SELECT COUNT(*) FROM handled_events").fetchone(), (0,))
                    self.assertEqual(list(config.output_dir.rglob("*.md")), [])

    def test_late_post_with_valid_cost_rejects_content_but_keeps_cost(self):
        self.http.add()
        instant = [datetime.now(timezone.utc)]

        def late_reply(*_):
            instant[0] += timedelta(seconds=self.settings.job_seconds + 1)
            return self.cost_response({"cost": "0.0001"})

        self.http.post_hook = late_reply
        SQLiteQueue.initialize_new_scope(self.settings)
        self.assertEqual(serve_daemon(self.settings, http=self.http, clock=self.clock,
                                      wait=self.clock.wait, now=lambda: instant[0], max_cycles=1), "cycle_limit")
        with read_database(self.settings.data_dir) as db:
            self.assertEqual(db.execute("SELECT report_json FROM budget_receipts").fetchall(),
                             [('{"cost":"0.0001"}',)])
            status, result = db.execute("SELECT status,result_json FROM jobs").fetchone()
            self.assertEqual(status, "interrupted")
            self.assertEqual(json.loads(result)["code"], "timeout")
            self.assertIsNone(json.loads(result)["body"])
            self.assertEqual(db.execute("SELECT COUNT(*) FROM handled_events").fetchone(), (0,))

    def test_late_unreadable_post_retains_timeout_classification(self):
        for index, response in enumerate((ReadResponse(503, b"", {}), ReadResponse(200, b"{", {}),
                                          ReadResponse(200, b"[]", {}))):
            root = self.root / f"unreadable-{index}"
            root.mkdir()
            with self.subTest(response=response), scope_registry(root):
                config, http, clock = settings(root), DaemonHTTP(), Clock()
                http.add()
                instant = [datetime.now(timezone.utc)]

                def late_reply(*_):
                    instant[0] += timedelta(seconds=config.job_seconds + 1)
                    return response

                http.post_hook = late_reply
                SQLiteQueue.initialize_new_scope(config)
                self.assertEqual(serve_daemon(config, http=http, clock=clock, wait=clock.wait,
                                              now=lambda: instant[0], max_cycles=1), "cycle_limit")
                with read_database(config.data_dir) as db:
                    (report_json,), = db.execute("SELECT report_json FROM budget_receipts").fetchall()
                    self.assertEqual(json.loads(report_json), {"cost": None})
                    (result_json,), = db.execute("SELECT result_json FROM jobs").fetchall()
                    self.assertEqual(json.loads(result_json)["code"], "timeout")
                    self.assertIsNone(json.loads(result_json)["body"])

    @staticmethod
    def cost_response(cost_fields):
        return ReadResponse(200, json.dumps({
            "id": "generation-synthetic-cost", "model": MODEL,
            "usage": {"prompt_tokens": 20, "completion_tokens": 30, **cost_fields},
            "choices": [{"finish_reason": "stop", "message": {"content": json.dumps(issue_final())}}],
        }).encode(), {})

    def test_numeric_overrun_with_invalid_generation_id_blocks_restart(self):
        self._check_numeric_overrun("identifiant invalide")

    def test_numeric_overrun_with_invalid_token_count_blocks_restart(self):
        self._check_numeric_overrun("generation-synthetic-numeric", prompt_tokens=-1)

    def _check_numeric_overrun(self, generation_id, *, prompt_tokens=20):
        self.http.add(iid=42)
        self.http.add(iid=43)
        # 2048 * 0.00000390625 * 1.25 = 0.01 USD, indépendamment du contexte envoyé.
        self.http.pricing = {"prompt": "0", "completion": "0.00000390625"}
        exact_cost = "0.01000000000000000000000001"
        seen = []

        def numeric_cost(*_):
            committed, = reservations(self.settings.data_dir)
            seen.append(committed)
            self.assertEqual(committed.amount, Decimal("0.01"))
            envelope = {
                "id": generation_id, "model": MODEL,
                "usage": {"cost": "EXACT_COST", "prompt_tokens": prompt_tokens, "completion_tokens": 30},
                "choices": [{"finish_reason": "stop",
                             "message": {"content": json.dumps(issue_final())}}],
            }
            raw = json.dumps(envelope).encode().replace(b'"EXACT_COST"', exact_cost.encode())
            self.assertEqual(Decimal(str(json.loads(raw)["usage"]["cost"])), committed.amount)
            return ReadResponse(200, raw, {})

        self.http.post_hook = numeric_cost

        def cycle():
            return serve_daemon(self.settings, http=self.http, clock=self.clock,
                                wait=self.clock.wait, max_cycles=1)

        SQLiteQueue.initialize_new_scope(self.settings)
        with self.assertRaisesRegex(LiveError, "Coût déclaré supérieur"):
            cycle()
        self.assertEqual(len(self.http.posts), 1)
        reservation, = seen
        with read_database(self.settings.data_dir) as db:
            receipt, = db.execute("SELECT job_id, turn, report_json FROM budget_receipts").fetchall()
            self.assertEqual(receipt[:2], (reservation.job_id, reservation.turn))
            self.assertEqual(json.loads(receipt[2]), {"cost": exact_cost})
            self.assertEqual(db.execute("SELECT COUNT(*) FROM handled_events").fetchone(), (0,))
        calls = self.http.calls.copy()
        with self.assertRaisesRegex(LiveError, "Coût déclaré supérieur"):
            cycle()
        self.assertEqual(self.http.calls, calls)
        self.assertEqual(reservations(self.settings.data_dir), seen)
        self.assertEqual(self.http.remote_writes, [])

    def test_numeric_price_above_exact_shared_ceiling_never_reserves_or_posts(self):
        prices = (
            "0.00000390625000000000000000000000000001",
            "0.00000390625" + "0" * 90 + "1",  # Dépasse aussi la précision du contexte dédié.
        )
        for index, price in enumerate(prices):
            root = self.root / str(index)
            root.mkdir()
            with self.subTest(price=price), scope_registry(root):
                config = settings(root, ceiling="0.01")
                http = DaemonHTTP()
                http.add()
                http.pricing = {"prompt": "0", "completion": price}
                original_request = http.request

                def numeric_price(method, url, *args, **kwargs):
                    response = original_request(method, url, *args, **kwargs)
                    if url == "https://openrouter.ai/api/v1/models":
                        raw = response.body.replace(f'"{price}"'.encode(), price.encode())
                        return replace(response, body=raw)
                    return response

                SQLiteQueue.initialize_new_scope(config)
                with patch.object(http, "request", side_effect=numeric_price):
                    reason = serve_daemon(config, http=http, clock=self.clock,
                                          wait=self.clock.wait, max_cycles=1)

                self.assertEqual(len(http.posts), 0)
                self.assertEqual(reason, "budget_exhausted")
                self.assertEqual(reservations(config.data_dir), [])
                with read_database(config.data_dir) as db:
                    self.assertEqual(db.execute("SELECT turns, output_reserved FROM jobs").fetchall(), [(0, 0)])
                    self.assertEqual(db.execute("SELECT COUNT(*) FROM budget_receipts").fetchone(), (0,))
                    self.assertEqual(db.execute("SELECT COUNT(*) FROM handled_events").fetchone(), (0,))

    def test_key_requires_explicit_null_reset_before_pricing_reservation_or_post(self):
        for label, has_reset in (("missing", False), ("explicit-null", True)):
            root = self.root / label
            root.mkdir()
            with self.subTest(case=label), scope_registry(root):
                config, http = settings(root), DaemonHTTP()
                http.add()
                if not has_reset:
                    del http.info["limit_reset"]
                SQLiteQueue.initialize_new_scope(config)

                def cycle():
                    return serve_daemon(config, http=http, clock=self.clock, wait=self.clock.wait, max_cycles=1)

                if has_reset:
                    self.assertEqual(cycle(), "cycle_limit")
                    self.assertEqual(len(http.posts), 1)
                    self.assertEqual(len(reservations(config.data_dir)), 1)
                    continue

                with self.assertRaisesRegex(LiveError, "Clé dédiée sans reset"):
                    cycle()
                router_calls = [call for call in http.calls if call[1].startswith("https://openrouter.ai/")]
                self.assertEqual(router_calls, [("GET", "https://openrouter.ai/api/v1/key", None)])
                self.assertEqual(http.posts, [])
                self.assertEqual(reservations(config.data_dir), [])
                signal, = (root / ".scope-registry" / FINANCIAL_STOPS).iterdir()
                self.assertEqual(signal.read_bytes(), b"ok")
                with read_database(config.data_dir) as db:
                    self.assertEqual(db.execute("SELECT turns,output_reserved FROM jobs").fetchall(), [(0, 0)])
                    self.assertEqual(db.execute("SELECT COUNT(*) FROM budget_receipts").fetchone(), (0,))
                    self.assertEqual(db.execute("SELECT COUNT(*) FROM handled_events").fetchone(), (0,))

    def test_duplicate_key_financial_fields_refuse_before_pricing_reservation_or_post(self):
        valid_fields = b'"limit":1,"limit_remaining":1,"usage":0,"limit_reset":null'
        cases = (
            b'{"data":{"limit_reset":"monthly",' + valid_fields + b'}}',
            br'{"data":{"limit_reset":"monthly","limit_rese\u0074":null,'
            b'"limit":1,"limit_remaining":1,"usage":0}}',
            b'{"data":{"limit":null,' + valid_fields + b'}}',
            b'{"data":{"limit_remaining":0,' + valid_fields + b'}}',
            b'{"data":{"usage":1,' + valid_fields + b'}}',
            b'{"data":{"limit_reset":"monthly"},"data":{' + valid_fields + b'}}',
        )
        for index, body in enumerate(cases):
            root = self.root / f"duplicate-key-{index}"
            root.mkdir()
            with self.subTest(body=body), scope_registry(root):
                config, http = settings(root), DaemonHTTP()
                http.add()
                original_request = http.request
                key_reads = []

                def duplicate_key(method, url, *args, **kwargs):
                    response = original_request(method, url, *args, **kwargs)
                    if method == "GET" and url == "https://openrouter.ai/api/v1/key":
                        key_reads.append(url)
                        return replace(response, body=body)
                    return response

                SQLiteQueue.initialize_new_scope(config)
                with patch.object(http, "request", side_effect=duplicate_key):
                    with self.assertRaisesRegex(LiveError, "Données financières OpenRouter ambiguës"):
                        serve_daemon(config, http=http, clock=self.clock, wait=self.clock.wait, max_cycles=1)
                self.assertEqual(len(key_reads), 1)
                router_calls = [call for call in http.calls if call[1].startswith("https://openrouter.ai/")]
                self.assertEqual(router_calls, [("GET", "https://openrouter.ai/api/v1/key", None)])
                self.assertEqual(http.posts, [])
                self.assertEqual(reservations(config.data_dir), [])
                signal, = (root / ".scope-registry" / FINANCIAL_STOPS).iterdir()
                self.assertEqual(signal.read_bytes(), b"ok")
                with read_database(config.data_dir) as db:
                    self.assertEqual(db.execute("SELECT turns,output_reserved FROM jobs").fetchall(), [(0, 0)])
                    self.assertEqual(db.execute("SELECT COUNT(*) FROM budget_receipts").fetchone(), (0,))
                    self.assertEqual(db.execute("SELECT COUNT(*) FROM handled_events").fetchone(), (0,))

    def test_duplicate_key_metadata_does_not_block_unambiguous_financial_fields(self):
        self.http.add()
        original_request = self.http.request
        key_reads = []

        def duplicate_metadata(method, url, *args, **kwargs):
            response = original_request(method, url, *args, **kwargs)
            if method == "GET" and url == "https://openrouter.ai/api/v1/key":
                key_reads.append(url)
                body = response.body.replace(b'"data": {', b'"data": {"label":"one","label":"two",', 1)
                self.assertNotEqual(body, response.body)
                return replace(response, body=body)
            return response

        SQLiteQueue.initialize_new_scope(self.settings)
        with patch.object(self.http, "request", side_effect=duplicate_metadata):
            self.assertEqual(serve_daemon(self.settings, http=self.http, clock=self.clock,
                                          wait=self.clock.wait, max_cycles=1), "cycle_limit")
        self.assertEqual(len(key_reads), 1)
        self.assertEqual(len(self.http.posts), 1)
        self.assertEqual(len(reservations(self.settings.data_dir)), 1)

    def test_duplicate_model_tariff_refuses_before_reservation_or_post(self):
        for index, pricing_fields in enumerate((
            b'"pricing":{"prompt":"0","completion":"0.001","completion":"0.00000390625"}',
            br'"pricing":{"prompt":"0","completion":"0.001","completi\u006fn":"0.00000390625"}',
            b'"pricing":{"completion":"0.001"},"pricing":{"prompt":"0","completion":"0.00000390625"}',
        )):
            root = self.root / f"duplicate-pricing-{index}"
            root.mkdir()
            with self.subTest(pricing_fields=pricing_fields), scope_registry(root):
                config, http = settings(root, ceiling="0.01"), DaemonHTTP()
                http.add()
                http.pricing = {"prompt": "0", "completion": "0.00000390625"}
                raw_pricing = b'"pricing": ' + json.dumps(http.pricing).encode()
                original_request = http.request
                model_reads = []

                def duplicate_tariff(method, url, *args, **kwargs):
                    response = original_request(method, url, *args, **kwargs)
                    if method == "GET" and url == "https://openrouter.ai/api/v1/models":
                        model_reads.append(url)
                        body = response.body.replace(raw_pricing, pricing_fields, 1)
                        self.assertNotEqual(body, response.body)
                        return replace(response, body=body)
                    return response

                SQLiteQueue.initialize_new_scope(config)
                with patch.object(http, "request", side_effect=duplicate_tariff):
                    with self.assertRaisesRegex(LiveError, "Tarification OpenRouter ambiguë"):
                        serve_daemon(config, http=http, clock=self.clock, wait=self.clock.wait, max_cycles=1)
                self.assertEqual(len(model_reads), 1)
                self.assertEqual(http.posts, [])
                self.assertEqual(reservations(config.data_dir), [])
                signal, = (root / ".scope-registry" / FINANCIAL_STOPS).iterdir()
                self.assertEqual(signal.read_bytes(), b"ok")
                with read_database(config.data_dir) as db:
                    self.assertEqual(db.execute("SELECT turns,output_reserved FROM jobs").fetchall(), [(0, 0)])
                    self.assertEqual(db.execute("SELECT COUNT(*) FROM budget_receipts").fetchone(), (0,))
                    self.assertEqual(db.execute("SELECT COUNT(*) FROM handled_events").fetchone(), (0,))

    def test_unrelated_model_metadata_duplicate_does_not_block_valid_tariff(self):
        self.http.add()
        original_request = self.http.request
        model_reads = []

        def duplicate_metadata(method, url, *args, **kwargs):
            response = original_request(method, url, *args, **kwargs)
            if method == "GET" and url == "https://openrouter.ai/api/v1/models":
                model_reads.append(url)
                unrelated = b'{"id":"unrelated/model","description":"A","description":"B"},'
                body = response.body.replace(b'"data": [', b'"data": [' + unrelated, 1)
                self.assertNotEqual(body, response.body)
                return replace(response, body=body)
            return response

        SQLiteQueue.initialize_new_scope(self.settings)
        with patch.object(self.http, "request", side_effect=duplicate_metadata):
            self.assertEqual(serve_daemon(self.settings, http=self.http, clock=self.clock,
                                          wait=self.clock.wait, max_cycles=1), "cycle_limit")
        self.assertEqual(len(model_reads), 1)
        self.assertEqual(len(self.http.posts), 1)
        self.assertEqual(len(reservations(self.settings.data_dir)), 1)

    def test_toml_budget_compares_exact_decimal_values(self):
        below = "0.00999999999999999999999999"
        cases = (
            (below, 0), (f'"{below}"', 0),
            ("0.01", 1), ('"0.01"', 1),
        )
        for index, (budget_toml, posts) in enumerate(cases):
            root = self.root / str(index)
            root.mkdir()
            with self.subTest(budget_toml=budget_toml), scope_registry(root):
                path = write_config(root / "gitlab.toml")
                original = path.read_text(encoding="utf-8")
                path.write_text(original.replace('budget_usd = "1"', f"budget_usd = {budget_toml}"),
                                encoding="utf-8")
                config = load_daemon_config(path)
                http = DaemonHTTP()
                http.add()
                http.pricing = {"prompt": "0", "completion": "0.00000390625"}
                http.cost = "0.01"
                SQLiteQueue.initialize_new_scope(config)
                reason = serve_daemon(config, http=http, clock=self.clock, wait=self.clock.wait, max_cycles=1)

                self.assertEqual(len(http.posts), posts)
                self.assertEqual(Decimal(config.ceiling), Decimal(budget_toml.strip('"')))
                self.assertEqual(reason, "cycle_limit" if posts else "budget_exhausted")
                self.assertEqual([entry.amount for entry in reservations(config.data_dir)],
                                 [Decimal("0.01")] if posts else [])

    def test_local_tool_turn_exhaustion_does_not_stop_other_projects(self):
        self.settings = replace(self.settings, gitlab=replace(self.settings.gitlab, projects=(1, 2)))
        repo = SyntheticRepository(self.root)
        repo.attach(self.http)
        self.http.add(project=1, kind="merge_requests")
        self.http.add(project=2)
        self.http.script = [read_lines()] * 6
        SQLiteQueue.initialize_new_scope(self.settings)
        reason = serve_daemon(
            self.settings, http=self.http, fetcher=repo.fetch, clock=self.clock,
            wait=self.clock.wait, max_cycles=1)
        self.assertEqual(reason, "cycle_limit")
        self.assertEqual(len(self.http.posts), 7)
        with SQLiteQueue(self.settings) as store:
            self.assertEqual(store.load(key(1, Kind.MR_MAIN)).jobs[0].status, JobStatus.FAILED)
            self.assertEqual(store.load(key(2)).jobs[0].status, JobStatus.PREPARED)

    def test_rate_limited_project_does_not_starve_following_healthy_project(self):
        self.settings = replace(self.settings, gitlab=replace(self.settings.gitlab, projects=(1, 2)))
        self.http.add(project=1)
        self.http.add(project=2)
        self.http.get_hook = lambda path, *_: ReadResponse(429, b"", {}) if path.startswith("/projects/1/") else None
        SQLiteQueue.initialize_new_scope(self.settings)
        reason = serve_daemon(
            self.settings, http=self.http, clock=self.clock, wait=self.clock.wait, max_cycles=3)
        self.assertEqual(reason, "cycle_limit")
        self.assertEqual(len(self.http.posts), 1)
        with SQLiteQueue(self.settings) as store:
            self.assertEqual(store.keys(), (key(2),))
            self.assertIsNone(store.cursor(key().instance, 1))
            self.assertIsNotNone(store.cursor(key().instance, 2))

    def test_authentication_lost_during_inference_stops_admission_then_other_jobs_can_run(self):
        self.http.add(iid=42)
        self.http.add(iid=43)
        def expire(*_):
            self.http.get_hook = lambda *_: ReadResponse(401, b"PRIVATE", {})
        self.http.post_hook = expire
        SQLiteQueue.initialize_new_scope(self.settings)
        reason = serve_daemon(
            self.settings, http=self.http, clock=self.clock, wait=self.clock.wait, max_cycles=1)
        self.assertEqual(reason, "stopped:read:authentication")
        self.assertEqual(len(self.http.posts), 1)
        with SQLiteQueue(self.settings) as store:
            self.assertEqual(store.keys(), (key(iid=42), key(iid=43)))
            self.assertEqual(store.load(key()).jobs[0].status, JobStatus.INTERRUPTED)
            waiting, = store.load(key(iid=43)).jobs
            self.assertEqual((waiting.status, waiting.attempts), (JobStatus.PENDING, 0))
        self.http.get_hook = self.http.post_hook = None
        serve_daemon(self.settings, http=self.http, clock=self.clock,
                     wait=self.clock.wait, max_cycles=1)
        self.assertEqual(len(self.http.posts), 2)
        with SQLiteQueue(self.settings) as store:
            job, = store.load(key(iid=43)).jobs
            self.assertEqual((job.id, job.status), (waiting.id, JobStatus.PREPARED))
