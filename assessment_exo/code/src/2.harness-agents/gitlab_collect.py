"""Lecture GitLab injectée et normalisation bornée ; aucun transport réseau livré."""

from dataclasses import asdict, dataclass
from datetime import datetime
from enum import Enum
import hashlib
import json
import re
import time
from typing import Callable, Protocol

from gitlab_policy import Comment, Kind, Snapshot, Status
from gitlab_store import ConversationKey, Message, StoreError


class ReadCode(str, Enum):
    AUTHENTICATION = "authentication"
    FORBIDDEN = "forbidden"
    NOT_FOUND = "not_found"
    RATE_LIMIT = "rate_limit"
    TIMEOUT = "timeout"
    TRANSPORT = "transport"
    REDIRECT = "redirect"
    INVALID = "invalid_response"
    INCOMPLETE = "incomplete_pagination"
    CHANGED = "changed_during_collection"
    LIMIT = "collection_limit"
    CANCELLED = "cancelled"


class CollectionError(RuntimeError):
    def __init__(self, code):
        self.code = ReadCode(code)
        super().__init__(f"Collecte GitLab arrêtée : {self.code.value}.")


def _positive(value):
    if type(value) is not int or not 0 < value <= 2**63 - 1:
        raise CollectionError(ReadCode.INVALID)
    return value


def _text(value):
    if not isinstance(value, str) or "\x00" in value:
        raise CollectionError(ReadCode.INVALID)
    try:
        value.encode("utf-8")
    except UnicodeError:
        raise CollectionError(ReadCode.INVALID) from None
    return value


def _date(value):
    try:
        parsed = datetime.fromisoformat(value)
        if parsed.tzinfo is None or parsed.utcoffset() is None:
            raise ValueError
        return parsed
    except (ValueError, TypeError):
        raise CollectionError(ReadCode.INVALID) from None


def _boolean(value):
    if type(value) is not bool:
        raise CollectionError(ReadCode.INVALID)
    return value


def _object(pairs):
    result = {}
    for name, value in pairs:
        if name in result:
            raise CollectionError(ReadCode.INVALID)
        result[name] = value
    return result


def _canonical(value):
    return json.dumps(value, ensure_ascii=True, sort_keys=True, separators=(",", ":"))


@dataclass(frozen=True)
class ReadLimits:
    per_page: int
    max_pages: int
    max_items: int
    max_calls: int
    max_response_bytes: int
    max_snapshot_bytes: int
    request_seconds: int
    pass_seconds: int

    def __post_init__(self):
        for value in asdict(self).values():
            _positive(value)
        if self.per_page > 100:
            raise CollectionError(ReadCode.INVALID)


@dataclass(frozen=True)
class ReadResponse:
    status: int
    body: bytes
    headers: dict[str, str]


class ReadTransport(Protocol):
    def get(self, path: str, params: dict, *, timeout: float,
            max_bytes: int) -> ReadResponse: ...


@dataclass(frozen=True)
class RemoteNote:
    comment: Comment
    updated_at: datetime
    author_id: int
    username: str
    system: bool
    resolved: bool

    def payload(self):
        return {
            "id": self.comment.id, "created_at": self.comment.created_at.isoformat(),
            "updated_at": self.updated_at.isoformat(), "body": self.comment.body,
            "author_id": self.author_id, "username": self.username,
            "system": self.system, "resolved": self.resolved,
        }


@dataclass(frozen=True)
class Discussion:
    id: str
    individual: bool
    notes: tuple[RemoteNote, ...]


@dataclass(frozen=True)
class CollectedConversation:
    key: ConversationKey
    title: str
    description: str
    updated_at: datetime
    status: Status
    refs: tuple[str, str, str] | None  # base/start/head, pas seulement le nom de branche
    discussions: tuple[Discussion, ...]

    @property
    def main_notes(self):
        return tuple(sorted(
            (note for discussion in self.discussions
             if self.key.kind is Kind.ISSUE or discussion.individual
             for note in discussion.notes if not note.resolved),
            key=lambda n: (n.comment.created_at, n.comment.id),
        ))

    @property
    def policy_snapshot(self):
        return Snapshot(self.key.kind, self.status,
                        tuple(n.comment for n in self.main_notes),
                        self.refs[2] if self.refs else None)

    @property
    def payload(self):
        return {
            "schema": 1, "instance": self.key.instance, "project": self.key.project,
            "kind": self.key.kind.value, "iid": self.key.iid,
            "title": self.title, "description": self.description,
            "updated_at": self.updated_at.isoformat(), "status": self.status.value,
            "refs": self.refs,
            "discussions": [
                {"id": d.id, "individual": d.individual,
                 "notes": [n.payload() for n in d.notes]} for d in self.discussions
            ],
        }

    @property
    def message(self):
        body = _canonical(self.payload)
        digest = hashlib.sha256(body.encode()).hexdigest()
        return Message(f"gitlab:snapshot:{digest}", "user", body)

    @property
    def digest(self):
        return hashlib.sha256(self.message.body.encode()).hexdigest()


class GitLabReader:
    """Deux balayages complets concordants ; pas une transaction distante."""
    def __init__(self, transport: ReadTransport, limits: ReadLimits, *,
                 monotonic: Callable = time.monotonic, cancelled: Callable = lambda: False):
        if not isinstance(limits, ReadLimits):
            raise CollectionError(ReadCode.INVALID)
        self.transport, self.limits = transport, limits
        self.monotonic, self.cancelled = monotonic, cancelled
        self.calls = 0
        self._deadline = 0

    def check(self):
        if self.cancelled():
            raise CollectionError(ReadCode.CANCELLED)
        if self.monotonic() >= self._deadline:
            raise CollectionError(ReadCode.TIMEOUT)

    def _get(self, path, params):
        self.check()
        if self.calls >= self.limits.max_calls:
            raise CollectionError(ReadCode.LIMIT)
        self.calls += 1
        remaining = self._deadline - self.monotonic()
        if remaining <= 0:
            raise CollectionError(ReadCode.TIMEOUT)
        try:
            response = self.transport.get(
                path, dict(params),
                timeout=min(self.limits.request_seconds, remaining),
                max_bytes=self.limits.max_response_bytes,
            )
        except TimeoutError:
            raise CollectionError(ReadCode.TIMEOUT) from None
        except (CollectionError, StoreError):
            raise
        except Exception:
            raise CollectionError(ReadCode.TRANSPORT) from None
        self.check()
        if not isinstance(response, ReadResponse) or type(response.status) is not int:
            raise CollectionError(ReadCode.INVALID)
        failures = {401: ReadCode.AUTHENTICATION, 403: ReadCode.FORBIDDEN,
                    404: ReadCode.NOT_FOUND, 429: ReadCode.RATE_LIMIT}
        if response.status in failures:
            raise CollectionError(failures[response.status])
        if 300 <= response.status < 400:
            raise CollectionError(ReadCode.REDIRECT)
        if response.status != 200:
            raise CollectionError(ReadCode.TRANSPORT)
        if not isinstance(response.body, bytes):
            raise CollectionError(ReadCode.INVALID)
        if len(response.body) > self.limits.max_response_bytes:
            raise CollectionError(ReadCode.LIMIT)
        try:
            data = json.loads(response.body.decode("utf-8"), object_pairs_hook=_object)
        except (ValueError, TypeError, UnicodeError, RecursionError):
            raise CollectionError(ReadCode.INVALID) from None
        return data, response.headers

    def _pages(self, path, params):
        rows, seen, total = [], set(), None
        for page in range(1, self.limits.max_pages + 1):
            data, headers = self._get(
                path, {**params, "page": page, "per_page": self.limits.per_page})
            if not isinstance(data, list) or any(not isinstance(row, dict) for row in data):
                raise CollectionError(ReadCode.INVALID)
            if not isinstance(headers, dict) or any(
                    not isinstance(k, str) or not isinstance(v, str) for k, v in headers.items()):
                raise CollectionError(ReadCode.INVALID)
            headers = {k.lower(): v for k, v in headers.items()}
            if (headers.get("x-page") != str(page)
                    or headers.get("x-per-page") != str(self.limits.per_page)
                    or "x-next-page" not in headers):
                raise CollectionError(ReadCode.INCOMPLETE)
            next_page = headers["x-next-page"]
            if next_page not in ("", str(page + 1)):
                raise CollectionError(ReadCode.INCOMPLETE)
            if len(data) > self.limits.per_page or (next_page and len(data) != self.limits.per_page):
                raise CollectionError(ReadCode.INCOMPLETE)
            if "x-total" in headers:
                if not re.fullmatch(r"0|[1-9][0-9]{0,18}", headers["x-total"]):
                    raise CollectionError(ReadCode.INVALID)
                found = int(headers["x-total"])
                if total is not None and total != found:
                    raise CollectionError(ReadCode.CHANGED)
                total = found
            for row in data:
                identity = row.get("id")
                if type(identity) not in (int, str) or not identity or identity in seen:
                    raise CollectionError(ReadCode.CHANGED)
                seen.add(identity)
                rows.append(row)
                if len(rows) > self.limits.max_items:
                    raise CollectionError(ReadCode.LIMIT)
            if not next_page:
                if total is not None and total != len(rows):
                    raise CollectionError(ReadCode.INCOMPLETE)
                return rows
        raise CollectionError(ReadCode.LIMIT)

    def _conversation(self, instance, project, kind, iid, resource):
        if (resource["project_id"] != project or type(resource["project_id"]) is not int
                or _positive(resource["iid"]) != iid):
            raise CollectionError(ReadCode.INVALID)
        _positive(resource["id"])
        status = Status(resource["state"])
        if status not in (Status.OPENED, Status.CLOSED, Status.MERGED):
            raise CollectionError(ReadCode.INVALID)
        if kind is Kind.ISSUE and status is Status.MERGED:
            raise CollectionError(ReadCode.INVALID)
        refs = None
        if kind is Kind.MR_MAIN:
            values = resource.get("diff_refs")
            if not isinstance(values, dict) or any(not values.get(k) for k in (
                    "base_sha", "start_sha", "head_sha")):
                raise CollectionError(ReadCode.INCOMPLETE)
            refs = tuple(values[k] for k in ("base_sha", "start_sha", "head_sha"))
            if any(not isinstance(v, str) or not re.fullmatch(
                    r"[0-9a-f]{40}|[0-9a-f]{64}", v) for v in refs):
                raise CollectionError(ReadCode.INVALID)
        endpoint = "issues" if kind is Kind.ISSUE else "merge_requests"
        rows = self._pages(f"/projects/{project}/{endpoint}/{iid}/discussions", {})
        discussions, seen_notes = [], set()
        for row in rows:
            discussion_id = row["id"]
            if (not isinstance(discussion_id, str) or not re.fullmatch(
                    r"[A-Za-z0-9_-]{1,128}", discussion_id)):
                raise CollectionError(ReadCode.INVALID)
            individual = _boolean(row["individual_note"])
            notes = row["notes"]
            if not isinstance(notes, list) or not notes or (individual and len(notes) != 1):
                raise CollectionError(ReadCode.INVALID)
            normalized = []
            for note in notes:
                note_id = _positive(note["id"])
                if note_id in seen_notes:
                    raise CollectionError(ReadCode.CHANGED)
                seen_notes.add(note_id)
                if len(seen_notes) > self.limits.max_items:
                    raise CollectionError(ReadCode.LIMIT)
                if note["project_id"] != project or type(note["project_id"]) is not int:
                    raise CollectionError(ReadCode.INVALID)
                note_iid = note.get("noteable_iid")
                if note_iid is not None and _positive(note_iid) != iid:
                    raise CollectionError(ReadCode.INVALID)
                if individual and note.get("type") is not None:
                    raise CollectionError(ReadCode.INVALID)
                resolvable = _boolean(note["resolvable"])
                resolved = _boolean(note["resolved"]) if resolvable else False
                normalized.append(RemoteNote(
                    Comment(note_id, _date(note["created_at"]), _text(note["body"])),
                    _date(note["updated_at"]), _positive(note["author"]["id"]),
                    _text(note["author"]["username"]), _boolean(note["system"]), resolved,
                ))
            discussions.append(Discussion(
                discussion_id, individual,
                tuple(sorted(normalized, key=lambda n: (n.comment.created_at, n.comment.id))),
            ))
        return CollectedConversation(
            ConversationKey(instance, project, kind, iid), _text(resource["title"]),
            _text(resource["description"] if resource["description"] is not None else ""),
            _date(resource["updated_at"]), status, refs,
            tuple(sorted(discussions, key=lambda d: d.id)),
        )

    def _scan(self, instance, project):
        conversations, size = [], 0
        for kind, endpoint in ((Kind.ISSUE, "issues"), (Kind.MR_MAIN, "merge_requests")):
            rows = self._pages(f"/projects/{project}/{endpoint}",
                               {"state": "all", "scope": "all",
                                "order_by": "created_at", "sort": "asc"})
            seen_iids = set()
            for row in rows:
                iid = _positive(row["iid"])
                if (type(row["project_id"]) is not int or row["project_id"] != project
                        or iid in seen_iids):
                    raise CollectionError(ReadCode.INVALID)
                seen_iids.add(iid)
                detail, _ = self._get(f"/projects/{project}/{endpoint}/{iid}", {})
                if not isinstance(detail, dict) or _positive(row["id"]) != detail.get("id"):
                    raise CollectionError(ReadCode.INVALID)
                conversation = self._conversation(instance, project, kind, iid, detail)
                size += len(conversation.message.body.encode())
                if size > self.limits.max_snapshot_bytes:
                    raise CollectionError(ReadCode.LIMIT)
                conversations.append(conversation)
                if len(conversations) > self.limits.max_items:
                    raise CollectionError(ReadCode.LIMIT)
        return tuple(sorted(conversations, key=lambda c: (c.key.kind.value, c.key.iid)))

    def collect_project(self, instance, project):
        _positive(project)
        # La validation de clé n'ouvre aucun dossier.
        ConversationKey(instance, project, Kind.ISSUE, 1)
        self.calls = 0
        self._deadline = self.monotonic() + self.limits.pass_seconds
        try:
            first = self._scan(instance, project)
            second = self._scan(instance, project)
            if tuple(c.digest for c in first) != tuple(c.digest for c in second):
                raise CollectionError(ReadCode.CHANGED)
            return second
        except (ValueError, TypeError, KeyError, AttributeError, RecursionError):
            raise CollectionError(ReadCode.INVALID) from None
