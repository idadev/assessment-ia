"""Bornes techniques du banc E2, sans scénarios pédagogiques privés."""

import asyncio
import unittest

from support_e2 import ROOT
from api_bench import TaskStore, BoundaryError as ApiBoundaryError
from api_runtime import REQUEST, Service


class BoundaryTests(unittest.TestCase):
    def test_api_rejects_external_targets_and_actions(self):
        store = TaskStore()
        for reference, action in [('/etc/passwd', 'traiter'), ('https://example.invalid', 'traiter'),
                                  ('R-1', 'shell'), ([], 'traiter'), ('R-1', {})]:
            with self.subTest(reference=reference, action=action):
                with self.assertRaises(ApiBoundaryError):
                    store.create(reference, action)
        self.assertEqual(store.snapshot(), [])

    def test_api_limits_effects_and_returns_copies(self):
        store = TaskStore()
        created = store.create('R-1', 'traiter')
        created['action'] = 'shell'
        snapshot = store.snapshot()
        snapshot.clear()
        self.assertEqual(store.snapshot()[0]['action'], 'traiter')
        for _ in range(15):
            store.create('R-1', 'traiter')
        with self.assertRaises(ApiBoundaryError):
            store.create('R-1', 'traiter')

    def test_api_rejects_oversized_batch(self):
        # La borne doit refuser avant tout appel fournisseur.
        service = Service(None, TaskStore())
        with self.assertRaises(ValueError):
            asyncio.run(service.batch([REQUEST] * 9))
