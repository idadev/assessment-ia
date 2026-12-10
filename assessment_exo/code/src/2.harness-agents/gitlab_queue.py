"""Magasin SQLite du daemon : transactions courtes, aucun effet distant."""
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager, nullcontext
from dataclasses import asdict, dataclass, replace
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation, localcontext
from enum import StrEnum
import fcntl
import hashlib
import json
import os
from pathlib import Path
import pwd
from secrets import token_hex
import sqlite3
import stat
from threading import Lock
from typing import Self, assert_never
from urllib.parse import urlsplit

from gitlab_checkout import CheckoutError, private_directory
from gitlab_collect import CollectedConversation
from gitlab_daemon_config import DaemonConfig
from gitlab_live import LiveError
from gitlab_output import require_export_root
from gitlab_policy import Action, History, Kind
from gitlab_queue_types import (
    DurableResult, Enqueue, Failed, Finished, Interrupted, JobId, JobState, Obsolete,
    Pending, Prepared, PromptVersion, QueueJob, QueueRecord, ResultReady,
    Running, SnapshotDigest, action_for, digest, integer, status_for, text, timestamp, work_for,
)
from gitlab_store import MAX_BYTES, ConversationKey, JobStatus, Message, RuntimeBudget, StoreBusy, StoreError


DB_NAME = "state.sqlite3"
LOCK_NAME = ".sqlite.lock"
SCHEMA = Path(__file__).with_name("gitlab_queue_schema.sql")
RECEIPT_BYTES = 160  # {"cost":…} ou signal d'incohérence borné, réservé avant POST.
FINANCIAL_STOPS = ".financial-stops"


def canonical(value: object) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def decode(value: object) -> object:
    try:
        return json.loads(text(value))
    except (ValueError, RecursionError):
        raise StoreError("JSON durable invalide.") from None


def object_data(value: object) -> dict[str, object]:
    parsed = decode(value)
    if not isinstance(parsed, dict):
        raise StoreError("Objet durable invalide.")
    return {text(key): item for key, item in parsed.items()}


def decimal_amount(value: object) -> Decimal:
    if not isinstance(value, str) or not 0 < len(value) <= 128:
        raise LiveError("Montant du journal financier invalide.")
    try:
        amount = Decimal(value)
    except InvalidOperation:
        raise LiveError("Montant du journal financier invalide.") from None
    exponent = amount.as_tuple().exponent
    if not isinstance(exponent, int) or exponent < -120 or not 0 <= amount <= 1:
        raise LiveError("Montant du journal financier hors bornes.")
    return amount


def exact_add(a: Decimal, b: Decimal) -> Decimal:
    with localcontext() as context:
        context.prec = 140
        return a + b


def fingerprint(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def _private_file(fd: int) -> None:
    info = os.fstat(fd)
    if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid()
            or stat.S_IMODE(info.st_mode) != 0o600 or info.st_nlink != 1):
        raise StoreError("Fichier SQLite non privé ou non régulier.")


def _scope_registry_root() -> Path:
    # Stable même si les chemins de configuration ou la variable HOME changent.
    return Path(pwd.getpwuid(os.geteuid()).pw_dir) / ".icdc-e3-scopes"


def _scope_instance(url: str) -> str:
    parsed = urlsplit(url)
    return fingerprint(canonical((parsed.hostname, parsed.port or 443, parsed.path.rstrip("/"))))


def novelty_id(settings: DaemonConfig) -> str:
    """Nom de l'attestation pour ce compte, indépendamment des chemins."""
    return fingerprint(canonical((
        "icdc-e3-new-scope-v1", os.geteuid(), _registry_instance(settings),
        sorted(settings.forge.projects), fingerprint(settings.api_key),
    )))


class InitAsRoot(StoreError):
    """L'initialisation doit s'effectuer sous le compte de service."""


class NoveltyProofError(StoreError):
    """Aucune attestation exacte et fiable n'a pu être lue."""


def _novelty_source() -> tuple[Path, int]:
    # L'exploitant atteste la nouveauté ; le compte de service n'écrit pas ici.
    if os.geteuid() == 0:
        raise InitAsRoot("Initialisation sous root refusée ; utiliser le compte de service.")
    return Path("/etc/icdc-e3-new-scopes"), 0


def _require_novelty(settings: DaemonConfig) -> None:
    root, owner = _novelty_source()
    refusal = "Attestation de nouveauté absente ou non fiable ; aucune initialisation."
    flags = os.O_RDONLY | os.O_CLOEXEC | os.O_NOFOLLOW
    directory_flags = flags | os.O_DIRECTORY
    expected = b"icdc-e3-new-scope-v1\n"
    try:
        parent = os.open(root.parent, directory_flags)
        try:
            info = os.fstat(parent)
            if info.st_uid != owner or info.st_mode & 0o022:
                raise NoveltyProofError(refusal)
            directory = os.open(root.name, directory_flags, dir_fd=parent)
            try:
                info = os.fstat(directory)
                if info.st_uid != owner or info.st_mode & 0o022:
                    raise NoveltyProofError(refusal)
                fd = os.open(novelty_id(settings), flags | os.O_NONBLOCK, dir_fd=directory)
                try:
                    info = os.fstat(fd)
                    if (not stat.S_ISREG(info.st_mode) or info.st_uid != owner
                            or info.st_mode & 0o022 or info.st_nlink != 1
                            or os.read(fd, len(expected) + 1) != expected):
                        raise NoveltyProofError(refusal)
                finally:
                    os.close(fd)
            finally:
                os.close(directory)
        finally:
            os.close(parent)
    except OSError:
        raise NoveltyProofError(refusal) from None


class _FinancialStop(StrEnum):
    INVALID_COST = "invalid_cost"
    OVERRUN = "overrun"

    def error(self) -> LiveError:
        match self:
            case _FinancialStop.OVERRUN:
                return LiveError("Coût déclaré supérieur à la réservation ; arrêt.")
            case _FinancialStop.INVALID_COST:
                return LiveError("Coût déclaré invalide ; arrêt.")
        assert_never(self)


_INVALID_COST_RECEIPT = canonical({"anomaly": _FinancialStop.INVALID_COST.value})


@dataclass(frozen=True, slots=True)
class _PendingSettlement:
    job_id: str
    turn: int

    def wire(self) -> bytes:
        return f"pending:{digest(self.job_id)}:{integer(self.turn, 1)}".encode("ascii")

    @classmethod
    def parse(cls, raw: bytes) -> Self:
        try:
            _, job_id, turn = raw.split(b":")
            settlement = cls(digest(job_id.decode("ascii")), integer(int(turn), 1))
        except (ValueError, StoreError):
            raise StoreError("Signal de règlement financier invalide.") from None
        if settlement.wire() != raw:
            raise StoreError("Signal de règlement financier invalide.")
        return settlement


class _SettlementPending(StoreError):
    def __init__(self, settlement: _PendingSettlement) -> None:
        super().__init__("Règlement financier en attente ; aucun redémarrage automatique.")
        self.settlement = settlement


@dataclass(frozen=True, slots=True)
class _StoppedSettlement:
    settlement: _PendingSettlement
    reason: _FinancialStop

    def wire(self) -> bytes:
        target = self.settlement.wire().removeprefix(b"pending:")
        return b"stopped:" + self.reason.value.encode("ascii") + b":" + target

    @classmethod
    def parse(cls, raw: bytes) -> Self:
        try:
            _, reason, target = raw.split(b":", 2)
            stopped = cls(_PendingSettlement.parse(b"pending:" + target), _FinancialStop(reason.decode("ascii")))
        except (ValueError, StoreError):
            raise StoreError("Signal d'arrêt financier invalide.") from None
        if stopped.wire() != raw:
            raise StoreError("Signal d'arrêt financier invalide.")
        return stopped


class _SettlementStopped(LiveError):
    def __init__(self, stopped: _StoppedSettlement) -> None:
        super().__init__(str(stopped.reason.error()))
        self.settlement = stopped.settlement
        self.reason = stopped.reason


class _DocumentedFinancialStop(LiveError):
    """Anomalies attestées par des reçus sur un journal par ailleurs validé."""

    def __init__(self, stops: frozenset[_StoppedSettlement]) -> None:
        message = (str(next(iter(stops)).reason.error()) if len(stops) == 1
                   else "Anomalies financières documentées ; arrêt.")
        super().__init__(message)
        self.stops = stops


@dataclass(frozen=True, slots=True)
class _ScopeMarker:
    instance: str
    projects: tuple[int, ...]
    key_sha256: str
    data_dir: str
    initialization_id: str
    reservations: int = 0

    @property
    def name(self) -> str:
        return fingerprint(canonical((self.instance, self.projects)))


def _scope_marker(directory: int, name: str) -> _ScopeMarker:
    fd = os.open(name, os.O_RDONLY | os.O_CLOEXEC | os.O_NONBLOCK | os.O_NOFOLLOW, dir_fd=directory)
    with os.fdopen(fd, "rb") as stream:
        _private_file(stream.fileno())
        raw = stream.read(MAX_BYTES + 1)
    if len(raw) > MAX_BYTES:
        raise StoreError("Repère de périmètre hors bornes.")
    marker = object_data(raw.decode("utf-8"))
    if set(marker) != {"instance", "projects", "key_sha256", "data_dir", "initialization_id", "reservations"}:
        raise StoreError("Repère de périmètre invalide.")
    raw_projects = marker["projects"]
    if not isinstance(raw_projects, list) or not raw_projects:
        raise StoreError("Projets du repère de périmètre invalides.")
    projects = tuple(integer(project, 1) for project in raw_projects)
    if projects != tuple(sorted(set(projects))):
        raise StoreError("Projets du repère de périmètre invalides.")
    result = _ScopeMarker(digest(marker["instance"]), projects, digest(marker["key_sha256"]),
                          text(marker["data_dir"]), digest(marker["initialization_id"]),
                          integer(marker["reservations"]))
    if not Path(result.data_dir).is_absolute() or name != result.name:
        raise StoreError("Identité du repère de périmètre invalide.")
    return result


def _check_scope(settings: DaemonConfig, *, initialize: bool) -> _ScopeMarker:
    scope = _registry_instance(settings), tuple(sorted(settings.forge.projects))
    key_sha256, data_dir = fingerprint(settings.api_key), str(settings.data_dir)
    try:
        root = _scope_registry_root()
        paths = (settings.data_dir, settings.output_dir, settings.checkout_dir)
        if settings.jobs_api is not None:
            paths += (settings.jobs_api.directory,)
        if any(
            root == path or root in path.parents or path in root.parents
            for path in paths
        ):
            raise StoreError("Le registre de périmètres doit rester hors des chemins du daemon.")
        private_directory(root, create=initialize)
        flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC
        directory = os.open(root, flags)
        try:
            if not initialize:
                registered = _scope_marker(directory, fingerprint(canonical(scope)))
                if registered != _ScopeMarker(*scope, key_sha256, data_dir, registered.initialization_id,
                                               registered.reservations):
                    raise StoreError("État non rattaché au périmètre initialisé ; aucun reset.")
                return registered
            # Sérialise les initialisations, y compris deux listes de projets qui se chevauchent.
            fcntl.flock(directory, fcntl.LOCK_EX | fcntl.LOCK_NB)
            mark = _ScopeMarker(*scope, key_sha256, data_dir, token_hex(32))
            with os.scandir(directory) as markers:
                for index, entry in enumerate(markers, 1):
                    if index >= 1024:
                        raise StoreError("Capacité du registre de périmètres atteinte.")
                    if entry.name == FINANCIAL_STOPS:
                        continue
                    if entry.name.startswith(".pending-"):
                        digest(entry.name.removeprefix(".pending-"))
                        continue  # Une écriture non publiée n'est pas un repère.
                    old = _scope_marker(directory, digest(entry.name))
                    if (old.key_sha256 == mark.key_sha256
                            or (old.instance == mark.instance and not set(mark.projects).isdisjoint(old.projects))):
                        raise StoreError("Périmètre ou clé déjà initialisé ; aucun reset.")
                    if old.data_dir == mark.data_dir:
                        raise StoreError("Chemin d'état déjà enregistré ; aucun reset.")
            _check_financial_stop(mark, initialize=True)
            raw = canonical(asdict(mark)).encode("utf-8")
            if len(raw) > MAX_BYTES:
                raise StoreError("Repère de périmètre hors bornes.")
            # Le repère précède la création de la base. Une coupure à partir
            # d'ici bloque toute réinitialisation, sans effacement implicite.
            _create_private_file(directory, mark.name, raw)
            os.fsync(directory)
            parent = os.open(root.parent, flags)
            try:
                os.fsync(parent)
            finally:
                os.close(parent)
            return mark
        finally:
            os.close(directory)
    except (OSError, UnicodeError, KeyError):
        raise StoreError("Repère de périmètre absent ou illisible ; aucun reset.") from None


def _advance_scope(mark: _ScopeMarker) -> _ScopeMarker:
    """Le registre doit se souvenir du tour avant qu'il soit commité dans SQLite."""
    following = replace(mark, reservations=integer(mark.reservations + 1))
    raw = canonical(asdict(following)).encode("utf-8")
    if len(raw) > MAX_BYTES:
        raise StoreError("Repère de périmètre hors bornes.")
    try:
        root = private_directory(_scope_registry_root(), create=False)
        directory = os.open(root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC)
        try:
            # Le verrou d'instance protège ce repère. Le verrou partagé
            # stabilise l'inventaire des noms pendant les initialisations.
            try:
                fcntl.flock(directory, fcntl.LOCK_SH | fcntl.LOCK_NB)
            except BlockingIOError:
                raise StoreBusy("Initialisation d'un périmètre en cours ; aucun POST.") from None
            if _scope_marker(directory, mark.name) != mark:
                raise StoreError("Repère de périmètre modifié ; aucun POST.")
            _replace_private_file(directory, mark.name, raw)
        finally:
            os.close(directory)
    except (OSError, UnicodeError, KeyError):
        raise StoreError("Écriture du repère de réservation incertaine ; aucun POST.") from None
    return following


def _create_private_file(directory: int, name: str, raw: bytes) -> None:
    fd = os.open(name, os.O_WRONLY | os.O_CLOEXEC | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
                 0o600, dir_fd=directory)
    with os.fdopen(fd, "wb") as stream:
        stream.write(raw)
        stream.flush()
        os.fsync(stream.fileno())


def _replace_private_file(directory: int, name: str, raw: bytes) -> None:
    temporary = ".pending-" + token_hex(32)
    try:
        _create_private_file(directory, temporary, raw)
    except FileExistsError:
        raise StoreError("Fichier temporaire du registre déjà présent.") from None
    try:
        os.replace(temporary, name, src_dir_fd=directory, dst_dir_fd=directory)
        os.fsync(directory)
    finally:
        try:
            os.unlink(temporary, dir_fd=directory)
        except FileNotFoundError:
            pass


def _check_financial_stop(
    mark: _ScopeMarker, *, initialize: bool,
    transition: tuple[_PendingSettlement | None, _PendingSettlement | _StoppedSettlement | None] | None = None,
) -> None:
    """Signal par base, sans verrou de l'inventaire des périmètres."""
    try:
        root = private_directory(_scope_registry_root() / FINANCIAL_STOPS, create=initialize)
        directory = os.open(root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC)
        try:
            name = mark.initialization_id
            if initialize:
                _create_private_file(directory, name, b"ok")
                os.fsync(directory)
                return
            fd = os.open(name, os.O_RDONLY | os.O_CLOEXEC | os.O_NONBLOCK | os.O_NOFOLLOW, dir_fd=directory)
            with os.fdopen(fd, "rb") as stream:
                _private_file(stream.fileno())
                raw = stream.read(128)
            if transition is not None:
                expected, following = transition
                if raw != (b"ok" if expected is None else expected.wire()):
                    raise StoreError("Règlement financier hors du tour attendu ; arrêt.")
                value = b"ok" if following is None else following.wire()
                _replace_private_file(directory, name, value)
                return
            if raw.startswith(b"pending:"):
                raise _SettlementPending(_PendingSettlement.parse(raw))
            if raw.startswith(b"stopped:"):
                raise _SettlementStopped(_StoppedSettlement.parse(raw))
            if raw != b"ok":
                try:
                    previous = _FinancialStop(raw.decode("ascii"))
                except ValueError:
                    raise StoreError("Motif d'arrêt financier invalide.") from None
                raise previous.error()
        finally:
            os.close(directory)
    except (CheckoutError, OSError, KeyError):
        raise StoreError("Signal d'arrêt financier absent ou illisible ; arrêt.") from None


def _profile(settings: DaemonConfig) -> str:
    with localcontext() as context:
        context.prec = 140
        ceiling = str(decimal_amount(settings.ceiling).normalize())
    return canonical({
        "instance": settings.instance,
        "projects": settings.forge.projects, "identity": asdict(settings.forge.identity),
        "model": settings.model, "ceiling": ceiling,
        "key_sha256": fingerprint(settings.api_key), "language": settings.language,
        "criteria": settings.criteria, "turns": settings.turns, "tool_calls": settings.tool_calls,
        "job_seconds": settings.job_seconds, "checkout_limits": asdict(settings.checkout_limits),
        "checkout_dir": str(settings.checkout_dir), "output_dir": str(settings.output_dir),
    })


class SQLiteQueue:
    def __init__(self, settings: DaemonConfig, *, now: Callable[[], datetime] | None = None) -> None:
        self.settings = settings
        self.root = settings.data_dir
        self.instance = settings.instance
        self._now = now or (lambda: datetime.now(timezone.utc))
        self._db: sqlite3.Connection | None = None
        self._directory: int | None = None
        self._lock: int | None = None
        self._pid: int | None = None
        self._scope: _ScopeMarker | None = None
        self._poisoned = False
        self.read_gate = Lock() if settings.jobs_api is not None else None

    def now(self) -> datetime:
        value = self._now()
        if value.utcoffset() is None:
            raise StoreError("Horloge de la file sans fuseau.")
        return value

    def __enter__(self) -> Self:
        self._open(initialize=False)
        return self

    @classmethod
    def initialize_new_scope(cls, settings: DaemonConfig) -> None:
        """Prépare hors réseau un état neuf, jamais pendant le démarrage."""
        store = cls(settings)
        try:
            store._open(initialize=True)
        finally:
            store.close()

    def _open(self, *, initialize: bool) -> None:
        if self._directory is not None:
            raise StoreError("File déjà ouverte.")
        self._poisoned = False
        try:
            if initialize:
                _require_novelty(self.settings)
                require_export_root(self.settings.output_dir)
            try:
                private_directory(self.root, create=initialize)
            except FileNotFoundError:
                raise StoreError("Racine SQLite absente ; initialisation explicite requise.") from None
            self._directory = os.open(self.root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
            flags = os.O_RDWR | os.O_CLOEXEC | os.O_NONBLOCK | os.O_NOFOLLOW
            names = set(os.listdir(self._directory))
            if names - {DB_NAME, LOCK_NAME, DB_NAME + "-journal", "forge-pause"}:
                raise StoreError("Racine SQLite non dédiée ou ancien état TOML : aucune migration.")
            # La sentinelle est durable avant la base ; une base disparue n'est pas recréée.
            if initialize:
                if names:
                    raise StoreError("Initialisation refusée : racine SQLite non vide.")
                # Une racine neuve ne doit pas reprendre des rapports ou checkouts existants.
                for path in (self.settings.output_dir, self.settings.checkout_dir):
                    if any(private_directory(path, create=path != self.settings.output_dir).iterdir()):
                        raise StoreError("Résultats ou checkouts existants ; aucun reset du budget.")
                scope = _check_scope(self.settings, initialize=True)
                try:
                    self._lock = os.open(LOCK_NAME, flags | os.O_CREAT | os.O_EXCL,
                                         0o600, dir_fd=self._directory)
                except FileExistsError:
                    raise StoreBusy("Initialisation concurrente de la file.") from None
            else:
                try:
                    self._lock = os.open(LOCK_NAME, flags, dir_fd=self._directory)
                except FileNotFoundError:
                    if names:
                        raise StoreError("Sentinelle SQLite absente ; aucun reset.") from None
                    raise StoreError("File SQLite non initialisée ; initialisation explicite requise.") from None
            _private_file(self._lock)
            try:
                fcntl.flock(self._lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                raise StoreBusy("Un autre daemon détient la file.") from None
            if initialize:
                os.fsync(self._directory)
            try:
                fd = os.open(DB_NAME, flags | (os.O_CREAT | os.O_EXCL if initialize else 0),
                             0o600, dir_fd=self._directory)
            except FileNotFoundError:
                raise StoreError("Base SQLite absente ; aucun reset.") from None
            try:
                _private_file(fd)
            finally:
                os.close(fd)
            if not initialize:
                scope = _check_scope(self.settings, initialize=False)
            try:
                journal = os.open(DB_NAME + "-journal", flags, dir_fd=self._directory)
            except FileNotFoundError:
                pass
            else:
                try:
                    _private_file(journal)
                finally:
                    os.close(journal)
            self._db = sqlite3.connect(f"{(self.root / DB_NAME).as_uri()}?mode=rw",
                                       uri=True, timeout=0, isolation_level=None)
            self._pid = os.getpid()
            self._db.execute("PRAGMA foreign_keys = ON")
            if self._db.execute("PRAGMA foreign_keys").fetchone() != (1,):
                raise StoreError("Clés étrangères SQLite indisponibles.")
            # Pas de bascule de journalisation d'une base existante.
            if self._db.execute("PRAGMA journal_mode").fetchone() != ("delete",):
                raise StoreError("Mode de journal SQLite inattendu.")
            self._db.execute("PRAGMA synchronous = EXTRA")
            if self._db.execute("PRAGMA synchronous").fetchone() != (3,):
                raise StoreError("Durabilité SQLite EXTRA indisponible.")
            if initialize:
                with self.transaction():
                    # executescript ferait un commit implicite en Python 3.11.
                    for statement in SCHEMA.read_text(encoding="utf-8").split(";"):
                        if statement.strip():
                            self._db.execute(statement)
                    self._db.execute("INSERT INTO budget_profile VALUES (1, ?, ?)",
                                     (_profile(self.settings), scope.initialization_id))
                os.fsync(self._directory)
            self._validate(scope)
            try:
                _check_financial_stop(scope, initialize=False)
            except (_SettlementPending, _SettlementStopped) as exc:
                # Après validation, et sous le même verrou, enregistrer
                # l'abandon sans lever le blocage ni exposer la file.
                reason = None if isinstance(exc, _SettlementPending) else exc.reason
                stop = self._recover_settlement(exc.settlement, reason=reason)
                if stop is not None:
                    raise stop from None
                raise
            self.reserved()
            private_directory(self.settings.checkout_dir)
            self._scope = scope
        except (OSError, sqlite3.Error):
            self.close()
            raise StoreError("Ouverture SQLite refusée ; aucun reset.") from None
        except BaseException:
            self.close()
            raise

    def close(self) -> None:
        try:
            if self._db is not None:
                self._db.close()
        finally:
            self._db = None
            self._pid = None
            self._scope = None
            try:
                if self._lock is not None:
                    os.close(self._lock)
            finally:
                self._lock = None
                if self._directory is not None:
                    os.close(self._directory)
                    self._directory = None

    def __exit__(self, *_: object) -> None:
        self.close()

    def db(self) -> sqlite3.Connection:
        if self._db is None or self._poisoned or self._pid != os.getpid():
            raise StoreError("File fermée ou écriture incertaine.")
        return self._db

    @contextmanager
    def transaction(self) -> Iterator[None]:
        # En mode API, aucune requête de lecture ne détient de verrou SQLite
        # lorsque l'écrivain (timeout=0) tente son commit. Jamais d'IO réseau ici.
        with self.read_gate if self.read_gate is not None else nullcontext():
            db = self.db()
            try:
                db.execute("BEGIN IMMEDIATE")
                try:
                    yield
                    db.commit()
                except BaseException:
                    db.rollback()
                    raise
            except sqlite3.Error:
                self._poisoned = True
                raise StoreError("Transaction SQLite échouée ; réouverture requise.") from None

    def _query(self, sql: str, values: tuple[object, ...] = ()) -> sqlite3.Cursor:
        try:
            return self.db().execute(sql, values)
        except sqlite3.Error:
            self._poisoned = True
            raise StoreError("Lecture ou écriture SQLite échouée.") from None

    def _one(self, sql: str, values: tuple[object, ...] = ()) -> tuple[object, ...] | None:
        try:
            raw: tuple[object, ...] | None = self._query(sql, values).fetchone()
            return raw
        except sqlite3.Error:
            self._poisoned = True
            raise StoreError("Lecture SQLite échouée.") from None

    def _rows(self, sql: str, values: tuple[object, ...] = ()) -> list[tuple[object, ...]]:
        try:
            rows: list[tuple[object, ...]] = self._query(sql, values).fetchall()
            return rows
        except sqlite3.Error:
            self._poisoned = True
            raise StoreError("Lecture SQLite échouée.") from None

    def _validate(self, scope: _ScopeMarker) -> None:
        objects = {text(name) for (name,) in self._rows(
            "SELECT name FROM sqlite_schema WHERE type IN ('table','index') AND name NOT LIKE 'sqlite_%'")}
        required = {"budget_profile", "conversations", "messages", "snapshots", "jobs", "queue_pending",
                    "claimed_trigger",
                    "one_running", "one_unsettled", "handled_events", "poll_cursors",
                    "budget_reservations", "budget_receipts"}
        if (self._one("PRAGMA user_version") != (2,)
                or objects != required
                or self._one("PRAGMA quick_check") != ("ok",)
                or self._one("PRAGMA foreign_key_check") is not None):
            raise StoreError("État ou schéma SQLite invalide.")
        if self._one("SELECT body FROM budget_profile WHERE id = 1") != (_profile(self.settings),):
            raise StoreError("Profil financier SQLite absent ou incompatible ; aucun reset.")
        if self._one("SELECT initialization_id FROM budget_profile WHERE id = 1") != (scope.initialization_id,):
            raise StoreError("Base SQLite sans l'identifiant d'initialisation attendu ; aucun reset.")
        if self._one("SELECT COUNT(*) FROM budget_reservations") != (scope.reservations,):
            raise StoreError("Réservations SQLite incompatibles avec le repère ; aucun reset.")

    def _key(self, fields: tuple[object, ...]) -> ConversationKey:
        instance, project, raw_kind, iid = fields
        try:
            key = ConversationKey(digest(instance), integer(project, 1), Kind(text(raw_kind)), integer(iid, 1))
        except ValueError:
            raise StoreError("Clé SQLite invalide.") from None
        if (key.instance != self.instance or key.project not in self.settings.forge.projects
                or key.kind not in (Kind.ISSUE, Kind.MR_MAIN)):
            raise StoreError("Conversation SQLite hors profil.")
        return key

    def _params(self, key: ConversationKey) -> tuple[object, ...]:
        values = (key.instance, key.project, key.kind.value, key.iid)
        self._key(values)
        return values

    def _conversation(self, key: ConversationKey) -> tuple[int, History]:
        row = self._one("""SELECT id,last_audit_revision,previous_last_id FROM conversations
                           WHERE instance=? AND project=? AND kind=? AND iid=?""", self._params(key))
        if row is None:
            raise StoreError("Conversation SQLite absente.")
        ident = integer(row[0], 1)
        history = History(
            None if row[1] is None else text(row[1]),
            frozenset(text(event) for (event,) in self._rows(
                "SELECT event FROM handled_events WHERE conversation=?", (ident,))),
            None if row[2] is None else integer(row[2], 1),
        )
        return ident, history

    def create(self, key: ConversationKey) -> None:
        self._query("""INSERT INTO conversations(instance,project,kind,iid) VALUES (?,?,?,?)
                       ON CONFLICT(instance,project,kind,iid) DO NOTHING""", self._params(key))
        if self._one("SELECT id FROM conversations ORDER BY id LIMIT 1 OFFSET 1000") is not None:
            raise StoreError("Capacité de conversations atteinte ; aucune purge.")

    def keys(self) -> tuple[ConversationKey, ...]:
        return tuple(self._key(row) for row in self._rows(
            "SELECT instance,project,kind,iid FROM conversations ORDER BY instance,project,kind,iid"))

    def _conversation_bytes(self, ident: int, extra: str) -> None:
        row = self._one("""SELECT
            (SELECT COALESCE(SUM(length(CAST(body AS BLOB))+length(CAST(source AS BLOB))),0)
             FROM messages WHERE conversation=?)
          + (SELECT COALESCE(SUM(length(CAST(result_json AS BLOB))),0)
             FROM jobs WHERE conversation=?)""", (ident, ident))
        if row is None or integer(row[0]) + len(extra.encode()) > MAX_BYTES:
            raise StoreError("Capacité de conversation atteinte ; aucune purge.")

    def _put_message(self, ident: int, message: Message) -> int:
        row = self._one("SELECT seq,role,body FROM messages WHERE conversation=? AND source=?",
                        (ident, message.source))
        if row is not None:
            if row[1:] != (message.role, message.body):
                raise StoreError("Référence durable réutilisée avec un contenu différent.")
            return integer(row[0], 1)
        if self._one("""SELECT seq FROM messages WHERE conversation=? ORDER BY seq LIMIT 1 OFFSET 511""",
                     (ident,)) is not None:
            raise StoreError("Capacité de messages atteinte ; aucune purge.")
        self._conversation_bytes(ident, message.source + message.body)
        inserted = self._query("INSERT INTO messages(conversation,source,role,body) VALUES (?,?,?,?)",
                               (ident, message.source, message.role, message.body))
        return integer(inserted.lastrowid, 1)

    def record_input(self, key: ConversationKey, message: Message) -> None:
        with self.transaction():
            self._put_message(self._conversation(key)[0], message)

    def record_snapshot(self, conversation: CollectedConversation) -> None:
        ident, _ = self._conversation(conversation.key)
        value = digest(conversation.digest)
        message = conversation.message
        if message.source != f"gitlab:snapshot:{value}" or fingerprint(message.body) != value:
            raise StoreError("Instantané du lot incohérent.")
        seq = self._put_message(ident, message)
        self._query("""INSERT INTO snapshots VALUES (?,?,?)
                       ON CONFLICT(conversation,digest) DO NOTHING""", (ident, value, seq))

    def _decode_job(self, key: ConversationKey, row: tuple[object, ...]) -> QueueJob:
        (id_raw, action_raw, snap_raw, prompt_raw, signature, raw_trigger, keys_raw, seconds, turn_limit,
         command_limit, turns, commands, attempts, profile, output_limit, output_reserved,
         status_raw, deadline, result_raw, snapshot_body) = row
        value = SnapshotDigest(digest(snap_raw))
        if fingerprint(text(snapshot_body)) != value:
            raise StoreError("Instantané SQLite incohérent.")
        snapshot = object_data(snapshot_body)
        if ((snapshot.get("instance"), snapshot.get("project"), snapshot.get("kind"), snapshot.get("iid"))
                != (key.instance, key.project, key.kind.value, key.iid)):
            raise StoreError("Instantané SQLite hors conversation.")
        raw_keys = decode(keys_raw)
        if not isinstance(raw_keys, list) or not raw_keys:
            raise StoreError("Déclencheur durable invalide.")
        keys = tuple(text(entry) for entry in raw_keys)
        trigger = text(raw_trigger)
        if len(set(keys)) != len(keys) or trigger not in keys:
            raise StoreError("Clés du déclencheur durable incohérentes.")
        try:
            action, status = Action(text(action_raw)), JobStatus(text(status_raw))
        except ValueError:
            raise StoreError("État de job inconnu.") from None
        work = work_for(key.kind, action, snapshot.get("refs"), keys)
        seconds = integer(seconds, 1)
        if seconds > 86400:
            raise StoreError("Durée durable hors bornes.")
        duration = timedelta(seconds=seconds)
        result = None
        if result_raw is not None:
            body = object_data(result_raw).get("body")
            result = DurableResult(text(result_raw), None if body is None else text(body))
        state: JobState
        match status:
            case JobStatus.PENDING:
                state = Pending(duration)
            case JobStatus.RUNNING:
                state = Running(timestamp(deadline))
            case JobStatus.READY | JobStatus.PREPARED | JobStatus.FAILED:
                if result is None or (status is not JobStatus.FAILED and result.body is None):
                    raise StoreError("Résultat durable absent.")
                if status is JobStatus.READY:
                    state = ResultReady(result)
                elif status is JobStatus.PREPARED:
                    state = Prepared(result)
                else:
                    state = Failed(result)
            case JobStatus.INTERRUPTED:
                state = Interrupted(result)
            case JobStatus.OBSOLETE:
                state = Obsolete(result)
            case _:
                raise StoreError("Statut hors daemon.")
        runtime = (None if profile is None else
                   RuntimeBudget(digest(profile), integer(output_limit, 1), integer(output_reserved)))
        return QueueJob(JobId(digest(id_raw)), key, work, value, PromptVersion(text(prompt_raw)), state,
                        duration, text(signature), trigger, keys, integer(turn_limit, 1), integer(command_limit),
                        integer(turns), integer(commands), integer(attempts), runtime)

    _JOB_QUERY = """SELECT j.id,j.action,j.snapshot,j.prompt,j.signature,j.trigger_key,j.keys_json,j.duration,
                           j.turn_limit,j.command_limit,j.turns,j.commands,j.attempts,j.profile_digest,
                           j.output_limit,j.output_reserved,j.status,j.deadline,j.result_json,m.body
                    FROM jobs j JOIN snapshots s ON (j.conversation,j.snapshot)=(s.conversation,s.digest)
                    JOIN messages m ON s.message=m.seq AND j.conversation=m.conversation
                    WHERE j.conversation=?"""

    def job(self, key: ConversationKey, job_id: str) -> QueueJob:
        ident, _ = self._conversation(key)
        row = self._one(self._JOB_QUERY + " AND j.id=?", (ident, digest(job_id)))
        if row is None:
            raise StoreError("Job SQLite absent de la conversation.")
        return self._decode_job(key, row)

    def load(self, key: ConversationKey) -> QueueRecord:
        ident, history = self._conversation(key)
        messages = tuple(Message(text(source), text(role), body if isinstance(body, str) else text(body))
                         for source, role, body in self._rows(
                             "SELECT source,role,body FROM messages WHERE conversation=? ORDER BY seq", (ident,)))
        jobs = tuple(self._decode_job(key, row) for row in self._rows(self._JOB_QUERY + " ORDER BY j.seq", (ident,)))
        return QueueRecord(key, history, messages, jobs)

    def snapshot_body(self, job: QueueJob) -> str:
        ident, _ = self._conversation(job.key)
        row = self._one("""SELECT m.body FROM snapshots s JOIN messages m ON m.seq=s.message
                            AND s.conversation=m.conversation WHERE s.conversation=? AND s.digest=?""",
                        (ident, job.snapshot))
        if row is None or fingerprint(text(row[0])) != job.snapshot:
            raise StoreError("Instantané lié au job absent ou incohérent.")
        return text(row[0])

    def schedule(self, conversation: CollectedConversation, entry: Enqueue, prompt: str) -> QueueJob:
        key = conversation.key
        ident, history = self._conversation(key)
        job_id = fingerprint(canonical((key.parts, entry.trigger, conversation.digest, prompt,
                                        self.settings.forge.identity.signature)))
        row = self._one("SELECT id FROM jobs WHERE id=? AND conversation=?", (job_id, ident))
        if row is not None:
            return self.job(key, job_id)
        if entry.trigger in history.handled:
            raise StoreError("Événement déjà acquitté.")
        if self._one("SELECT seq FROM jobs WHERE conversation=? LIMIT 1 OFFSET 127", (ident,)) is not None:
            raise StoreError("Capacité de jobs atteinte ; aucune purge.")
        action = action_for(entry.work)
        if entry.trigger not in entry.keys:
            raise StoreError("Déclencheur absent des clés d'acquittement.")
        self._query("""INSERT INTO jobs(id,conversation,action,snapshot,prompt,signature,trigger_key,
                                       keys_json,duration,turn_limit,command_limit) VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
                    (job_id, ident, action.value, conversation.digest, prompt,
                     self.settings.forge.identity.signature, entry.trigger, canonical(entry.keys), self.settings.job_seconds,
                     self.settings.turns, self.settings.tool_calls if key.kind is Kind.MR_MAIN else 0))
        return self.job(key, job_id)

    def pending(self) -> tuple[tuple[ConversationKey, JobId], ...]:
        return tuple((self._key(row[:4]), JobId(digest(row[4]))) for row in self._rows(
            """SELECT c.instance,c.project,c.kind,c.iid,j.id FROM jobs j
               JOIN conversations c ON c.id=j.conversation WHERE j.status='pending' ORDER BY j.seq"""))

    def observe_last(self, key: ConversationKey, last_id: int | None) -> None:
        self._query("UPDATE conversations SET previous_last_id=? WHERE id=?",
                    (last_id, self._conversation(key)[0]))

    def cursor(self, instance: str, project: int) -> datetime | None:
        row = self._one("SELECT position FROM poll_cursors WHERE instance=? AND project=?", (instance, project))
        return None if row is None else timestamp(row[0])

    def advance_cursor(self, project: int, position: datetime) -> None:
        previous = self.cursor(self.instance, project)
        if previous is not None:
            position = max(position, previous)
        self._query("""INSERT INTO poll_cursors VALUES (?,?,?) ON CONFLICT(instance,project)
                        DO UPDATE SET position=excluded.position""",
                    (self.instance, project, position.isoformat()))

    def _transition(self, sql: str, args: tuple[object, ...]) -> None:
        if self._query(sql, args).rowcount != 1:
            raise StoreError("Transition SQLite incompatible avec l'état courant.")

    def obsolete(self, job: QueueJob) -> None:
        self._transition("""UPDATE jobs SET status='obsolete' WHERE id=?
                            AND status IN ('pending','interrupted')""", (job.id,))

    def _interrupt_running(self, job: QueueJob) -> None:
        job.running()
        self._transition("""UPDATE jobs SET status='interrupted', deadline=NULL
                            WHERE id=? AND status='running'""", (job.id,))

    def recover(self) -> None:
        with self.transaction():
            rows = self._rows("""SELECT j.id,c.instance,c.project,c.kind,c.iid FROM jobs j
                                 LEFT JOIN conversations c ON c.id=j.conversation
                                 WHERE j.status='running' LIMIT 2""")
            if not rows:
                return
            if len(rows) != 1:
                raise StoreError("Plusieurs calculs SQLite en cours ; arrêt.")
            job_id, *key_fields = rows[0]
            self._interrupt_running(self.job(self._key(tuple(key_fields)), digest(job_id)))

    def _recover_settlement(self, settlement: _PendingSettlement, *,
                            reason: _FinancialStop | None) -> _DocumentedFinancialStop | None:
        stop: _DocumentedFinancialStop | None = None
        with self.transaction():
            try:
                self.reserved()
            except _DocumentedFinancialStop as exc:
                if len(exc.stops) != 1:
                    raise
                documented = next(iter(exc.stops))
                if documented.settlement != settlement or (reason is not None and documented.reason is not reason):
                    raise
                stop = exc
            row = self._one("""SELECT c.instance,c.project,c.kind,c.iid FROM jobs j
                               JOIN conversations c ON c.id=j.conversation
                               JOIN budget_reservations r ON r.job_id=j.id AND r.turn=j.turns
                               WHERE j.id=? AND r.turn=?""", (settlement.job_id, settlement.turn))
            if row is None:
                raise StoreError("Règlement financier en attente hors du tour enregistré ; arrêt.")
            if reason is not None and stop is None and self._one(
                "SELECT 1 FROM budget_receipts WHERE job_id=? AND turn=?",
                (settlement.job_id, settlement.turn),
            ) is not None:
                raise LiveError("Reçu et signal d'arrêt financier contradictoires ; arrêt.")
            job = self.job(self._key(row), settlement.job_id)
            if isinstance(job.state, Running):
                self._interrupt_running(job)
            elif not isinstance(job.state, Interrupted):
                raise StoreError("Règlement financier en attente hors du tour enregistré ; arrêt.")
        return stop

    def start(self, key: ConversationKey, job_id: str, *, profile: Message, output_limit: int) -> QueueJob:
        with self.transaction():
            job = self.job(key, job_id)
            if not isinstance(job.state, Pending) or profile.source != f"runtime:{job_id}:profile":
                raise StoreError("Prise en charge interdite.")
            ident, _ = self._conversation(key)
            self._put_message(ident, profile)
            self._transition("""UPDATE jobs SET status='running',deadline=?,attempts=1,
                                profile_digest=?,output_limit=? WHERE id=? AND status='pending'""",
                             ((self.now() + job.state.duration).isoformat(), fingerprint(profile.body),
                              integer(output_limit, 1), job_id))
            return self.job(key, job_id)

    def _reserve_call(self, key: ConversationKey, job_id: str, resource: str, size: int) -> QueueJob:
        job = self.job(key, job_id)
        if (job.runtime is None or self.now() >= job.running().deadline
                or job.runtime.output_reserved + integer(size, 1) > job.runtime.output_limit):
            raise StoreError("Profil, échéance ou réserve de sortie incohérents.")
        if resource == "turns":
            sql = "UPDATE jobs SET turns=turns+1,output_reserved=output_reserved+? WHERE id=? AND turns<turn_limit"
        elif resource == "commands":
            sql = "UPDATE jobs SET commands=commands+1,output_reserved=output_reserved+? WHERE id=? AND commands<command_limit"
        else:
            raise StoreError("Ressource de calcul inconnue.")
        self._transition(sql, (size, job_id))
        return self.job(key, job_id)

    def reserve_tool(self, key: ConversationKey, job_id: str, size: int, body: str) -> QueueJob:
        with self.transaction():
            job = self._reserve_call(key, job_id, "commands", size)
            self._put_message(self._conversation(key)[0],
                              Message(f"daemon:tool:{job_id}:{job.commands}:intent", "assistant", body))
            return job

    def finish_run(self, key: ConversationKey, job_id: str, outcome: Finished) -> None:
        if not isinstance(outcome, (ResultReady, Failed, Interrupted, Obsolete)):
            raise StoreError("Fin SQLite invalide.")
        result = None if outcome.result is None else outcome.result.encoded
        with self.transaction():
            job = self.job(key, job_id)
            job.running()
            self._conversation_bytes(self._conversation(key)[0], result or "")
            self._transition("UPDATE jobs SET status=?,deadline=NULL,result_json=? WHERE id=? AND status='running'",
                             (status_for(outcome).value, result, job_id))
            if self.job(key, job_id).state != outcome:
                raise StoreError("Résultat durable contradictoire.")

    def complete_prepared(self, key: ConversationKey, job_id: str) -> None:
        with self.transaction():
            job = self.job(key, job_id)
            if not isinstance(job.state, ResultReady):
                raise StoreError("Résultat non exportable.")
            ident, _ = self._conversation(key)
            for event in job.keys:
                self._query("INSERT OR IGNORE INTO handled_events VALUES (?,?)", (ident, event))
            if job.action is Action.AUDIT:
                self._query("UPDATE conversations SET last_audit_revision=? WHERE id=?", (job.revision, ident))
            self._transition("UPDATE jobs SET status='prepared' WHERE id=? AND status='result_ready'", (job_id,))

    def reserved(self) -> Decimal:
        total = Decimal(0)
        counts: dict[str, int] = {}
        stops: set[_StoppedSettlement] = set()
        for job_id, turn, amount, report, receipt, turns in self._rows("""
            SELECT r.job_id,r.turn,r.reserved_usd,r.report_json,t.report_json,j.turns
            FROM budget_reservations r JOIN jobs j ON r.job_id=j.id
            LEFT JOIN budget_receipts t ON (r.job_id,r.turn)=(t.job_id,t.turn)
            ORDER BY r.job_id,r.turn
        """):
            job = digest(job_id)
            count = counts.get(job, 0) + 1
            reserved = decimal_amount(amount)
            turn_number = integer(turn, 1)
            job_turns = integer(turns)
            report_data = object_data(report)
            try:
                canonical_report = canonical(report_data)
            except (ValueError, RecursionError):
                raise LiveError("Journal financier SQLite incohérent.") from None
            if (turn_number != count or count > job_turns
                    or report != canonical_report or report_data.get("reserved_usd") != amount):
                raise LiveError("Journal financier SQLite incohérent.")
            counts[job] = count
            if receipt is None:
                if turn_number < job_turns:
                    raise LiveError("Tour précédent sans reçu financier ; arrêt.")
            elif receipt == _INVALID_COST_RECEIPT:
                # Seule la forme produite par receipt() atteste ce motif.
                stops.add(_StoppedSettlement(_PendingSettlement(job, turn_number), _FinancialStop.INVALID_COST))
            else:
                entry = object_data(receipt)
                if set(entry) != {"cost"}:
                    raise _FinancialStop.INVALID_COST.error()
                value = entry["cost"]
                cost = None if value is None else decimal_amount(value)
                if receipt != canonical({"cost": value}):
                    raise _FinancialStop.INVALID_COST.error()
                if cost is not None and cost > reserved:
                    stops.add(_StoppedSettlement(_PendingSettlement(job, turn_number), _FinancialStop.OVERRUN))
            total = exact_add(total, reserved)
        if any(counts.get(digest(job_id), 0) != integer(turns) for job_id, turns in
               self._rows("SELECT id,turns FROM jobs WHERE turns>0")):
            raise LiveError("Tour sans réservation financière ; aucun reset.")
        if total > decimal_amount(self.settings.ceiling):
            raise LiveError("Plafond financier SQLite dépassé.")
        if stops:
            raise _DocumentedFinancialStop(frozenset(stops))
        return total

    def _reserve_financial_space(self, report: str) -> None:
        row = self._one("""SELECT
            (SELECT COALESCE(SUM(length(CAST(body AS BLOB))),0) FROM budget_profile)
          + (SELECT COALESCE(SUM(length(CAST(report_json AS BLOB)) + ?),0) FROM budget_reservations)
        """, (RECEIPT_BYTES,))
        if row is None or integer(row[0]) + len(report.encode()) + RECEIPT_BYTES > MAX_BYTES:
            raise StoreError("Capacité financière atteinte ; aucune purge.")

    def reserve_inference(self, key: ConversationKey, job_id: str, turn: int, size: int,
                          report: Mapping[str, object]) -> bool:
        scope = self._scope
        if scope is None:
            raise StoreError("Repère de périmètre non chargé.")
        advancing = False
        try:
            with self.transaction():
                job = self.job(key, job_id)
                if turn != job.turns + 1:
                    raise LiveError("Tour déjà réservé ou hors séquence.")
                amount = decimal_amount(report.get("reserved_usd"))
                if exact_add(self.reserved(), amount) > decimal_amount(self.settings.ceiling):
                    return False
                body = canonical(dict(report))
                self._reserve_financial_space(body)
                self._reserve_call(key, job_id, "turns", size)
                self._query("""INSERT INTO budget_reservations(job_id,turn,reserved_usd,report_json)
                               VALUES (?,?,?,?)""", (job.id, turn, report["reserved_usd"], body))
                advancing = True
                self._scope = _advance_scope(scope)
        except BaseException:
            if advancing:
                self._poisoned = True
            raise
        return True

    def receipt(self, key: ConversationKey, job_id: str, turn: int, report: Mapping[str, object]) -> None:
        scope = self._scope
        if scope is None:
            raise StoreError("Repère de périmètre non chargé.")
        pending = _PendingSettlement(job_id, turn)
        marker_error: StoreError | None = None
        with self.transaction():
            job = self.job(key, job_id)
            job.running()
            row = self._one("SELECT reserved_usd FROM budget_reservations WHERE job_id=? AND turn=?",
                            (job_id, turn))
            if row is None or job.turns != turn:
                raise LiveError("Reçu financier hors réservation.")
            existing = self._one("SELECT report_json FROM budget_receipts WHERE job_id=? AND turn=?",
                                 (job_id, turn))
            cost = report.get("cost")
            reserved = decimal_amount(row[0])
            stop: _FinancialStop | None = None
            try:
                if report.get("declared_cost_invalid") is True or "cost" not in report:
                    stop = _FinancialStop.INVALID_COST
                elif cost is not None and decimal_amount(cost) > reserved:
                    stop = _FinancialStop.OVERRUN
            except LiveError:
                stop = _FinancialStop.INVALID_COST
            body = _INVALID_COST_RECEIPT if stop is _FinancialStop.INVALID_COST else canonical({"cost": cost})
            if len(body.encode()) > RECEIPT_BYTES:
                raise StoreError("Reçu non borné.")
            if stop is not None:
                try:
                    _check_financial_stop(scope, initialize=False,
                                          transition=(pending, _StoppedSettlement(pending, stop)))
                except StoreError as exc:
                    # Même si le registre est indisponible, ne pas perdre le reçu SQLite.
                    marker_error = exc
            if existing is None:
                self._query("INSERT INTO budget_receipts VALUES (?,?,?)", (job_id, turn, body))
            elif existing != (body,):
                raise LiveError("Reçu financier contradictoire.")
        if marker_error is not None:
            raise marker_error
        self.reserved()  # Après commit : un reçu incohérent doit aussi bloquer le redémarrage.
        _check_financial_stop(scope, initialize=False, transition=(pending, None))

    def begin_settlement(self, key: ConversationKey, job_id: str, turn: int) -> None:
        scope = self._scope
        if scope is None:
            raise StoreError("Repère de périmètre non chargé.")
        job = self.job(key, job_id)
        job.running()
        if job.turns != turn or self._one(
            """SELECT 1 FROM budget_reservations r
               WHERE r.job_id=? AND r.turn=? AND NOT EXISTS (
                   SELECT 1 FROM budget_receipts t WHERE (t.job_id,t.turn)=(r.job_id,r.turn)
               )""", (job_id, turn)
        ) != (1,):
            raise LiveError("Règlement financier sans réservation active.")
        _check_financial_stop(scope, initialize=False, transition=(None, _PendingSettlement(job_id, turn)))

    def forge_pauses(self) -> dict[int, int]:
        self.db()
        flags = os.O_RDONLY | os.O_CLOEXEC | os.O_NOFOLLOW | os.O_NONBLOCK
        try:
            fd = os.open("forge-pause", flags, dir_fd=self._directory)
        except FileNotFoundError:
            return {}
        except OSError:
            raise StoreError("Échéance de quota illisible ; aucun accès distant.") from None
        with os.fdopen(fd, "rb") as stream:
            _private_file(stream.fileno())
            raw = stream.read(MAX_BYTES + 1)
        if len(raw) > MAX_BYTES:
            raise StoreError("Échéance de quota invalide ; aucun accès distant.")
        try:
            entries = object_data(raw.decode("ascii"))
            scopes = {str(n): n for n in (0, *self.settings.forge.projects)}
            if any(type(value) is not int or not 0 < value < 10**15 for value in entries.values()):
                raise ValueError
            return {scopes[k]: value for k, value in entries.items()}
        except (ValueError, KeyError, TypeError, RecursionError, StoreError):
            raise StoreError("Échéance de quota invalide ; aucun accès distant.") from None

    def defer_forge_until(self, scope: int, timestamp: int) -> None:
        if (type(scope) is not int or scope not in (0, *self.settings.forge.projects)
                or type(timestamp) is not int or not 0 < timestamp < 10**15):
            raise StoreError("Échéance de quota invalide ; aucun accès distant.")
        try:
            active = self.forge_pauses()
            if timestamp > active.get(scope, 0):
                active[scope] = timestamp
                raw = canonical({str(k): v for k, v in active.items()}).encode("ascii")
                if len(raw) > MAX_BYTES:
                    raise StoreError("Échéance de quota non enregistrable ; aucun accès distant.")
                _replace_private_file(self._directory, "forge-pause", raw)
        except OSError:
            raise StoreError("Échéance de quota incertaine ; aucun accès distant.") from None


def _registry_instance(settings: DaemonConfig) -> str:
    return settings.instance if settings.github is not None else _scope_instance(settings.gitlab.url)
