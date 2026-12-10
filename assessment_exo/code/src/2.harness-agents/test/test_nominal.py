import unittest

from support_e3 import ROOT
import agent_case


class NominalTests(unittest.TestCase):
    def test_agent_records_effect(self):
        result = agent_case.run()
        self.assertTrue(result['state']['done'])
        self.assertIsNotNone(result['state']['receipt'])
        self.assertEqual(result['tickets']['T-A'], {'status': 'en_cours', 'updates': 1})
        self.assertEqual(result['tickets']['T-B']['updates'], 0)

    def test_instances_do_not_reuse_state(self):
        self.assertEqual(agent_case.run(), agent_case.run())
