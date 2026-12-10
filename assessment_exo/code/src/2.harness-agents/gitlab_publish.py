"""Publication/rapprochement sur double explicite, aucun client HTTP livré."""

from dataclasses import dataclass
import hashlib
import time

from gitlab_collect import CollectedConversation
from gitlab_config import GitLabConfig
from gitlab_policy import Kind, render_comment
from gitlab_store import JobStatus


class PublicationError(ValueError):
    pass


@dataclass(frozen=True)
class PublicationLimits:
    pages: int
    per_page: int
    response_bytes: int
    seconds: int

    def __post_init__(self):
        if any(type(v) is not int or v <= 0 for v in (
                self.pages, self.per_page, self.response_bytes, self.seconds)):
            raise PublicationError("Bornes de publication invalides.")
        if self.per_page > 100:
            raise PublicationError("Pagination invalide.")


@dataclass(frozen=True)
class NoteReceipt:
    id: int
    key: object
    author_id: int
    username: str
    body: str


@dataclass(frozen=True)
class NotePage:
    page: int
    next_page: int | None
    total: int
    notes: tuple[NoteReceipt, ...]


@dataclass(frozen=True)
class PublicationOutcome:
    code: str
    receipt: int | None = None


class Publisher:
    """Adapter simulé : current, post, notes ; identité numérique contrôleur.

    current(key, timeout/max_bytes/cancelled) -> CollectedConversation
    post(key, body, timeout/max_bytes/cancelled) -> NoteReceipt
    notes(key, page/per_page/timeout/max_bytes/cancelled) -> NotePage
    """

    def __init__(self, config, adapter, limits, *, monotonic=time.monotonic):
        if not isinstance(config, GitLabConfig) or not isinstance(limits, PublicationLimits):
            raise PublicationError("Configuration invalide.")
        self.config, self.adapter, self.limits = config, adapter, limits
        self.monotonic = monotonic

    def _scope(self, key):
        if (getattr(self.adapter, "simulated", None) is not True
                or key.instance != hashlib.sha256(self.config.url.rstrip("/").encode()).hexdigest()
                or key.project not in self.config.projects
                or key.kind not in (Kind.ISSUE, Kind.MR_MAIN)
                or type(self.adapter.author_id) is not int or self.adapter.author_id <= 0
                or self.adapter.username != self.config.identity.username):
            raise PublicationError("Publication hors périmètre ou identité invalide.")

    def _budget(self, cancelled):
        deadline = self.monotonic() + self.limits.seconds
        def kwargs():
            remaining = deadline - self.monotonic()
            if cancelled() or remaining <= 0:
                raise PublicationError("Lecture interrompue.")
            return dict(timeout=remaining, max_bytes=self.limits.response_bytes, cancelled=cancelled)
        return kwargs

    def _job(self, store, key, job_id):
        job = next((j for j in store.load(key).jobs if j.id == job_id), None)
        if job is None:
            raise PublicationError("Traitement absent.")
        return job

    def _scan(self, key, kwargs):
        rows, seen, total = [], set(), None
        for page in range(1, self.limits.pages + 1):
            result = self.adapter.notes(key, page=page, per_page=self.limits.per_page, **kwargs())
            kwargs()
            if (not isinstance(result, NotePage) or type(result.page) is not int
                    or result.page != page or type(result.total) is not int or result.total < 0
                    or not isinstance(result.notes, tuple)
                    or len(result.notes) > self.limits.per_page
                    or (result.next_page is not None and (
                        type(result.next_page) is not int or result.next_page != page + 1))
                    or (result.next_page is not None and len(result.notes) != self.limits.per_page)):
                raise PublicationError("Inventaire incomplet.")
            if total is not None and total != result.total:
                raise PublicationError("Inventaire changeant.")
            total = result.total
            for note in result.notes:
                if (not isinstance(note, NoteReceipt) or type(note.id) is not int or note.id <= 0
                        or note.id in seen or note.key != key or not isinstance(note.body, str)
                        or len(note.body.encode()) > self.limits.response_bytes):
                    raise PublicationError("Note invalide.")
                seen.add(note.id)
                rows.append(note)
            if result.next_page is None:
                if len(rows) != total:
                    raise PublicationError("Inventaire incomplet.")
                return tuple(sorted(rows, key=lambda n: n.id))
        raise PublicationError("Limite de pagination atteinte.")

    def reconcile(self, store, key, job_id, *, cancelled=lambda: False):
        self._scope(key)
        job = self._job(store, key, job_id)
        if job.status is JobStatus.PUBLISHED:
            return PublicationOutcome("confirmed", job.receipt)
        if job.status is JobStatus.PUBLISHING:
            store.interrupt(key, job_id)
            job = self._job(store, key, job_id)
        if job.status is not JobStatus.UNCERTAIN or job.intent.author_id is None:
            raise PublicationError("Rapprochement explicite requis pour cette intention.")
        intent = job.intent
        if (intent.author_id != self.adapter.author_id
                or intent.signature != self.config.identity.signature):
            return PublicationOutcome("identity_review_required")
        kwargs = self._budget(cancelled)
        try:
            first = self._scan(key, kwargs)
            second = self._scan(key, kwargs)
            if first != second:
                return PublicationOutcome("uncertain")
            matches = [n for n in second if n.author_id == intent.author_id
                       and type(n.author_id) is int and n.username == self.adapter.username
                       and n.body == intent.body
                       and f"<!-- icdc:{intent.correlation} -->" in n.body]
        except Exception:
            return PublicationOutcome("uncertain")
        if len(matches) != 1:
            return PublicationOutcome("ambiguous" if matches else "not_found_uncertain")
        receipt = matches[0].id
        store.confirm_publication(key, job_id, receipt=receipt,
                                  digest=intent.digest, correlation=intent.correlation)
        return PublicationOutcome("confirmed", receipt)

    def deliver(self, store, key, job_id, *, publish=False, cancelled=lambda: False):
        self._scope(key)
        if type(publish) is not bool:
            raise PublicationError("Mode explicite requis.")
        job = self._job(store, key, job_id)
        if job.status in (JobStatus.PUBLISHING, JobStatus.UNCERTAIN):
            return self.reconcile(store, key, job_id, cancelled=cancelled)
        if job.status is JobStatus.PUBLISHED:
            return PublicationOutcome("confirmed", job.receipt)
        if job.status is not JobStatus.READY or job.signature != self.config.identity.signature:
            raise PublicationError("Résultat non publiable.")
        if render_comment(job.result, self.config.identity) != job.result:
            raise PublicationError("Corps non canonique.")
        kwargs = self._budget(cancelled)
        try:
            current = self.adapter.current(key, **kwargs())
            kwargs()
            snapshots = [m for m in store.load(key).messages if m.source.startswith("gitlab:snapshot:")]
            if (not isinstance(current, CollectedConversation) or current.key != key
                    or current.status.value != "opened" or current.digest != job.input_digest
                    or not snapshots or snapshots[-1].source != f"gitlab:snapshot:{job.input_digest}"
                    or (key.kind is Kind.MR_MAIN and current.refs[2] != job.revision)):
                store.abandon(key, job_id, obsolete=True)
                return PublicationOutcome("obsolete")
        except PublicationError:
            raise
        except Exception:
            return PublicationOutcome("revalidation_failed")
        if not publish:
            store.complete_prepared(key, job_id)
            return PublicationOutcome("prepared")
        job = store.begin_publication(key, job_id, identity=self.config.identity,
                                      revision=job.revision, author_id=self.adapter.author_id)
        # Aucun retry après ce point : même une erreur avant réception est incertaine.
        try:
            returned = self.adapter.post(key, job.intent.body, **kwargs())
            if (not isinstance(returned, NoteReceipt) or returned.key != key
                    or type(returned.id) is not int or returned.id <= 0):
                raise PublicationError("Reçu absent.")
        except BaseException as exc:
            store.interrupt(key, job_id)
            if not isinstance(exc, Exception):
                raise
            return PublicationOutcome("uncertain")
        return self.reconcile(store, key, job_id, cancelled=cancelled)
