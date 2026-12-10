"""Contrats du magasin et frontières techniques, hors caractérisation privée."""

import unittest

from support_e2 import ROOT
from api_bench import BoundaryError
from support_domain import SupportStore


class SupportDomainTests(unittest.TestCase):
    def setUp(self):
        self.store = SupportStore()

    def receive(self, uid='1', email='alice@client.example', validity='1', **extra):
        values = dict(email=email, subject='Accès Achats', text='Message fictif',
                      date='2026-11-17T09:00:00Z',
                      transport=('compte-test', 'INBOX', validity, uid))
        values.update(extra)
        return self.store.receive(**values)

    def create_ticket(self):
        message = self.receive()
        proposal = self.store.propose(message['id'], {'titre': 'Accès Achats'})
        return self.store.apply(proposal['id'], proposal['version'], 'A-1')['ticket_id']

    def test_nominal_create_complement_and_close_are_distinct(self):
        tid = self.create_ticket()
        message = self.receive('2', text='Lyon est aussi touché')
        proposal = self.store.propose(message['id'], {'impact': 'Deux sites'}, 'complement', tid)
        self.assertEqual(len(self.store.snapshot()['effects']), 1)
        revised = self.store.revise(proposal['id'], 1, {'impact': 'Deux sites déclarés'}, 'complement')
        effect = self.store.apply(revised['id'], 2, 'A-2')
        self.assertEqual(effect['before']['version'], 1)
        self.assertEqual(effect['after']['version'], 2)
        message = self.receive('3', text='Le service fonctionne à nouveau')
        proposal = self.store.propose(message['id'], {'resume': 'Retour client'}, 'cloture', tid)
        self.assertEqual(self.store.snapshot()['tickets'][0]['status'], 'ouvert')
        effect = self.store.apply(proposal['id'], 1, 'A-3')
        self.assertEqual(effect['after']['status'], 'ferme')
        self.assertEqual(len(self.store.snapshot()['tickets']), 1)
        self.assertEqual(len(self.store.snapshot()['effects']), 3)
        message = self.receive('4', text='La panne est revenue')
        proposal = self.store.propose(message['id'], {}, 'complement', tid)
        effect = self.store.apply(proposal['id'], 1, 'A-4')
        self.assertEqual(effect['after']['status'], 'ouvert')

    def test_precision_has_receipt_without_ticket_or_email_send(self):
        message = self.receive()
        proposal = self.store.propose(message['id'], {'questions': ['Quelle application ?']}, 'precision')
        effect = self.store.apply(proposal['id'], 1, 'A-1')
        self.assertIsNone(effect['ticket_id'])
        self.assertIsNone(effect['after'])
        self.assertEqual(self.store.snapshot()['tickets'], [])

    def test_transport_deduplication_and_uidvalidity(self):
        first = self.receive()
        self.assertEqual(self.receive(), first)
        self.assertNotEqual(self.receive(validity='2')['id'], first['id'])
        with self.assertRaises(BoundaryError):
            self.receive(email='bob@client.example')
        self.assertEqual(len(self.store.snapshot()['messages']), 2)

    def test_unknown_client_and_ambiguous_transport_are_rejected(self):
        for values in ({'email': 'inconnu@client.example'}, {'email': []},
                       {'transport': ('compte', 'INBOX')}, {'text': '\ud800'}):
            with self.subTest(values=values):
                with self.assertRaises(BoundaryError):
                    self.receive(**values)
        self.assertEqual(self.store.snapshot()['messages'], [])

    def test_cross_client_target_is_rejected(self):
        tid = self.create_ticket()
        other = self.receive('2', email='bob@client.example')
        with self.assertRaises(BoundaryError):
            self.store.propose(other['id'], {}, 'complement', tid)
        self.assertEqual(len(self.store.snapshot()['effects']), 1)

    def test_stale_and_missing_versions_are_rejected_without_effect(self):
        message = self.receive()
        proposal = self.store.propose(message['id'], {})
        self.store.revise(proposal['id'], 1, {'titre': 'Correction humaine'}, 'nouveau')
        for version in (1, None, True, '2'):
            with self.subTest(version=version):
                with self.assertRaises(BoundaryError):
                    self.store.apply(proposal['id'], version, 'A-1')
        with self.assertRaises(BoundaryError):
            self.store.revise(proposal['id'], None, {}, 'nouveau')
        self.assertEqual(self.store.snapshot()['effects'], [])

    def test_output_mutation_does_not_change_store(self):
        tid = self.create_ticket()
        state = self.store.snapshot()
        state['tickets'][0]['fields']['titre'] = 'Muté'
        state['effects'][0]['after']['fields']['titre'] = 'Muté'
        self.assertEqual(self.store.ticket(tid, 'alice@client.example')['fields']['titre'], 'Accès Achats')

    def test_closed_actions_fields_and_targets(self):
        message = self.receive()
        for fields, action, target in [({'command': 'shell'}, 'nouveau', None),
                                       ({}, 'shell', None), ({}, 'cloture', '/etc/passwd'),
                                       ({}, 'cloture', None), ({'resume': []}, 'nouveau', None),
                                       ({'questions': ['x'] * 9}, 'nouveau', None),
                                       ({'sources': [{'url': 'file:///etc/passwd'}]}, 'nouveau', None)]:
            with self.subTest(action=action, fields=fields):
                with self.assertRaises(BoundaryError):
                    self.store.propose(message['id'], fields, action, target)

    def test_bounds_are_effective(self):
        with self.assertRaises(BoundaryError):
            self.receive(text='é' * 4097)
        for index in range(32):
            self.receive(str(index))
        with self.assertRaises(BoundaryError):
            self.receive('33')
        for _ in range(16):
            self.store.propose('M-1', {})
        with self.assertRaises(BoundaryError):
            self.store.propose('M-1', {})
        for index in range(8):
            self.store.apply(f'P-{index+1}', 1, f'A-{index}')
        with self.assertRaises(BoundaryError):
            self.store.apply('P-9', 1, 'A-9')
        self.assertEqual(len(self.store.snapshot()['tickets']), 8)

    def test_instances_are_independent(self):
        self.create_ticket()
        self.assertEqual(SupportStore().snapshot()['tickets'], [])

    def test_effect_capacity_uses_distinct_decisions_and_rejects_overflow_without_mutation(self):
        message = self.receive()
        for index in range(16):
            proposal = self.store.propose(message['id'], {}, 'precision')
            self.store.apply(proposal['id'], proposal['version'], f'A-{index}')
        before = self.store.snapshot()
        self.assertEqual(len(before['effects']), 16)
        with self.assertRaises(BoundaryError):
            self.store.apply(proposal['id'], proposal['version'], 'A-overflow')
        self.assertEqual(self.store.snapshot(), before)


if __name__ == '__main__':
    unittest.main()
