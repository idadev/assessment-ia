"""Un passage sur transport injecté : collecte → journal → job → curseur."""

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import hashlib

from gitlab_collect import CollectionError, GitLabReader, ReadCode
from gitlab_config import GitLabConfig
from gitlab_policy import Action, Decision, Status, decide
from gitlab_prompts import load_prompt
from gitlab_store import ConversationKey, JobStatus, Store, StoreError


@dataclass(frozen=True)
class JobLimits:
    seconds: int
    turns: int
    commands: int

    def __post_init__(self):
        for value in (self.seconds, self.turns, self.commands):
            if type(value) is not int or not 0 <= value <= 2**63 - 1:
                raise StoreError("Limite de job invalide.")
        if self.seconds == 0:
            raise StoreError("Échéance de job requise.")


@dataclass(frozen=True)
class Admission:
    key: ConversationKey
    decision: Decision
    job_id: str | None = None


@dataclass(frozen=True)
class PollBatch:
    project: int
    checkpoint: datetime
    admissions: tuple[Admission, ...]


def _admit(store, conversation, identity, limits, now, prompt_loader=None):
    prompt_loader = prompt_loader or load_prompt
    key = conversation.key
    record = store.create(key)
    message = conversation.message
    digest = conversation.digest
    # Le contenu complet est durable avant toute intention de traitement.
    record = store.record_input(key, message)
    unsettled = (JobStatus.PUBLISHING, JobStatus.UNCERTAIN)
    if any(j.status in unsettled for j in record.jobs):
        return Admission(key, Decision(Action.DEFER, "reconciliation_required"))
    if any(j.status is JobStatus.RUNNING for j in record.jobs):
        return Admission(key, Decision(Action.DEFER, "recovery_required"))
    active = next((j for j in record.jobs if j.status in (
        JobStatus.PENDING, JobStatus.INTERRUPTED, JobStatus.READY)), None)
    if active and (active.input_digest is None or active.signature != identity.signature
                   or active.prompt_version != prompt_loader(active.action).version):
        return Admission(key, Decision(Action.DEFER, "configuration_review_required"))
    if active and active.input_digest == digest:
        return Admission(key, Decision(active.action, "existing_job"), active.id)
    if active:
        store.abandon(key, active.id, obsolete=True)
        record = store.load(key)
    snapshot = conversation.policy_snapshot
    if snapshot.status is Status.OPENED and any(n.system for n in conversation.main_notes):
        decision = Decision(Action.DEFER, "system_note_policy_pending")
    else:
        decision = decide(snapshot, identity, record.history)
    job_id = None
    if decision.action in (Action.ANALYZE, Action.AUDIT, Action.REPLY):
        job = store.schedule(
            key, decision, revision=snapshot.revision or digest,
            prompt_version=prompt_loader(decision.action).version, identity=identity,
            expires_at=now + timedelta(seconds=limits.seconds),
            turn_limit=limits.turns, command_limit=limits.commands, input_digest=digest,
        )
        job_id = job.id
        if job.status in (JobStatus.FAILED, JobStatus.OBSOLETE):
            return Admission(key, Decision(Action.DEFER, "terminal_job_not_retried"), job_id)
    # Pas d'observation anticipée qui effacerait la preuve d'une suppression.
    if decision.action is not Action.DEFER:
        last_id = snapshot.comments[-1].id if snapshot.comments else None
        if record.history.previous_last_id != last_id:
            store.observe_last(key, last_id)
    return Admission(key, decision, job_id)


def poll_once(config, reader, store, job_limits, *, now=None, prompt_loader=None):
    """Pas de boucle infinie, modèle, shell, POST, récupération ou retry implicite."""
    if (not isinstance(config, GitLabConfig) or not isinstance(reader, GitLabReader)
            or not isinstance(store, Store) or not isinstance(job_limits, JobLimits)):
        raise CollectionError(ReadCode.INVALID)
    instant = now or (lambda: datetime.now(timezone.utc))
    instance = hashlib.sha256(config.url.rstrip("/").encode()).hexdigest()
    batches = []
    for project in config.projects:
        started = instant()
        if not isinstance(started, datetime) or started.tzinfo is None or started.utcoffset() is None:
            raise CollectionError(ReadCode.INVALID)
        previous = store.cursor(instance, project)
        conversations = reader.collect_project(instance, project)
        admissions, jobs = [], []
        for conversation in conversations:
            reader.check()
            admission = _admit(store, conversation, config.identity, job_limits, started, prompt_loader)
            admissions.append(admission)
            if admission.job_id is not None:
                jobs.append((admission.key, admission.job_id))
        reader.check()
        # Repère de passage complet, pas un filtre updated_after : recouvrement total.
        checkpoint = max(started, previous) if previous is not None else started
        store.advance_cursor(instance, project, checkpoint, tuple(jobs))
        batches.append(PollBatch(project, checkpoint, tuple(admissions)))
    return tuple(batches)
