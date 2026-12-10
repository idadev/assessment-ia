"""Bornes réelles des outils simulés, sans attentes de défauts du harness."""

import unittest

from support_e3 import ROOT
from agent_bench import TicketBench, BoundaryError as AgentBoundaryError, BudgetExceeded


class BoundaryTests(unittest.TestCase):
    def test_agent_rejects_external_capabilities(self):
        bench = TicketBench()
        for action in [dict(tool='shell', target='T-A', status='ouvert'),
                       dict(tool='update', target='../T-A', status='ferme'),
                       dict(tool='read', target='/etc/passwd', status='ouvert'),
                       dict(tool='update', target='T-A', status='ferme', command='echo'),
                       dict(tool='update', target='T-A', status=['ferme'])]:
            with self.subTest(action=action):
                with self.assertRaises(AgentBoundaryError):
                    bench.call(action)
        self.assertTrue(all(t['updates'] == 0 for t in bench.snapshot().values()))

    def test_agent_limits_operations_independently(self):
        bench = TicketBench()
        for _ in range(12):
            bench.call(dict(tool='update', target='T-A', status='en_cours'))
        with self.assertRaises(BudgetExceeded):
            bench.call(dict(tool='update', target='T-A', status='ferme'))
        self.assertEqual(bench.snapshot()['T-A']['updates'], 12)

    def test_agent_time_limit_checked_before_next_effect(self):
        bench = TicketBench()
        bench._started -= 3.0
        with self.assertRaises(BudgetExceeded):
            bench.call(dict(tool='update', target='T-A', status='ferme'))
        self.assertEqual(bench.snapshot()['T-A']['updates'], 0)

    def test_agent_snapshots_do_not_extend_capabilities(self):
        bench = TicketBench()
        snapshot = bench.snapshot()
        snapshot['host'] = {'status': 'ferme'}
        result = bench.call(dict(tool='read', target='T-A', status='ouvert'))
        result['status'] = 'ferme'
        self.assertNotIn('host', bench.snapshot())
        self.assertEqual(bench.snapshot()['T-A']['status'], 'ouvert')
