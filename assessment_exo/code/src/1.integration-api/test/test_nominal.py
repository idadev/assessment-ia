"""Nominal du service sur réponse complète contrôlée, sans banc privé."""

import asyncio
import unittest
from unittest.mock import AsyncMock

from support_e2 import ROOT
from api_bench import TaskStore
from api_runtime import REQUEST, Service


def nominal():
    async def run():
        provider = AsyncMock()
        provider.extract.return_value = {
            'status': 'complet',
            'output': {'action': 'traiter', 'justification': 'Extraction locale',
                       'preuve_resolution': None},
        }
        store = TaskStore()
        service = Service(provider, store)
        results = await service.batch([REQUEST])
        return dict(results=results, tasks=store.snapshot(), journal=service.journal)
    return asyncio.run(run())


class NominalTests(unittest.TestCase):
    def test_api_creates_one_task(self):
        result = nominal()
        self.assertEqual(result['results'], [{'reference': 'R-1', 'status': 'traite', 'task': 'T-1'}])
        self.assertEqual(result['tasks'], [{'id': 'T-1', 'reference': 'R-1', 'action': 'traiter'}])

    def test_instances_do_not_reuse_state(self):
        self.assertEqual(nominal(), nominal())
