"""Décisions pures sur snapshots complets, sans API, modèle, disque ou effet."""

from dataclasses import dataclass
from datetime import datetime
from enum import Enum
import hashlib
import re

from gitlab_config import AgentIdentity


class PolicyError(ValueError):
    pass


class Kind(str, Enum):
    ISSUE = "issue"
    MR_MAIN = "mr_main"
    MR_DISCUSSION = "mr_discussion"
    REPOSITORY = "repository"


class Status(str, Enum):
    OPENED = "opened"
    CLOSED = "closed"
    MERGED = "merged"
    RESOLVED = "resolved"


class Action(str, Enum):
    WAIT = "wait"
    DEFER = "defer"
    ANALYZE = "analyze"
    AUDIT = "audit"
    REPLY = "reply"


@dataclass(frozen=True)
class Comment:
    id: int
    created_at: datetime
    body: str

    def __post_init__(self):
        if type(self.id) is not int or self.id <= 0:
            raise PolicyError("Identifiant de commentaire invalide.")
        if (not isinstance(self.created_at, datetime) or self.created_at.tzinfo is None
                or self.created_at.utcoffset() is None):
            raise PolicyError("Date de commentaire sans fuseau.")
        if not isinstance(self.body, str):
            raise PolicyError("Corps de commentaire invalide.")

    @property
    def version(self):
        digest = hashlib.sha256(self.body.encode("utf-8")).hexdigest()
        return f"{self.id}:{digest}"


@dataclass(frozen=True)
class Snapshot:
    kind: Kind
    status: Status
    comments: tuple[Comment, ...] = ()
    revision: str | None = None
    complete: bool = True

    def __post_init__(self):
        if not isinstance(self.kind, Kind) or not isinstance(self.status, Status):
            raise PolicyError("Type ou statut inconnu.")
        if self.kind is Kind.ISSUE and self.status is Status.MERGED:
            raise PolicyError("Une issue ne peut pas être fusionnée.")
        if (not isinstance(self.comments, tuple)
                or any(not isinstance(c, Comment) for c in self.comments)
                or len({c.id for c in self.comments}) != len(self.comments)):
            raise PolicyError("Commentaires invalides ou dupliqués.")
        if type(self.complete) is not bool:
            raise PolicyError("Complétude invalide.")
        if self.kind is not Kind.ISSUE and (
                not isinstance(self.revision, str)
                or not re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}", self.revision)):
            raise PolicyError("SHA de MR absent ou invalide.")


@dataclass(frozen=True)
class History:
    """Historique de cette conversation seulement, à fournir par le magasin futur."""
    last_audit_revision: str | None = None
    handled: frozenset[str] = frozenset()
    previous_last_id: int | None = None
    last_response_id: int | None = None

    def __post_init__(self):
        if self.last_audit_revision is not None and (
                not isinstance(self.last_audit_revision, str)
                or not re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}", self.last_audit_revision)):
            raise PolicyError("Révision d'audit invalide.")
        if not isinstance(self.handled, frozenset) or any(
                not isinstance(v, str) for v in self.handled):
            raise PolicyError("Historique de traitements invalide.")
        for value in (self.previous_last_id, self.last_response_id):
            if value is not None and (type(value) is not int or value <= 0):
                raise PolicyError("Référence de commentaire invalide.")


@dataclass(frozen=True)
class Decision:
    action: Action
    reason: str
    trigger: str | None = None
    note_version: str | None = None

    @property
    def completed_keys(self):
        """À sauvegarder seulement après réussite du job, pas à l'admission."""
        return frozenset(key for key in (
            self.trigger, f"note:{self.note_version}" if self.note_version else None
        ) if key is not None)


def is_signed(body: str, identity: AgentIdentity) -> bool:
    """Ligne finale exacte ; tolère un unique LF/CRLF terminal, pas des espaces."""
    if body.endswith("\r\n"):
        body = body[:-2]
    elif body.endswith("\n"):
        body = body[:-1]
    return body.split("\n")[-1] == identity.signature


def is_mentioned(body: str, identity: AgentIdentity) -> bool:
    pattern = rf"(?<![\w@\\])@{re.escape(identity.username)}(?![\w.-])"
    return re.search(pattern, body) is not None


def render_comment(body: str, identity: AgentIdentity) -> str:
    """Le contrôleur signe, jamais le fournisseur. Pas de quick action GitLab."""
    if not isinstance(body, str) or "\x00" in body:
        raise PolicyError("Réponse invalide.")
    if re.search(r"(?m)^\s*/[A-Za-z]", body):
        raise PolicyError("Quick action interdite.")
    if is_signed(body, identity):
        body = body.rstrip("\r\n")[:-len(identity.signature)]
    body = body.rstrip()
    if not body or re.search(r"(?m)^\s*// Signed-by:", body):
        raise PolicyError("Corps vide ou signature fournisseur ambiguë.")
    return f"{body}\n\n{identity.signature}"


def audit_note_trigger(note_version: str, revision: str | None) -> str:
    if revision is None:
        raise PolicyError("Révision absente pour une note d'audit.")
    return f"audit:{note_version}:{revision}"


def decide(snapshot: Snapshot, identity: AgentIdentity, history: History, *,
           claimed: frozenset[str] = frozenset()) -> Decision:
    """Admission uniquement ; ne marque rien comme traité et ne publie rien."""
    if snapshot.status is not Status.OPENED:
        return Decision(Action.WAIT, "inactive")
    if snapshot.kind is Kind.MR_DISCUSSION:
        return Decision(Action.WAIT, "not_main_thread")
    if not snapshot.complete:
        return Decision(Action.DEFER, "incomplete_comments")
    comments = sorted(snapshot.comments, key=lambda c: (c.created_at, c.id))
    ids = {c.id for c in comments}

    def known_edit(comment):
        prefix = f"note:{comment.id}:"
        return (f"note:{comment.version}" not in history.handled
                and any(key.startswith(prefix) for key in history.handled))

    # Une mention nouvelle peut justifier une réponse même si notre message est dernier.
    # Notre propre signature contient @username : ne jamais la traiter comme mention.
    for comment in comments:
        trigger = f"note:{comment.version}"
        if (not is_signed(comment.body, identity) and is_mentioned(comment.body, identity)
                and trigger not in history.handled):
            changed = (snapshot.kind is Kind.MR_MAIN
                       and snapshot.revision != history.last_audit_revision)
            # Un audit demandé par une note ne doit pas être redemandé comme chat.
            action = Action.AUDIT if changed and not is_signed(comments[-1].body, identity) else Action.REPLY
            claim = audit_note_trigger(comment.version, snapshot.revision) if action is Action.AUDIT else trigger
            if claim in claimed:
                continue
            if known_edit(comment):
                return Decision(Action.DEFER, "comment_edit_policy_pending")
            return Decision(action, "mention", trigger, comment.version)
    deleted = (history.previous_last_id is not None
               and history.previous_last_id == history.last_response_id
               and history.previous_last_id not in ids)
    frontier = ",".join(c.version for c in comments)
    if deleted and (comments or snapshot.kind is not Kind.ISSUE):
        digest = hashlib.sha256(frontier.encode()).hexdigest()
        trigger = f"deleted:{history.last_response_id}:{snapshot.revision}:{digest}"
        if trigger not in history.handled:
            if snapshot.kind is Kind.ISSUE:
                action = Action.ANALYZE
            else:
                action = (Action.AUDIT if snapshot.kind is Kind.MR_MAIN
                          and snapshot.revision != history.last_audit_revision else Action.REPLY)
            return Decision(action, "deleted_last_response", trigger,
                            comments[-1].version if comments else None)
    if not comments:
        if snapshot.kind is Kind.ISSUE:
            return Decision(Action.DEFER, "empty_issue_policy_pending")
        trigger = f"initial:{snapshot.revision}"
        if trigger not in history.handled and snapshot.revision != history.last_audit_revision:
            return Decision(Action.AUDIT, "empty_mr", trigger)
        return Decision(Action.WAIT, "already_audited")
    last = comments[-1]
    if is_signed(last.body, identity):
        return Decision(Action.WAIT, "agent_last")
    if known_edit(last):
        return Decision(Action.DEFER, "comment_edit_policy_pending")
    changed = snapshot.kind is Kind.MR_MAIN and snapshot.revision != history.last_audit_revision
    trigger = audit_note_trigger(last.version, snapshot.revision) if changed else f"note:{last.version}"
    if trigger in history.handled:
        return Decision(Action.WAIT, "already_handled")
    if snapshot.kind is Kind.ISSUE:
        return Decision(Action.ANALYZE, "external_last", trigger, last.version)
    if changed:
        return Decision(Action.AUDIT, "changed_code", trigger, last.version)
    return Decision(Action.REPLY, "conversation_only", trigger, last.version)
