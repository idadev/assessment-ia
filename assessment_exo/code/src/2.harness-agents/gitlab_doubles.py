"""Doubles explicitement scriptés ; aucune génération réelle ou exécution de commande."""

from gitlab_runtime import ExecutionTarget


class ScriptedProvider:
    simulated = True
    name = "scripted"

    def __init__(self, steps, *, model):
        self.model = model
        self.steps = iter(steps)
        self.calls = []

    def generate(self, request, *, timeout, max_bytes, cancelled):
        self.calls.append((request, timeout, max_bytes))
        step = next(self.steps)  # Fin de script = erreur, jamais repli vers une réponse inventée.
        if isinstance(step, BaseException):
            raise step
        return step


class ScriptedExecutor:
    simulated = True

    def __init__(self, target, steps):
        self.target = target
        self.steps = iter(steps)
        self.calls = []
        self.closed = False

    def run(self, command, *, timeout, max_bytes, cancelled):
        if self.closed:
            raise RuntimeError("Exécuteur simulé fermé.")
        self.calls.append((command, timeout, max_bytes))
        step = next(self.steps)
        if isinstance(step, BaseException):
            raise step
        return step

    def close(self):
        self.closed = True


class ScriptedExecutorFactory:
    simulated = True
    profile = "scripted-executor-v1"

    def __init__(self, steps):
        self.steps = tuple(steps)
        self.instances = []

    def open(self, target, *, timeout=None, cancelled=lambda: False):
        if not isinstance(target, ExecutionTarget):
            raise ValueError("Cible simulée invalide.")
        executor = ScriptedExecutor(target, self.steps)
        self.instances.append(executor)
        return executor
