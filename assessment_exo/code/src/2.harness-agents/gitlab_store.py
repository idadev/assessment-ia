"""Magasin TOML POSIX, un écrivain, aucune inférence ou action distante.

Un agrégat par conversation : messages, jobs, budgets, intentions et historique
sont remplacés ensemble. Un échec d'écriture empoisonne l'instance jusqu'à
réouverture : après replace/fsync, l'effet local peut être incertain.
"""

from contextlib import contextmanager
from dataclasses import asdict, dataclass, fields, replace
from datetime import datetime, timezone
from enum import Enum
import fcntl
import errno
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import stat
import tomllib

from gitlab_config import AgentIdentity
from gitlab_policy import Action, Decision, History, Kind, render_comment


SCHEMA = 1
MAX_BYTES = 1_048_576
_DIR_FLAGS = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC


class StoreError(RuntimeError):
    """Erreur fermée, jamais le contenu d'une conversation ou d'un secret."""


class StoreBusy(StoreError):
    pass


def _integer(value, minimum=0):
    if type(value) is not int or not minimum <= value <= 2**63 - 1:
        raise StoreError("Entier de stockage invalide.")


def _text(value, empty=False):
    if not isinstance(value, str) or (not empty and not value) or "\x00" in value:
        raise StoreError("Texte de stockage invalide.")
    try:
        value.encode("utf-8")
    except UnicodeError:
        raise StoreError("Texte de stockage non UTF-8.") from None


def _digest(value):
    if not isinstance(value, str) or not re.fullmatch(r"[0-9a-f]{64}", value):
        raise StoreError("Empreinte de stockage invalide.")


def _date(value):
    if not isinstance(value, datetime) or value.tzinfo is None or value.utcoffset() is None:
        raise StoreError("Date de stockage sans fuseau.")


def _signature(value):
    _text(value)
    match = re.fullmatch(r"// Signed-by: @([A-Za-z0-9_.-]+) \(agent-([A-Za-z0-9_-]+)\)", value)
    if match is None:
        raise StoreError("Signature de stockage invalide.")
    try:
        return AgentIdentity(*match.groups())
    except ValueError:
        raise StoreError("Identité de stockage invalide.") from None


@dataclass(frozen=True)
class ConversationKey:
    instance: str                 # SHA-256 de l'URL de l'instance validée
    project: int
    kind: Kind
    iid: int

    def __post_init__(self):
        _digest(self.instance)
        _integer(self.project, 1)
        _integer(self.iid, 1)
        if self.kind not in (Kind.ISSUE, Kind.MR_MAIN, Kind.REPOSITORY) or not isinstance(self.kind, Kind):
            raise StoreError("Conversation active invalide.")

    @property
    def parts(self):
        folder = {Kind.ISSUE: "issues", Kind.MR_MAIN: "merge-requests",
                  Kind.REPOSITORY: "repository-reviews"}[self.kind]
        return self.instance, str(self.project), folder, str(self.iid)


class JobStatus(str, Enum):
    PENDING = "pending"
    RUNNING = "running"
    READY = "result_ready"
    PREPARED = "prepared"
    PUBLISHING = "publishing"
    PUBLISHED = "published"
    INTERRUPTED = "interrupted"
    UNCERTAIN = "publication_uncertain"
    FAILED = "failed"
    OBSOLETE = "obsolete"


@dataclass(frozen=True)
class Message:
    source: str
    role: str
    body: str

    def __post_init__(self):
        _text(self.source)
        _text(self.body, empty=True)
        if self.role not in ("user", "assistant", "tool"):
            raise StoreError("Rôle de message invalide.")


@dataclass(frozen=True)
class Intent:
    body: str
    digest: str
    correlation: str
    signature: str
    author_id: int | None = None

    def __post_init__(self):
        if self.author_id is not None:
            _integer(self.author_id, 1)
        _text(self.body)
        identity = _signature(self.signature)
        _digest(self.digest)
        _digest(self.correlation)
        if self.digest != hashlib.sha256(self.body.encode()).hexdigest():
            raise StoreError("Intention incohérente.")
        if not self.body.endswith("\n" + self.signature):
            raise StoreError("Signature finale d'intention incohérente.")
        try:
            if render_comment(self.body, identity) != self.body:
                raise StoreError("Corps final non canonique.")
        except ValueError:
            raise StoreError("Corps de publication interdit.") from None


@dataclass(frozen=True)
class RuntimeBudget:
    profile_digest: str
    output_limit: int
    output_reserved: int = 0

    def __post_init__(self):
        _digest(self.profile_digest)
        _integer(self.output_limit, 1)
        _integer(self.output_reserved)
        if self.output_reserved > self.output_limit:
            raise StoreError("Réservations de sortie incohérentes.")


@dataclass(frozen=True)
class Job:
    id: str
    action: Action
    revision: str
    prompt_version: str           # le profil runtime lie séparément modèle/langue/bornes
    signature: str
    keys: tuple[str, ...]
    expires_at: datetime
    turn_limit: int
    command_limit: int
    status: JobStatus = JobStatus.PENDING
    turns: int = 0
    commands: int = 0
    attempts: int = 0
    result: str | None = None
    intent: Intent | None = None
    receipt: int | None = None
    input_digest: str | None = None
    runtime: RuntimeBudget | None = None

    def __post_init__(self):
        _digest(self.id)
        if not isinstance(self.status, JobStatus) or self.action not in (
                Action.ANALYZE, Action.AUDIT, Action.REPLY) or not isinstance(self.action, Action):
            raise StoreError("État ou action de job invalide.")
        for value in (self.revision, self.prompt_version, self.signature):
            _text(value)
        _signature(self.signature)
        if self.action is Action.AUDIT and not re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}", self.revision):
            raise StoreError("Révision d'audit invalide.")
        if not isinstance(self.keys, tuple) or not self.keys or len(set(self.keys)) != len(self.keys):
            raise StoreError("Clés de traitement invalides.")
        for value in self.keys:
            _text(value)
        _date(self.expires_at)
        for value in (self.turn_limit, self.command_limit, self.turns, self.commands, self.attempts):
            _integer(value)
        if self.turns > self.turn_limit or self.commands > self.command_limit:
            raise StoreError("Budget incohérent.")
        if self.result is not None:
            _text(self.result)
        result_states = (JobStatus.READY, JobStatus.PREPARED, JobStatus.PUBLISHING,
                         JobStatus.UNCERTAIN, JobStatus.PUBLISHED)
        if self.status in result_states and self.result is None:
            raise StoreError("Résultat requis.")
        intent_states = (JobStatus.PUBLISHING, JobStatus.UNCERTAIN, JobStatus.PUBLISHED)
        if (self.status in intent_states) != (self.intent is not None):
            raise StoreError("État et intention incompatibles.")
        if self.intent is not None and (
                not isinstance(self.intent, Intent) or self.intent.body != self.result
                or self.intent.signature != self.signature):
            raise StoreError("Intention et résultat incompatibles.")
        if (self.status is JobStatus.PUBLISHED) != (self.receipt is not None):
            raise StoreError("État et reçu incompatibles.")
        if self.receipt is not None:
            _integer(self.receipt, 1)
        if self.input_digest is not None:
            _digest(self.input_digest)
        if self.runtime is not None and not isinstance(self.runtime, RuntimeBudget):
            raise StoreError("Budget runtime invalide.")


@dataclass(frozen=True)
class Record:
    key: ConversationKey
    version: int = 0
    history: History = History()
    messages: tuple[Message, ...] = ()
    jobs: tuple[Job, ...] = ()

    def __post_init__(self):
        if not isinstance(self.key, ConversationKey) or not isinstance(self.history, History):
            raise StoreError("Agrégat invalide.")
        _integer(self.version)
        if (not isinstance(self.messages, tuple) or len(self.messages) > 512
                or any(not isinstance(m, Message) for m in self.messages)):
            raise StoreError("Mémoire invalide ou pleine.")
        if (not isinstance(self.jobs, tuple) or len(self.jobs) > 128
                or any(not isinstance(j, Job) for j in self.jobs)
                or len({j.id for j in self.jobs}) != len(self.jobs)):
            raise StoreError("Jobs invalides ou capacité atteinte.")
        terminal = (JobStatus.PUBLISHED, JobStatus.PREPARED, JobStatus.FAILED, JobStatus.OBSOLETE)
        if sum(j.status not in terminal for j in self.jobs) > 1:
            raise StoreError("Plusieurs traitements non terminés.")


def _toml(value):
    """Sous-ensemble fermé : pas de float, objet arbitraire, clé dynamique brute."""
    if isinstance(value, Enum):
        return _toml(value.value)
    if isinstance(value, datetime):
        return _toml(value.isoformat())
    if isinstance(value, str):
        # JSON et TOML partagent ces échappements, sauf DEL interdit brut en TOML.
        return json.dumps(value, ensure_ascii=False).replace("\x7f", r"\u007f")
    if type(value) is int:
        _integer(value)
        return str(value)
    if isinstance(value, (tuple, list, frozenset)):
        items = sorted(value) if isinstance(value, frozenset) else value
        return "[" + ", ".join(_toml(item) for item in items) + "]"
    if isinstance(value, dict):
        return "{ " + ", ".join(
            f"{_toml(k)} = {_toml(v)}" for k, v in value.items() if v is not None
        ) + " }"
    raise StoreError("Valeur non sérialisable.")


def _encode(record):
    data = asdict(record)
    data = {"schema": SCHEMA, **data}
    return ("\n".join(f"{key} = {_toml(value)}" for key, value in data.items()) + "\n").encode()


def _table(value, model):
    """Sur disque, seuls les champs omis parce que None restent facultatifs."""
    columns = fields(model)
    required = {column.name for column in columns if column.default is not None}
    allowed = {column.name for column in columns}
    if not isinstance(value, dict) or not required <= value.keys() <= allowed:
        raise StoreError("Champs persistés absents ou inconnus.")
    return value


def _array(value):
    if not isinstance(value, list):
        raise StoreError("Collection persistée invalide.")
    return value


def _decode(raw):
    try:
        data = tomllib.loads(raw.decode("utf-8"))
        schema = data.pop("schema")
        if type(schema) is not int or schema != SCHEMA:
            raise StoreError("Version de stockage non prise en charge.")
        _table(data, Record)
        key = _table(data.pop("key"), ConversationKey)
        key = ConversationKey(**{**key, "kind": Kind(key["kind"])})
        hist = _table(data.pop("history"), History)
        history = History(**{**hist, "handled": frozenset(_array(hist["handled"]))})
        messages = tuple(Message(**_table(m, Message)) for m in _array(data.pop("messages")))
        jobs = []
        for values in _array(data.pop("jobs")):
            values = dict(_table(values, Job))
            values["action"] = Action(values["action"])
            values["status"] = JobStatus(values["status"])
            values["expires_at"] = datetime.fromisoformat(values["expires_at"])
            values["keys"] = tuple(_array(values["keys"]))
            if "intent" in values:
                values["intent"] = Intent(**_table(values["intent"], Intent))
            if "runtime" in values:
                values["runtime"] = RuntimeBudget(**_table(values["runtime"], RuntimeBudget))
            jobs.append(Job(**values))
        return Record(key=key, history=history, messages=messages, jobs=tuple(jobs), **data)
    except (ValueError, TypeError, KeyError, AttributeError, UnicodeError, RecursionError):
        raise StoreError("État TOML corrompu ou schéma invalide.") from None


class Store:
    def __init__(self, root: Path, *, max_bytes=MAX_BYTES, max_conversations=1024, now=None):
        _integer(max_bytes, 1)
        _integer(max_conversations, 1)
        self.root = Path(root).absolute()
        if self.root == Path("/"):
            raise StoreError("La racine système n'est pas un magasin.")
        self.max_bytes = max_bytes
        self.max_conversations = max_conversations
        self.now = now or (lambda: datetime.now(timezone.utc))
        self._fd = None
        self._lock = None
        self._failed = False
        self._active = None
        self._pid = None

    def _check(self):
        if self._fd is None or self._failed or self._pid != os.getpid():
            raise StoreError("Magasin fermé ou écriture incertaine ; réouverture requise.")

    def __enter__(self):
        if self._fd is not None:
            raise StoreError("Magasin déjà ouvert.")
        parent = os.open("/", _DIR_FLAGS)
        try:
            for part in self.root.parts[1:-1]:
                child = os.open(part, _DIR_FLAGS, dir_fd=parent)
                os.close(parent)
                parent = child
            leaf = self.root.name
            try:
                os.mkdir(leaf, 0o700, dir_fd=parent)
                os.fsync(parent)
            except FileExistsError:
                pass
            self._fd = os.open(leaf, _DIR_FLAGS, dir_fd=parent)
            self._private(self._fd, directory=True)
            self._lock = os.open(".lock", os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW |
                                 os.O_NONBLOCK | os.O_CLOEXEC, 0o600, dir_fd=self._fd)
            self._private(self._lock)
            try:
                fcntl.flock(self._lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                raise StoreBusy("Un autre écrivain détient le magasin.") from None
            self._failed = False
            self._pid = os.getpid()
            return self
        except OSError:
            self.close()
            raise StoreError("Ouverture du magasin refusée.") from None
        except BaseException:
            self.close()
            raise
        finally:
            os.close(parent)

    @staticmethod
    def _private(fd, directory=False):
        info = os.fstat(fd)
        correct_type = stat.S_ISDIR(info.st_mode) if directory else stat.S_ISREG(info.st_mode)
        if (not correct_type or info.st_uid != os.geteuid()
                or stat.S_IMODE(info.st_mode) not in ((0o700,) if directory else (0o600, 0o400))
                or (not directory and info.st_nlink != 1)):
            raise StoreError("Type, propriétaire, liens ou permissions de stockage invalides.")

    def close(self):
        # Ne jamais supprimer .lock : le verrou appartient à son inode.
        for attr in ("_lock", "_fd"):
            fd = getattr(self, attr)
            if fd is not None:
                os.close(fd)
                setattr(self, attr, None)
        self._active = None
        self._pid = None

    def __exit__(self, *_):
        self.close()

    @contextmanager
    def _directory(self, key, create=False):
        self._check()
        if not isinstance(key, ConversationKey):
            raise StoreError("Clé de conversation invalide.")
        fd = os.dup(self._fd)
        created_leaf = False
        try:
            for index, part in enumerate(key.parts):
                if create:
                    try:
                        os.mkdir(part, 0o700, dir_fd=fd)
                        os.fsync(fd)
                        created_leaf = index == len(key.parts) - 1
                    except FileExistsError:
                        pass
                child = os.open(part, _DIR_FLAGS, dir_fd=fd)
                try:
                    self._private(child, directory=True)
                except BaseException:
                    os.close(child)
                    raise
                os.close(fd)
                fd = child
            yield fd, created_leaf
        finally:
            os.close(fd)

    def _read(self, directory, name):
        try:
            fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC,
                         dir_fd=directory)
        except FileNotFoundError:
            return None
        with os.fdopen(fd, "rb") as source:
            self._private(source.fileno())
            raw = source.read(self.max_bytes + 1)
        if len(raw) > self.max_bytes:
            raise StoreError("Document de stockage trop volumineux.")
        return raw

    def _write(self, directory, name, raw):
        self._check()
        if len(raw) > self.max_bytes:
            raise StoreError("Capacité de stockage atteinte ; aucun effacement automatique.")
        temporary = ".pending-" + secrets.token_hex(16)
        created = False
        try:
            fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW |
                         os.O_CLOEXEC, 0o600, dir_fd=directory)
            created = True
            with os.fdopen(fd, "wb") as output:
                output.write(raw)
                output.flush()
                os.fsync(output.fileno())
            os.replace(temporary, name, src_dir_fd=directory, dst_dir_fd=directory)
            os.fsync(directory)
        except BaseException:
            self._failed = True
            raise
        finally:
            try:
                if created:
                    os.unlink(temporary, dir_fd=directory)
            except FileNotFoundError:
                pass
            except OSError:
                self._failed = True
                raise StoreError("Nettoyage temporaire échoué ; réouverture requise.") from None

    def load(self, key):
        try:
            with self._directory(key) as (fd, _):
                raw = self._read(fd, "state.toml")
                if raw is None:
                    raise StoreError("Conversation incomplète, état absent.")
                record = _decode(raw)
                if record.key != key:
                    raise StoreError("Identité de conversation incohérente.")
                return record
        except OSError:
            raise StoreError("Lecture de conversation impossible.") from None

    def keys(self):
        """Inventaire borné des identités durables, sans liens ni inférence."""
        self._check()
        found, nodes = [], 0
        folders = {"issues": Kind.ISSUE, "merge-requests": Kind.MR_MAIN,
                   "repository-reviews": Kind.REPOSITORY}

        def visit(directory, parts):
            nonlocal nodes
            if len(parts) == 4:
                try:
                    key = ConversationKey(parts[0], int(parts[1]), folders[parts[2]], int(parts[3]))
                    if key.parts != parts:
                        raise StoreError("Identité de stockage non canonique.")
                    self.load(key)
                except (ValueError, KeyError):
                    raise StoreError("Identité de stockage invalide.") from None
                found.append(key)
                if len(found) > self.max_conversations:
                    raise StoreError("Capacité de conversations dépassée.")
                return
            with os.scandir(directory) as entries:
                for entry in entries:
                    if entry.is_file(follow_symlinks=False):
                        continue
                    child = os.open(entry.name, _DIR_FLAGS, dir_fd=directory)
                    try:
                        self._private(child, directory=True)
                        nodes += 1
                        if nodes > 4 * self.max_conversations + 4:
                            raise StoreError("Trop de répertoires de stockage.")
                        visit(child, (*parts, entry.name))
                    finally:
                        os.close(child)
        try:
            visit(self._fd, ())
        except OSError:
            raise StoreError("Inventaire de stockage refusé.") from None
        return tuple(sorted(found, key=lambda key: key.parts))

    def create(self, key):
        try:
            # L'idempotence d'une conversation existante ne dépend pas du quota.
            try:
                with self._directory(key) as (fd, _):
                    raw = self._read(fd, "state.toml")
                    if raw is None:
                        raise StoreError("Conversation existante sans état ; aucun reset automatique.")
                return self.load(key)
            except FileNotFoundError:
                pass
            self._capacity()
            with self._directory(key, create=True) as (fd, created):
                raw = self._read(fd, "state.toml")
                if raw is None:
                    if not created:
                        raise StoreError("Conversation existante sans état ; aucun reset automatique.")
                    self._write(fd, "state.toml", _encode(Record(key)))
            return self.load(key)
        except OSError:
            raise StoreError("Création de conversation impossible.") from None

    def _capacity(self):
        """Compter les feuilles, sans suivre de lien ni parcourir un arbre infini."""
        self._check()
        leaves = 0
        nodes = 0

        def visit(directory, depth):
            nonlocal leaves, nodes
            if depth == 4:
                leaves += 1
                return
            with os.scandir(directory) as entries:
                for entry in entries:
                    try:
                        child = os.open(entry.name, _DIR_FLAGS, dir_fd=directory)
                    except OSError as exc:
                        if exc.errno == errno.ENOTDIR and not entry.is_symlink():
                            continue
                        raise StoreError("Arborescence du magasin invalide.") from None
                    try:
                        self._private(child, directory=True)
                        nodes += 1
                        if nodes > 4 * self.max_conversations + 4:
                            raise StoreError("Trop de répertoires de stockage.")
                        visit(child, depth + 1)
                    finally:
                        os.close(child)
        visit(self._fd, 0)
        if leaves >= self.max_conversations:
            raise StoreError("Capacité de conversations atteinte ; aucun effacement automatique.")

    def _save(self, record):
        try:
            with self._directory(record.key) as (fd, _):
                raw = self._read(fd, "state.toml")
                current = _decode(raw) if raw is not None else None
                if current is None or current.key != record.key or current.version != record.version:
                    raise StoreError("Version locale périmée ou état absent.")
                updated = replace(record, version=record.version + 1)
                self._write(fd, "state.toml", _encode(updated))
                return updated
        except OSError:
            raise StoreError("Écriture locale échouée ; état potentiellement incertain.") from None

    def append_message(self, key, message):
        if not isinstance(message, Message):
            raise StoreError("Message invalide.")
        record = self.load(key)
        return self._save(replace(record, messages=record.messages + (message,)))

    def record_input(self, key, message):
        """Journaliser un snapshot avant son job ; répétition exacte sans écriture."""
        if not isinstance(message, Message):
            raise StoreError("Entrée collectée invalide.")
        record = self.load(key)
        existing = next((m for m in record.messages if m.source == message.source), None)
        if existing is not None:
            if existing != message:
                raise StoreError("Référence d'entrée réutilisée avec un contenu différent.")
            return record
        return self._save(replace(record, messages=record.messages + (message,)))

    def schedule(self, key, decision, *, revision, prompt_version, identity,
                 expires_at, turn_limit, command_limit, input_digest=None):
        if not isinstance(decision, Decision) or not decision.trigger:
            raise StoreError("Décision non exécutable.")
        if not isinstance(identity, AgentIdentity):
            raise StoreError("Identité invalide.")
        record = self.load(key)
        identity_parts = [
            *key.parts, decision.trigger, revision, prompt_version, identity.signature
        ]
        if input_digest is not None:
            _digest(input_digest)
            if not any(m.source == f"gitlab:snapshot:{input_digest}"
                       and hashlib.sha256(m.body.encode()).hexdigest() == input_digest
                       for m in record.messages):
                raise StoreError("Snapshot du job absent ou incohérent.")
            identity_parts.append(input_digest)
        job_id = hashlib.sha256(_toml(identity_parts).encode()).hexdigest()
        for job in record.jobs:
            if job.id == job_id:
                return job
        if decision.trigger in record.history.handled:
            raise StoreError("Événement déjà acquitté.")
        job = Job(job_id, decision.action, revision, prompt_version, identity.signature,
                  tuple(sorted(decision.completed_keys)), expires_at, turn_limit, command_limit,
                  input_digest=input_digest)
        self._save(replace(record, jobs=record.jobs + (job,)))
        return job

    def _change(self, key, job_id, allowed, transform, *, acknowledge=False, message=None):
        if message is not None and not isinstance(message, Message):
            raise StoreError("Message de transition invalide.")
        record = self.load(key)
        found = next((j for j in record.jobs if j.id == job_id), None)
        if found is None or found.status not in allowed:
            raise StoreError("Transition de traitement interdite.")
        changed = transform(found)
        updated = replace(record, jobs=tuple(
            changed if j.id == job_id else j for j in record.jobs))
        if message is not None:
            updated = replace(updated, messages=updated.messages + (message,))
        if acknowledge:
            updated = self._ack(updated, changed, changed.receipt)
        updated = self._save(updated)
        return updated, changed

    def start(self, key, job_id):
        if self._active is not None:
            raise StoreBusy("Un traitement est déjà actif.")

        def running(job):
            if self.now() >= job.expires_at:
                raise StoreError("Échéance du job dépassée.")
            return replace(job, status=JobStatus.RUNNING, attempts=job.attempts + 1)
        _, job = self._change(key, job_id, (JobStatus.PENDING, JobStatus.INTERRUPTED), running)
        self._active = (key, job_id)
        return job

    def reserve(self, key, job_id, resource):
        if self._active != (key, job_id) or resource not in ("turns", "commands"):
            raise StoreError("Réservation hors du traitement actif.")

        def reserved(job):
            if job.runtime is not None:
                raise StoreError("Réservation runtime avec plafond de sortie requise.")
            if self.now() >= job.expires_at:
                raise StoreError("Échéance du job dépassée.")
            limit = job.turn_limit if resource == "turns" else job.command_limit
            value = getattr(job, resource) + 1
            if value > limit:
                raise StoreError("Budget du job épuisé.")
            return replace(job, **{resource: value})
        return self._change(key, job_id, (JobStatus.RUNNING,), reserved)[1]

    def record_result(self, key, job_id, body):
        return self.finish_run(key, job_id, status=JobStatus.READY, body=body)

    def finish_run(self, key, job_id, *, status, body=None, message=None):
        """Statut/résultat/diagnostic ensemble ; aucun acquittement métier implicite."""
        if not isinstance(status, JobStatus) or status not in (
                JobStatus.READY, JobStatus.FAILED, JobStatus.INTERRUPTED, JobStatus.OBSOLETE):
            raise StoreError("Fin de calcul invalide.")
        if self._active != (key, job_id):
            raise StoreError("Résultat hors du traitement actif.")
        job = self._change(key, job_id, (JobStatus.RUNNING,),
                           lambda j: replace(j, status=status, result=body), message=message)[1]
        self._active = None
        return job

    def bind_runtime(self, key, job_id, *, profile, output_limit):
        if not isinstance(profile, Message) or profile.source != f"runtime:{job_id}:profile":
            raise StoreError("Profil runtime invalide.")
        digest = hashlib.sha256(profile.body.encode()).hexdigest()
        budget = RuntimeBudget(digest, output_limit)
        record = self.load(key)
        job = next((j for j in record.jobs if j.id == job_id), None)
        if job is None or job.status not in (JobStatus.PENDING, JobStatus.INTERRUPTED):
            raise StoreError("Liaison runtime interdite.")
        existing = next((m for m in record.messages if m.source == profile.source), None)
        if job.runtime is not None:
            if (job.runtime.profile_digest != digest or job.runtime.output_limit != output_limit
                    or existing != profile):
                raise StoreError("Profil runtime changé ; revue explicite requise.")
            return job
        if existing is not None or job.turns or job.commands:
            raise StoreError("Calcul antérieur non lié ; aucun reset runtime.")
        _, bound = self._change(
            key, job_id, (JobStatus.PENDING, JobStatus.INTERRUPTED),
            lambda j: replace(j, runtime=budget), message=profile,
        )
        return bound

    def reserve_call(self, key, job_id, resource, *, max_bytes):
        """Réserver compteur ET pire cas de sortie avant l'appel, sans remboursement."""
        _integer(max_bytes, 1)
        if self._active != (key, job_id) or resource not in ("turns", "commands"):
            raise StoreError("Appel hors du traitement actif.")

        def reserved(job):
            if job.runtime is None or self.now() >= job.expires_at:
                raise StoreError("Profil absent ou échéance dépassée.")
            limit = job.turn_limit if resource == "turns" else job.command_limit
            value = getattr(job, resource) + 1
            budget = replace(job.runtime, output_reserved=job.runtime.output_reserved + max_bytes)
            if value > limit:
                raise StoreError("Budget du job épuisé.")
            return replace(job, runtime=budget, **{resource: value})
        return self._change(key, job_id, (JobStatus.RUNNING,), reserved)[1]

    def recover(self, key):
        """Arrêt explicite des calculs abandonnés ; aucun appel ou rejeu d'effet."""
        if self._active is not None:
            raise StoreError("Récupération interdite pendant un traitement.")
        record = self.load(key)
        jobs = tuple(replace(j, status=JobStatus.INTERRUPTED) if j.status is JobStatus.RUNNING
                     else replace(j, status=JobStatus.UNCERTAIN) if j.status is JobStatus.PUBLISHING
                     else j for j in record.jobs)
        return self._save(replace(record, jobs=jobs)) if jobs != record.jobs else record

    def _ack(self, record, job, receipt=None):
        history = replace(record.history,
                          handled=record.history.handled | frozenset(job.keys),
                          last_audit_revision=(job.revision if job.action is Action.AUDIT
                                               else record.history.last_audit_revision),
                          last_response_id=(receipt if receipt is not None
                                            else record.history.last_response_id),
                          previous_last_id=(receipt if receipt is not None
                                            else record.history.previous_last_id))
        return replace(record, history=history)

    def complete_prepared(self, key, job_id):
        return self._change(key, job_id, (JobStatus.READY,),
                            lambda j: replace(j, status=JobStatus.PREPARED), acknowledge=True)[0]

    def begin_publication(self, key, job_id, *, identity, revision, author_id=None):
        if not isinstance(identity, AgentIdentity):
            raise StoreError("Identité de publication invalide.")

        def prepared(job):
            if job.signature != identity.signature or job.revision != revision:
                raise StoreError("Identité ou révision de publication périmée.")
            digest = hashlib.sha256(job.result.encode()).hexdigest()
            correlation = hashlib.sha256((job.id + digest).encode()).hexdigest()
            body = job.result
            if author_id is not None:
                _integer(author_id, 1)
                unsigned = body.rsplit("\n" + job.signature, 1)[0]
                body = render_comment(unsigned + f"\n\n<!-- icdc:{correlation} -->", identity)
                digest = hashlib.sha256(body.encode()).hexdigest()
            intent = Intent(body, digest, correlation, job.signature, author_id)
            return replace(job, status=JobStatus.PUBLISHING, intent=intent, result=body)
        return self._change(key, job_id, (JobStatus.READY, JobStatus.PREPARED), prepared)[1]

    def confirm_publication(self, key, job_id, *, receipt, digest, correlation):
        _integer(receipt, 1)

        def confirmed(job):
            if digest != job.intent.digest or correlation != job.intent.correlation:
                raise StoreError("Preuve de publication incohérente.")
            return replace(job, status=JobStatus.PUBLISHED, receipt=receipt)
        return self._change(key, job_id, (JobStatus.PUBLISHING, JobStatus.UNCERTAIN),
                            confirmed, acknowledge=True)[0]

    def interrupt(self, key, job_id):
        def stopped(job):
            status = (JobStatus.UNCERTAIN if job.status is JobStatus.PUBLISHING
                      else JobStatus.INTERRUPTED)
            return replace(job, status=status)
        result = self._change(key, job_id, (JobStatus.RUNNING, JobStatus.PUBLISHING), stopped)[1]
        if self._active == (key, job_id):
            self._active = None
        return result

    def abandon(self, key, job_id, *, obsolete=False):
        if type(obsolete) is not bool:
            raise StoreError("Motif de clôture invalide.")
        result = self._change(
            key, job_id, (JobStatus.PENDING, JobStatus.RUNNING, JobStatus.READY, JobStatus.INTERRUPTED),
            lambda j: replace(j, status=JobStatus.OBSOLETE if obsolete else JobStatus.FAILED))[1]
        if self._active == (key, job_id):
            self._active = None
        return result

    def observe_last(self, key, note_id):
        """Après admission/réconciliation, mémoriser le dernier ID du snapshot complet."""
        if note_id is not None:
            _integer(note_id, 1)
        record = self.load(key)
        return self._save(replace(record, history=replace(record.history, previous_last_id=note_id)))

    def _cursors(self):
        self._check()
        raw = self._read(self._fd, "cursor.toml")
        if raw is None:
            return {}
        try:
            data = tomllib.loads(raw.decode("utf-8"))
            if set(data) != {"schema", "cursors"} or type(data["schema"]) is not int or data["schema"] != SCHEMA:
                raise StoreError("Schéma de curseur inconnu.")
            entries = {}
            for entry in _array(data["cursors"]):
                if set(entry) != {"instance", "project", "position"}:
                    raise StoreError("Curseur invalide.")
                _digest(entry["instance"])
                _integer(entry["project"], 1)
                position = datetime.fromisoformat(entry["position"])
                _date(position)
                identity = entry["instance"], entry["project"]
                if identity in entries:
                    raise StoreError("Curseur dupliqué.")
                entries[identity] = position
            return entries
        except (ValueError, TypeError, KeyError, AttributeError, UnicodeError, RecursionError):
            raise StoreError("Curseurs corrompus ; aucun reset.") from None

    def cursor(self, instance, project):
        _digest(instance)
        _integer(project, 1)
        try:
            return self._cursors().get((instance, project))
        except OSError:
            raise StoreError("Lecture de curseur impossible.") from None

    def advance_cursor(self, instance, project, position, durable_jobs):
        """Le collecteur fournit tous les jobs de son lot, déjà enregistrés."""
        _digest(instance)
        _integer(project, 1)
        _date(position)
        if not isinstance(durable_jobs, tuple):
            raise StoreError("Preuves de collecte invalides.")
        for reference in durable_jobs:
            if not isinstance(reference, tuple) or len(reference) != 2:
                raise StoreError("Référence de collecte invalide.")
            key, job_id = reference
            if not isinstance(key, ConversationKey):
                raise StoreError("Clé de collecte invalide.")
            if key.instance != instance or key.project != project:
                raise StoreError("Job hors du périmètre du curseur.")
            if not any(j.id == job_id for j in self.load(key).jobs):
                raise StoreError("Événement non enregistré ; curseur conservé.")
        try:
            cursors = self._cursors()
            previous = cursors.get((instance, project))
            if previous is not None and position < previous:
                raise StoreError("Recul du curseur interdit.")
            cursors[instance, project] = position
            entries = [{"instance": i, "project": p, "position": v.isoformat()}
                       for (i, p), v in sorted(cursors.items())]
            raw = f"schema = {SCHEMA}\ncursors = {_toml(entries)}\n".encode()
            self._write(self._fd, "cursor.toml", raw)
        except OSError:
            raise StoreError("Écriture du curseur échouée ; réouverture requise.") from None
