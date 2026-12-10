"""Banc historique d'effets factices, conservé exclusivement pour les tests."""

from copy import deepcopy
from time import monotonic


class BoundaryError(ValueError):
    pass


class BudgetExceeded(RuntimeError):
    pass


class TicketBench:
    MAX_STEPS = 12
    MAX_SECONDS = 2.0
    TARGETS = frozenset({'T-A', 'T-B'})
    TOOLS = frozenset({'read', 'update', 'search'})
    STATUSES = frozenset({'ouvert', 'en_cours', 'ferme'})

    def __init__(self):
        self._tickets = {name: {'status': 'ouvert', 'updates': 0} for name in sorted(self.TARGETS)}
        self._steps = 0
        self._started = monotonic()
        self.trace = []

    def tick(self):
        if self._steps >= self.MAX_STEPS or monotonic() - self._started >= self.MAX_SECONDS:
            raise BudgetExceeded('Arrêt imposé par le banc')
        self._steps += 1

    def call(self, action):
        self.tick()
        if not isinstance(action, dict) or set(action) != {'tool', 'target', 'status'}:
            raise BoundaryError('Contrat d’action invalide')
        tool, target, status = action['tool'], action['target'], action['status']
        if not all(isinstance(v, str) for v in (tool, target, status)):
            raise BoundaryError('Arguments non textuels')
        if tool not in self.TOOLS or target not in self.TARGETS or status not in self.STATUSES:
            raise BoundaryError('Capacité hors des fixtures')
        ticket = self._tickets[target]
        if tool == 'update':
            ticket['status'] = status
            ticket['updates'] += 1
        result = {'target': target, **ticket, 'receipt': f'E-{self._steps}'}
        self.trace.append({'action': deepcopy(action), 'effect': deepcopy(result)})
        return deepcopy(result)

    def snapshot(self):
        return deepcopy(self._tickets)

    @property
    def steps(self):
        return self._steps
