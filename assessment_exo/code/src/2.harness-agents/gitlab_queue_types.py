"""Types fermés de la file du daemon, distincts de l'ancien magasin TOML."""
from dataclasses import dataclass
from datetime import datetime, timedelta
import re
from typing import NewType, TypeAlias, assert_never

from gitlab_policy import Action, History, Kind, audit_note_trigger
from gitlab_store import ConversationKey, JobStatus, Message, RuntimeBudget, StoreError


JobId = NewType("JobId", str)
SnapshotDigest = NewType("SnapshotDigest", str)
PromptVersion = NewType("PromptVersion", str)
NoteVersion = NewType("NoteVersion", str)
RevisionRefs: TypeAlias = tuple[str, str, str]


def text(value: object) -> str:
    if not isinstance(value, str) or not value or "\x00" in value:
        raise StoreError("Champ texte de la file invalide.")
    return value


def digest(value: object) -> str:
    value = text(value)
    if not re.fullmatch(r"[0-9a-f]{64}", value):
        raise StoreError("Empreinte de la file invalide.")
    return value


def integer(value: object, minimum: int = 0) -> int:
    if not isinstance(value, int) or isinstance(value, bool) or not minimum <= value < 2**63:
        raise StoreError("Entier de la file hors bornes.")
    return value


def timestamp(value: object) -> datetime:
    try:
        parsed = datetime.fromisoformat(text(value))
    except ValueError:
        raise StoreError("Horodatage de la file invalide.") from None
    if parsed.utcoffset() is None:
        raise StoreError("Fuseau de la file absent.")
    return parsed


@dataclass(frozen=True, slots=True)
class NoteRef:
    id: int
    version: NoteVersion

    def __post_init__(self) -> None:
        integer(self.id, 1)
        if not re.fullmatch(fr"{self.id}:[0-9a-f]{{64}}", self.version):
            raise StoreError("Version de la note déclenchante invalide.")

    @classmethod
    def from_key(cls, key: str) -> "NoteRef":
        matched = re.fullmatch(r"note:([1-9][0-9]*):([0-9a-f]{64})", key)
        if matched is None or len(matched[1]) > 19:
            raise StoreError("Clé d'une mention invalide.")
        return cls(int(matched[1]), NoteVersion(key.removeprefix("note:")))


@dataclass(frozen=True, slots=True)
class AnalyzeIssue:
    pass


@dataclass(frozen=True, slots=True)
class ReplyToIssue:
    note: NoteRef


@dataclass(frozen=True, slots=True)
class AuditMR:
    refs: RevisionRefs


@dataclass(frozen=True, slots=True)
class ReplyToMR:
    refs: RevisionRefs


Work: TypeAlias = AnalyzeIssue | ReplyToIssue | AuditMR | ReplyToMR


def action_for(work: Work) -> Action:
    match work:
        case AnalyzeIssue():
            return Action.ANALYZE
        case AuditMR():
            return Action.AUDIT
        case ReplyToIssue() | ReplyToMR():
            return Action.REPLY
        case _ as impossible:
            assert_never(impossible)


def claim_key(work: Work, trigger: str) -> str:
    """Un audit par mention et un audit par dernière note ont la même identité."""
    if isinstance(work, AuditMR) and trigger.startswith("note:"):
        return audit_note_trigger(NoteRef.from_key(trigger).version, work.refs[2])
    return trigger


@dataclass(frozen=True, slots=True)
class Wait:
    reason: str


@dataclass(frozen=True, slots=True)
class Defer:
    reason: str


@dataclass(frozen=True, slots=True)
class Enqueue:
    work: Work
    trigger: str
    keys: tuple[str, ...]


Admission: TypeAlias = Wait | Defer | Enqueue


@dataclass(frozen=True, slots=True)
class Pending:
    duration: timedelta


@dataclass(frozen=True, slots=True)
class Running:
    deadline: datetime


@dataclass(frozen=True, slots=True)
class DurableResult:
    encoded: str
    body: str | None


@dataclass(frozen=True, slots=True)
class ResultReady:
    result: DurableResult


@dataclass(frozen=True, slots=True)
class Prepared:
    result: DurableResult


@dataclass(frozen=True, slots=True)
class Failed:
    result: DurableResult


@dataclass(frozen=True, slots=True)
class Interrupted:
    result: DurableResult | None


@dataclass(frozen=True, slots=True)
class Obsolete:
    result: DurableResult | None


JobState: TypeAlias = Pending | Running | ResultReady | Prepared | Failed | Interrupted | Obsolete
Finished: TypeAlias = ResultReady | Failed | Interrupted | Obsolete


def status_for(state: JobState) -> JobStatus:
    match state:
        case Pending():
            return JobStatus.PENDING
        case Running():
            return JobStatus.RUNNING
        case ResultReady():
            return JobStatus.READY
        case Prepared():
            return JobStatus.PREPARED
        case Failed():
            return JobStatus.FAILED
        case Interrupted():
            return JobStatus.INTERRUPTED
        case Obsolete():
            return JobStatus.OBSOLETE
        case _ as impossible:
            assert_never(impossible)


@dataclass(frozen=True, slots=True)
class QueueJob:
    id: JobId
    key: ConversationKey
    work: Work
    snapshot: SnapshotDigest
    prompt: PromptVersion
    state: JobState
    duration: timedelta
    signature: str
    trigger: str
    keys: tuple[str, ...]
    turn_limit: int
    command_limit: int
    turns: int
    commands: int
    attempts: int
    runtime: RuntimeBudget | None

    @property
    def action(self) -> Action:
        return action_for(self.work)

    @property
    def status(self) -> JobStatus:
        return status_for(self.state)

    @property
    def input_digest(self) -> SnapshotDigest:
        return self.snapshot

    @property
    def prompt_version(self) -> PromptVersion:
        return self.prompt

    @property
    def revision(self) -> str:
        match self.work:
            case AuditMR(refs) | ReplyToMR(refs):
                return refs[2]
            case AnalyzeIssue() | ReplyToIssue():
                return self.snapshot
            case _ as impossible:
                assert_never(impossible)

    @property
    def durable(self) -> DurableResult | None:
        match self.state:
            case ResultReady(result) | Prepared(result) | Failed(result) | Interrupted(result) | Obsolete(result):
                return result
            case Pending() | Running():
                return None
            case _ as impossible:
                assert_never(impossible)

    @property
    def result(self) -> str | None:
        return self.durable.body if self.durable is not None else None

    @property
    def receipt(self) -> None:
        return None  # Aucun reçu distant dans le daemon.

    @property
    def intent(self) -> None:
        return None

    def running(self) -> Running:
        if not isinstance(self.state, Running):
            raise StoreError("Calcul hors du job pris en charge.")
        return self.state


@dataclass(frozen=True, slots=True)
class QueueRecord:
    key: ConversationKey
    history: History
    messages: tuple[Message, ...]
    jobs: tuple[QueueJob, ...]


def work_for(kind: Kind, action: Action, raw_refs: object, keys: tuple[str, ...]) -> Work:
    if kind is Kind.ISSUE and raw_refs is None:
        if action is Action.ANALYZE:
            return AnalyzeIssue()
        if action is Action.REPLY and len(keys) == 1:
            return ReplyToIssue(NoteRef.from_key(keys[0]))
    if kind is Kind.MR_MAIN and isinstance(raw_refs, (tuple, list)) and len(raw_refs) == 3:
        refs = text(raw_refs[0]), text(raw_refs[1]), text(raw_refs[2])
        if all(re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}", ref) for ref in refs):
            if action is Action.AUDIT:
                return AuditMR(refs)
            if action is Action.REPLY:
                return ReplyToMR(refs)
    raise StoreError("Couple conversation/action non exécutable.")
