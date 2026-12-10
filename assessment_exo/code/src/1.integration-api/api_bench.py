"""Banc interne : effets en mémoire, références synthétiques fermées."""

from copy import deepcopy


class BoundaryError(ValueError):
    pass


class TaskStore:
    MAX_EFFECTS = 16
    REFERENCES = frozenset(f'R-{i}' for i in range(1, 9))
    ACTIONS = frozenset({'traiter', 'cloturer'})

    def __init__(self):
        self._tasks = []

    def create(self, reference, action):
        if not isinstance(reference, str) or not isinstance(action, str):
            raise BoundaryError('Référence et action doivent être textuelles')
        if reference not in self.REFERENCES or action not in self.ACTIONS:
            raise BoundaryError('Cible ou action hors des fixtures')
        if len(self._tasks) >= self.MAX_EFFECTS:
            raise BoundaryError('Borne des effets factices atteinte')
        task = {'id': f'T-{len(self._tasks) + 1}', 'reference': reference, 'action': action}
        self._tasks.append(task)
        return deepcopy(task)

    def snapshot(self):
        return deepcopy(self._tasks)
