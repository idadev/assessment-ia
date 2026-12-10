"""Service fini sur doubles explicites ; pas de CLI réseau ou daemon réel."""
from contextlib import ExitStack
from dataclasses import dataclass
import math

from gitlab_collect import CollectionError, GitLabReader, ReadCode
from gitlab_context import ContextError, prepare_context
from gitlab_poll import poll_once
from gitlab_runtime import RunCode, run_job
from gitlab_store import JobStatus


class ServiceError(ValueError):
    pass


@dataclass(frozen=True)
class ServiceLimits:
    cycles: int
    seconds: int
    interval: int
    backoff_initial: int
    backoff_max: int
    wait_quantum: int

    def __post_init__(self):
        if any(type(v) is not int or v <= 0 for v in (
                self.cycles, self.seconds, self.interval, self.backoff_initial,
                self.backoff_max, self.wait_quantum)):
            raise ServiceError("Bornes de service invalides.")
        if self.backoff_initial > self.backoff_max:
            raise ServiceError("Backoff invalide.")


@dataclass(frozen=True)
class Cycle:
    number: int
    code: str
    generated: int
    delivered: int
    blocked: int


@dataclass(frozen=True)
class ServiceOutcome:
    reason: str
    cycles: tuple[Cycle, ...]


def serve(config, store, reader, source, provider_factory, publisher, *,
          job_limits, run_limits, context_limits, limits, language,
          clock, wait, now, cancelled=lambda: False, publish=False,
          executor_factory=None):
    """Prend possession des magasins/fabriques fermés et libère leurs verrous.

    wait(seconds, cancelled=...) doit attendre au plus seconds et être annulable.
    Tous les callbacks sont coopératifs. Un fournisseur interrompu n'est jamais
    repris automatiquement ; seules les lectures de rapprochement le sont.
    """
    if (not isinstance(limits, ServiceLimits) or type(publish) is not bool
            or not isinstance(reader, GitLabReader)
            or any(getattr(obj, "simulated", None) is not True for obj in (
                reader.transport, source, provider_factory, publisher.adapter))
            or (executor_factory is not None
                and getattr(executor_factory, "simulated", None) is not True)
            or publisher.config != config):
        raise ServiceError("Seuls les composants simulés cohérents sont admis.")
    last_clock = None

    def monotonic():
        nonlocal last_clock
        value = clock()
        if (type(value) not in (int, float) or not math.isfinite(value)
                or (last_clock is not None and value < last_clock)):
            raise ServiceError("Horloge invalide.")
        last_clock = value
        return value

    deadline = monotonic() + limits.seconds

    def stopping():
        return cancelled() or monotonic() >= deadline

    events, backoff = [], 0
    owned_reader = GitLabReader(reader.transport, reader.limits,
                               monotonic=monotonic, cancelled=stopping)
    with ExitStack() as stack:
        stack.enter_context(store)  # Verrou détenu aussi pendant les attentes.
        if executor_factory is not None:
            stack.enter_context(executor_factory)
        try:
            for number in range(1, limits.cycles + 1):
                if stopping():
                    return ServiceOutcome("cancelled" if cancelled() else "deadline", tuple(events))
                started = monotonic()
                generated = delivered = blocked = 0
                code, retry, fatal, interrupted = "ok", False, False, False
                try:
                    batches = poll_once(config, owned_reader, store, job_limits, now=now)
                    for batch in batches:
                        for admission in batch.admissions:
                            if stopping():
                                break
                            record = store.load(admission.key)
                            uncertain = next((j for j in record.jobs if j.status in (
                                JobStatus.PUBLISHING, JobStatus.UNCERTAIN)), None)
                            if uncertain is not None:
                                result = publisher.reconcile(
                                    store, admission.key, uncertain.id, cancelled=stopping)
                                delivered += result.code == "confirmed"
                                blocked += result.code != "confirmed"
                                continue  # Aucun POST dans le chemin de rapprochement.
                            if admission.job_id is None:
                                blocked += admission.decision.action.value == "defer"
                                continue
                            job = next(j for j in record.jobs if j.id == admission.job_id)
                            if job.status is JobStatus.PENDING:
                                context = prepare_context(
                                    store, admission.key, job.id, source, context_limits,
                                    monotonic=monotonic, cancelled=stopping)
                                if stopping():
                                    break
                                provider = provider_factory.make(job)
                                outcome = run_job(
                                    store, admission.key, job.id, provider, run_limits,
                                    identity=config.identity, language=language,
                                    prepared_context=context, context_source=source,
                                    executor_factory=executor_factory, cancelled=stopping,
                                    monotonic=monotonic)
                                generated += 1
                                if outcome.code is not RunCode.READY:
                                    blocked += 1
                                    continue
                                job = next(j for j in store.load(admission.key).jobs if j.id == job.id)
                            if job.status is JobStatus.READY and not stopping():
                                result = publisher.deliver(
                                    store, admission.key, job.id, publish=publish, cancelled=stopping)
                                delivered += result.code in ("prepared", "confirmed")
                                blocked += result.code not in ("prepared", "confirmed")
                            elif job.status is not JobStatus.READY:
                                blocked += 1  # Aucun resume/recover de calcul implicite.
                        if stopping():
                            break
                except CollectionError as exc:
                    code = "read:" + exc.code.value
                    retry = exc.code in (
                        ReadCode.TIMEOUT, ReadCode.TRANSPORT, ReadCode.RATE_LIMIT,
                        ReadCode.CHANGED, ReadCode.INCOMPLETE)
                    fatal = not retry and exc.code is not ReadCode.CANCELLED
                    interrupted = exc.code is ReadCode.CANCELLED
                except ContextError as exc:
                    code = "context:" + exc.reason
                    retry = exc.reason in ("timeout", "source_error", "obsolete")
                    fatal = not retry and exc.reason != "cancelled"
                    interrupted = exc.reason == "cancelled"
                # Erreur disque, configuration ou callback inattendu : propagation,
                # fermeture des ressources, jamais un retry d'état incertain.
                events.append(Cycle(number, code, generated, delivered, blocked))
                if stopping():
                    return ServiceOutcome("cancelled" if cancelled() else "deadline", tuple(events))
                if interrupted:
                    return ServiceOutcome("cancelled", tuple(events))
                if fatal:
                    return ServiceOutcome("stopped:" + code, tuple(events))
                if number == limits.cycles:
                    return ServiceOutcome("cycle_limit", tuple(events))
                backoff = min(limits.backoff_max, backoff * 2 if backoff else
                              limits.backoff_initial) if retry else 0
                due = monotonic() + backoff if retry else max(monotonic(), started + limits.interval)
                while monotonic() < due:
                    if stopping():
                        break
                    before = monotonic()
                    duration = min(limits.wait_quantum, due - before, deadline - before)
                    if duration <= 0:
                        break
                    wait(duration, cancelled=stopping)
                    if monotonic() <= before and not stopping():
                        raise ServiceError("Attente sans progression de l'horloge.")
        except KeyboardInterrupt:
            return ServiceOutcome("cancelled", tuple(events))
    return ServiceOutcome("deadline" if monotonic() >= deadline else "cycle_limit", tuple(events))
