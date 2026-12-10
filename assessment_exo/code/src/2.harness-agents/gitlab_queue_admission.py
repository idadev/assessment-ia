"""Admission transactionnelle d'un projet déjà collecté."""
from collections.abc import Callable
from datetime import datetime
from typing import assert_never

from gitlab_collect import CollectedConversation
from gitlab_config import AgentIdentity
from gitlab_policy import Action, History, Kind, Status, decide
from gitlab_prompts import Prompt
from gitlab_queue import SQLiteQueue
from gitlab_queue_types import (
    Admission, Defer, Enqueue, Interrupted, Pending, QueueJob, Wait, action_for, claim_key, work_for,
)
from gitlab_store import ConversationKey, JobStatus, StoreError


def _decision(conversation: CollectedConversation, history: History,
              identity: AgentIdentity, claimed: frozenset[str]) -> Admission:
    if conversation.status is Status.OPENED and any(n.system for n in conversation.main_notes):
        return Defer("system_note_policy_pending")
    choice = decide(conversation.policy_snapshot, identity, history, claimed=claimed)
    match choice.action:
        case Action.WAIT:
            return Wait(choice.reason)
        case Action.DEFER:
            return Defer(choice.reason)
        case Action.ANALYZE | Action.AUDIT | Action.REPLY:
            keys = tuple(sorted(choice.completed_keys))
            if choice.trigger is None:
                raise StoreError("Déclencheur d'admission absent.")
            return Enqueue(work_for(conversation.key.kind, choice.action, conversation.refs, keys),
                           choice.trigger, keys)
        case _ as impossible:
            assert_never(impossible)


def incompatible_job(job: QueueJob, identity: AgentIdentity, prompt: Callable[[Kind, Action], Prompt]) -> bool:
    if job.signature != identity.signature:
        return True
    version: str = prompt(job.key.kind, job.action).version
    return job.prompt_version != version


def admit_project(store: SQLiteQueue, project: int, conversations: tuple[CollectedConversation, ...],
                  checkpoint: datetime,
                  prompt: Callable[[Kind, Action], Prompt]) -> tuple[int, tuple[ConversationKey, ...]]:
    """Aucun job du lot ne peut être exécuté tant que son curseur n'est pas durable."""
    identity = store.settings.forge.identity
    blocked = 0
    incompatible: list[ConversationKey] = []
    with store.transaction():
        seen = {conversation.key for conversation in conversations}
        for key, job_id in store.pending():
            if key.project == project and key not in seen:
                store.obsolete(store.job(key, job_id))
        for conversation in conversations:
            key = conversation.key
            if key.project != project:
                raise StoreError("Conversation hors du projet collecté.")
            store.create(key)
            store.record_snapshot(conversation)
            record = store.load(key)
            active = next((j for j in record.jobs if isinstance(j.state, (Pending, Interrupted))), None)
            if active is not None:
                if incompatible_job(active, identity, prompt):
                    blocked += 1
                    incompatible.append(key)
                    continue
                if active.snapshot == conversation.digest:
                    blocked += isinstance(active.state, Interrupted)
                    continue
                store.obsolete(active)
            claimed = frozenset(claim_key(job.work, job.trigger) for job in record.jobs if job.attempts > 0)
            admission = _decision(conversation, record.history, identity, claimed)
            match admission:
                case Defer():
                    blocked += 1
                    continue
                case Enqueue(work, trigger, _):
                    # Un changement d'empreinte seul ne permet jamais de rejouer
                    # un calcul qui avait déjà pris en charge le même événement.
                    if claim_key(work, trigger) in claimed:
                        blocked += 1
                        continue
                    job = store.schedule(conversation, admission, prompt(key.kind, action_for(work)).version)
                    if job.status in (JobStatus.FAILED, JobStatus.OBSOLETE):
                        blocked += 1
                case Wait():
                    pass
                case _ as impossible:
                    assert_never(impossible)
            comments = conversation.policy_snapshot.comments
            last_id = comments[-1].id if comments else None
            if record.history.previous_last_id != last_id:
                store.observe_last(key, last_id)
        store.advance_cursor(project, checkpoint)
    return blocked, tuple(incompatible)
