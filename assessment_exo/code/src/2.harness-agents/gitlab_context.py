"""Contexte versionné par job sur source injectée simulée, sans HTTP ni checkout."""

from dataclasses import asdict, dataclass
import difflib
import hashlib
import json
import re
import time

from gitlab_collect import CollectedConversation
from gitlab_policy import Action, Kind
from gitlab_store import ConversationKey, JobStatus, Message


class ContextError(ValueError):
    """Motif fermé ; jamais le texte d'une source ou son exception."""

    def __init__(self, reason):
        self.reason = reason
        super().__init__(f"Contexte refusé : {reason}.")


def _integer(value, minimum=0):
    if type(value) is not int or not minimum <= value <= 2**63 - 1:
        raise ContextError("invalid")


def _text(value):
    if not isinstance(value, str) or "\x00" in value:
        raise ContextError("invalid")
    try:
        value.encode("utf-8")
    except UnicodeError:
        raise ContextError("invalid") from None
    return value


def _json(value):
    return json.dumps(value, ensure_ascii=True, sort_keys=True, separators=(",", ":"))


def _path(value):
    _text(value)
    parts = value.split("/")
    if (not value or len(value.encode()) > 1024 or "\\" in value or ":" in value
            or any(ord(c) < 32 or ord(c) == 127 for c in value)
            or any(p in ("", ".", "..", ".git", "gitlab.toml") or p.startswith(".env")
                   for p in parts)):
        raise ContextError("unsafe_path")
    return value


@dataclass(frozen=True)
class ContextLimits:
    files: int
    file_bytes: int
    file_lines: int
    history_jobs: int
    context_bytes: int
    source_seconds: int

    def __post_init__(self):
        for name, value in asdict(self).items():
            _integer(value, 0 if name == "history_jobs" else 1)


@dataclass(frozen=True)
class DiffRequest:
    key: ConversationKey
    refs: tuple[str, str, str]  # merge-base, target HEAD at version, source HEAD

    def __post_init__(self):
        if (not isinstance(self.key, ConversationKey) or self.key.kind is not Kind.MR_MAIN
                or not isinstance(self.refs, tuple) or len(self.refs) != 3
                or any(not isinstance(sha, str) or not re.fullmatch(
                    r"[0-9a-f]{40}|[0-9a-f]{64}", sha) for sha in self.refs)):
            raise ContextError("invalid")


@dataclass(frozen=True)
class FileChange:
    """Blobs normalisés aux révisions base/head ; None signifie absence du fichier."""

    old_path: str | None
    new_path: str | None
    before: str | None
    after: str | None
    old_mode: str = "100644"
    new_mode: str = "100644"
    omitted: str | None = None

    def __post_init__(self):
        for value in (self.old_path, self.new_path):
            if value is not None:
                _path(value)
        if self.old_path is None and self.new_path is None:
            raise ContextError("invalid")
        for value in (self.before, self.after):
            if value is not None:
                _text(value)
        if self.omitted not in (None, "binary", "truncated", "collapsed", "too_large",
                                "unavailable", "submodule", "symlink"):
            raise ContextError("invalid")
        if self.old_mode not in ("100644", "100755", "120000", "160000") or self.new_mode not in (
                "100644", "100755", "120000", "160000"):
            raise ContextError("invalid")


@dataclass(frozen=True)
class DiffPacket:
    request: DiffRequest
    version: int
    total_files: int
    state: str
    files: tuple[FileChange, ...]
    complete: bool

    def __post_init__(self):
        _integer(self.version, 1)
        _integer(self.total_files)
        if (not isinstance(self.request, DiffRequest) or type(self.complete) is not bool
                or self.state not in ("collected", "overflow", "without_files", "truncated")
                or not isinstance(self.files, tuple)
                or any(not isinstance(f, FileChange) for f in self.files)):
            raise ContextError("invalid")


def _history(record, job, limit):
    """Seulement les résultats propres à cette conversation, antérieurs au job."""
    position = next(i for i, candidate in enumerate(record.jobs) if candidate.id == job.id)
    previous = [candidate for candidate in record.jobs[:position] if candidate.result is not None]
    selected = previous[-limit:] if limit else []
    return {
        "results_are_untrusted_claims": True,
        "omitted_job_ids": [j.id for j in previous[:len(previous) - len(selected)]],
        "results": [{
            "job_id": j.id, "action": j.action.value, "status": j.status.value,
            "revision": j.revision, "input_digest": j.input_digest,
            "prompt_version": j.prompt_version, "receipt": j.receipt, "body": j.result,
        } for j in selected],
    }


def _code(packet, request, limits, check):
    if packet is None:
        return {"coverage": "metadata_only_no_diff", "reasons": ["diff_absent"], "files": []}
    if not isinstance(packet, DiffPacket) or packet.request != request:
        raise ContextError("obsolete")
    if len(packet.files) > limits.files:
        raise ContextError("limit")
    reasons, files, old_paths, new_paths = [], [], set(), set()
    if not packet.complete or packet.state != "collected":
        reasons.append("source_incomplete:" + packet.state)
    if len(packet.files) != packet.total_files:
        reasons.append("file_count_mismatch")
    if packet.total_files == 0:
        reasons.append("empty_diff")
    for file in packet.files:
        check()
        for path, seen in ((file.old_path, old_paths), (file.new_path, new_paths)):
            if path is not None:
                if path in seen:
                    raise ContextError("duplicate_file")
                seen.add(path)
        reason = file.omitted
        if reason is None and (file.old_mode in ("120000", "160000")
                               or file.new_mode in ("120000", "160000")):
            reason = "non_regular_file"
        if reason is None and ((file.old_path is not None) != (file.before is not None)
                               or (file.new_path is not None) != (file.after is not None)):
            reason = "missing_blob"
        if reason is None and any(
                len(text.encode()) > limits.file_bytes or len(text.splitlines()) > limits.file_lines
                for text in (file.before, file.after) if text is not None):
            reason = "file_limit"
        item = {"old_path": file.old_path, "new_path": file.new_path,
                "old_mode": file.old_mode, "new_mode": file.new_mode, "omitted": reason}
        if reason is not None:
            reasons.append("omitted:" + (file.new_path or file.old_path) + ":" + reason)
        else:
            before, after = file.before or "", file.after or ""
            item.update(
                before=file.before, after=file.after,
                before_sha256=hashlib.sha256(before.encode()).hexdigest(),
                after_sha256=hashlib.sha256(after.encode()).hexdigest(),
                # Canonique local, pas une prétendue copie brute du patch GitLab.
                patch="\n".join(difflib.unified_diff(
                    before.splitlines(), after.splitlines(),
                    "a/" + file.old_path if file.old_path else "/dev/null",
                    "b/" + file.new_path if file.new_path else "/dev/null", lineterm="")),
                before_final_newline=before.endswith("\n"), after_final_newline=after.endswith("\n"),
            )
        files.append(item)
    return {
        "coverage": "full_text_diff" if not reasons else "partial",
        "request": asdict(request), "version": packet.version, "total_files": packet.total_files,
        "reasons": reasons, "files": files, "comparison": "base_to_head",
        "complete_context_is_not_proof_of_correctness": True,
    }


def _source(source):
    if ((getattr(source, "simulated", None) is not True
         and getattr(source, "readonly_live", None) is not True)
            or not isinstance(getattr(source, "profile", None), str)
            or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.:/-]{0,127}", source.profile)):
        raise ContextError("capability")


def _call(callback, *args, **kwargs):
    try:
        return callback(*args, **kwargs)
    except ContextError:
        raise
    except TimeoutError:
        raise ContextError("timeout") from None
    except Exception:
        raise ContextError("source_error") from None


@dataclass(frozen=True)
class PreparedContext:
    """Produit contrôleur journalisé, pas une instruction/capacité venant du modèle."""

    key: ConversationKey
    job_id: str
    input_digest: str
    body: str
    source_profile: str
    limits: ContextLimits

    @property
    def digest(self):
        return hashlib.sha256(self.body.encode()).hexdigest()

    @property
    def message(self):
        return Message(f"context:{self.job_id}:{self.digest}", "user", self.body)

    @property
    def full_review(self):
        return json.loads(self.body)["code"]["coverage"] == "full_text_diff"

    def validate(self, record, job):
        if (not isinstance(self.limits, ContextLimits)
                or self.key != record.key or self.job_id != job.id or self.input_digest != job.input_digest
                or self.message not in record.messages):
            raise ContextError("obsolete")
        data = json.loads(self.body)
        # Le profil runtime lie le digest du corps. Les métadonnées exécutables
        # de l'objet doivent donc correspondre à ce même corps, pas seulement
        # à des champs remplaçables indépendamment après préparation.
        if (data.get("source_profile") != self.source_profile
                or data.get("limits") != asdict(self.limits)
                or data.get("job_id") != self.job_id
                or data.get("input_digest") != self.input_digest):
            raise ContextError("obsolete")
        if data["history"] != _history(record, job, self.limits.history_jobs):
            raise ContextError("obsolete")

    def revalidate(self, source, *, timeout, cancelled):
        _source(source)
        if source.profile != self.source_profile:
            raise ContextError("capability")
        if cancelled():
            raise ContextError("cancelled")
        current = _call(
            source.current, self.key, timeout=min(timeout, self.limits.source_seconds),
            max_bytes=self.limits.context_bytes, cancelled=cancelled)
        if (not isinstance(current, CollectedConversation) or current.key != self.key
                or len(current.message.body.encode()) > self.limits.context_bytes):
            raise ContextError("invalid")
        if current.digest != self.input_digest:
            raise ContextError("obsolete")


def prepare_context(store, key, job_id, source, limits, *, cancelled=lambda: False,
                    monotonic=time.monotonic):
    """Source simulée :
    current(key, timeout=..., max_bytes=..., cancelled=...) -> CollectedConversation
    diff(DiffRequest, mêmes bornes) -> DiffPacket | None

    Le futur adaptateur doit borner la réception avant accumulation. Ici, seuls
    callbacks coopératifs/doubles sont autorisés, aucun client réseau n'est livré.
    """
    _source(source)
    if not isinstance(limits, ContextLimits):
        raise ContextError("invalid")
    record = store.load(key)
    job = next((j for j in record.jobs if j.id == job_id), None)
    if job is None or job.status not in (JobStatus.PENDING, JobStatus.INTERRUPTED):
        raise ContextError("invalid")
    snapshots = [m for m in record.messages if m.source.startswith("gitlab:snapshot:")]
    if (not snapshots or snapshots[-1].source != f"gitlab:snapshot:{job.input_digest}"
            or hashlib.sha256(snapshots[-1].body.encode()).hexdigest() != job.input_digest):
        raise ContextError("obsolete")
    duration = min(limits.source_seconds, (job.expires_at - store.now()).total_seconds())
    deadline = monotonic() + duration

    def remaining():
        if cancelled():
            raise ContextError("cancelled")
        value = min(deadline - monotonic(), (job.expires_at - store.now()).total_seconds())
        if value <= 0:
            raise ContextError("timeout")
        return value

    current = _call(source.current, key, timeout=remaining(), max_bytes=limits.context_bytes,
                    cancelled=cancelled)
    remaining()
    if (not isinstance(current, CollectedConversation) or current.key != key
            or current.digest != job.input_digest):
        raise ContextError("obsolete")
    if current.status.value != "opened":
        raise ContextError("obsolete")
    if key.kind is Kind.MR_MAIN:
        request = DiffRequest(key, current.refs)
        if job.revision != request.refs[2]:
            raise ContextError("obsolete")
        packet = _call(source.diff, request, timeout=remaining(), max_bytes=limits.context_bytes,
                       cancelled=cancelled)
        code = _code(packet, request, limits, remaining)
    else:
        code = {"coverage": "not_applicable", "files": [], "reasons": []}
    payload = {
        "schema": 1, "job_id": job.id, "action": job.action.value,
        "input_digest": job.input_digest, "source_profile": source.profile,
        "limits": asdict(limits), "snapshot": current.payload,
        "trigger_keys": list(job.keys), "active_target": key.kind.value,
        "main_note_ids_in_order": [n.comment.id for n in current.main_notes],
        "history": _history(record, job, limits.history_jobs),
        "code": code, "commands": "Only supplied current-job tool receipts prove checks.",
        "linked_issues": [],  # Aucun lien implicite entre IID de MR et d'issue.
    }
    body = _json(payload)
    if len(body.encode()) > limits.context_bytes:
        raise ContextError("limit")  # Pas de troncature silencieuse du contexte utile.
    remaining()
    result = PreparedContext(key, job.id, job.input_digest, body, source.profile, limits)
    # Source immutable et identique au profil utilisé lors d'une éventuelle reprise.
    store.record_input(key, result.message)
    return result
