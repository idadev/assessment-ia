"""Adaptateur de lecture GitHub.com ; aucune authentification ou socket à l'import."""
from dataclasses import dataclass, field, replace
import hashlib
import re
import time
from urllib.parse import parse_qs, urlencode, urlsplit

from gitlab_collect import (
    CollectedConversation, CollectionError, Discussion, GitLabReader, ReadCode, RemoteNote,
    _date, _positive, _text,
)
from gitlab_config import AgentIdentity, ConfigError
from gitlab_discovery import _bounds, _ByteBudget
from gitlab_policy import Comment, Kind, Status
from gitlab_revision import Revision, Selection
from gitlab_store import ConversationKey


_API = "https://api.github.com"
WEB = "https://github.com"
INSTANCE = hashlib.sha256(f"github:{WEB}".encode()).hexdigest()
_PART = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,99}\Z")
_SHA = re.compile(r"[a-f0-9]{40}\Z")
_LINK = re.compile(r'<([^<>\s]+)>;\s*rel="(next|prev|first|last)"')


@dataclass(frozen=True)
class Repository:
    id: int
    owner: str
    name: str

    def __post_init__(self):
        _positive(self.id)
        if any(not isinstance(part, str) or not _PART.fullmatch(part)
               for part in (self.owner, self.name)):
            raise CollectionError(ReadCode.INVALID)

    @property
    def full_name(self):
        return f"{self.owner}/{self.name}"

    @property
    def prefix(self):
        return "/repos/" + self.full_name

    def paths(self, suffix):
        return (self.prefix + suffix, f"/repositories/{self.id}" + suffix)


@dataclass(frozen=True)
class GitHubConfig:
    repositories: tuple[Repository, ...]
    identity: AgentIdentity
    token: str = field(repr=False)

    def __post_init__(self):
        if (not isinstance(self.repositories, tuple) or not 1 <= len(self.repositories) <= 256
                or any(not isinstance(repo, Repository) for repo in self.repositories)
                or len(set(self.projects)) != len(self.repositories)
                or len({repo.full_name.casefold() for repo in self.repositories}) != len(self.repositories)
                or not isinstance(self.identity, AgentIdentity)
                or not isinstance(self.token, str)
                or not re.fullmatch(r"[A-Za-z0-9_-]{1,2048}", self.token)):
            raise ConfigError("Dépôts, identité ou jeton GitHub invalides.")

    @property
    def projects(self):
        return tuple(repo.id for repo in self.repositories)


@dataclass(frozen=True)
class GitHubGET:
    repo: Repository
    http: object
    token: str = field(repr=False)

    def __post_init__(self):
        if not isinstance(self.repo, Repository) or not isinstance(self.token, str) or not re.fullmatch(
            r"[A-Za-z0-9_-]{1,2048}", self.token
        ):
            raise CollectionError(ReadCode.INVALID)

    def get(self, path, params, *, timeout, max_bytes):
        if not isinstance(path, str) or not re.fullmatch(
            r"(?:|/issues(?:/[1-9][0-9]*(?:/comments)?)?"
            r"|/pulls(?:/[1-9][0-9]*(?:/comments|/reviews)?)?"
            r"|/compare/[a-f0-9]{40}\.\.\.[a-f0-9]{40})", path
        ):
            raise CollectionError(ReadCode.FORBIDDEN)
        url = _API + self.repo.prefix + path
        return self.http.request(
            "GET", url + ("?" + urlencode(params) if params else ""),
            {"Authorization": f"Bearer {self.token}", "Accept": "application/vnd.github+json",
             "X-GitHub-Api-Version": "2022-11-28"},
            timeout=timeout, max_bytes=max_bytes,
        )


def _sha(value):
    if not isinstance(value, str) or not _SHA.fullmatch(value):
        raise CollectionError(ReadCode.INVALID)
    return value


def _status(value, merged_at):
    if value == "open" and merged_at is None:
        return Status.OPENED
    if value != "closed":
        raise CollectionError(ReadCode.INVALID)
    if merged_at is None:
        return Status.CLOSED
    _date(merged_at)
    return Status.MERGED


class GitHubReader(GitLabReader):
    """Réutilise les bornes et la confirmation de deux instantanés, pas le JSON GitLab."""

    def __init__(self, repo, transport, limits, **options):
        super().__init__(transport, limits, **options)
        self.repo = repo

    @property
    def instance(self):
        return INSTANCE

    def _check_repo(self):
        remote, _ = self._get("", {})
        if (_positive(remote["id"]) != self.repo.id
                or _text(remote["full_name"]).casefold() != self.repo.full_name.casefold()):
            raise CollectionError(ReadCode.CHANGED)

    def _next(self, path, params, headers, page):
        links = [v for k, v in headers.items() if k.lower() == "link"]
        if not links:
            return False
        if len(links) != 1:
            raise CollectionError(ReadCode.INCOMPLETE)
        relations = set()
        for item in links[0].split(","):
            match = _LINK.fullmatch(item.strip())
            if match is None or match[2] in relations:
                raise CollectionError(ReadCode.INCOMPLETE)
            url, relation = urlsplit(match[1]), match[2]
            relations.add(relation)
            query = parse_qs(url.query, strict_parsing=True, keep_blank_values=True, max_num_fields=12)
            expected = {k: [str(v)] for k, v in params.items() if k != "page"}
            number = query.pop("page", [])
            if (url.scheme != "https" or url.netloc != "api.github.com" or url.fragment
                    or url.path not in self.repo.paths(path) or query != expected
                    or len(number) != 1 or not re.fullmatch(r"[1-9][0-9]{0,8}", number[0])
                    or (relation == "next" and int(number[0]) != page + 1)):
                raise CollectionError(ReadCode.INCOMPLETE)
        return "next" in relations

    def _pages(self, path, params):
        seen, rows = set(), []
        for page in range(1, self.limits.max_pages + 1):
            query = dict(params, page=page, per_page=self.limits.per_page)
            body, headers = self._get(path, query)
            if not isinstance(body, list) or not isinstance(headers, dict):
                raise CollectionError(ReadCode.INVALID)
            following = self._next(path, query, headers, page)
            if len(body) > self.limits.per_page or (following and len(body) != self.limits.per_page):
                raise CollectionError(ReadCode.INCOMPLETE)
            for row in body:
                ident = _positive(row["id"])
                if ident in seen:
                    raise CollectionError(ReadCode.CHANGED)
                seen.add(ident)
                rows.append(row)
                if len(rows) > self.limits.max_items:
                    raise CollectionError(ReadCode.LIMIT)
            if not following:
                return rows
        raise CollectionError(ReadCode.LIMIT)

    def _notes(self, number, namespace):
        paths = {
            "general": (f"/issues/{number}/comments", "issue_url", f"/issues/{number}"),
            "inline": (f"/pulls/{number}/comments", "pull_request_url", f"/pulls/{number}"),
            "review": (f"/pulls/{number}/reviews", "pull_request_url", f"/pulls/{number}"),
        }
        path, target_field, target = paths[namespace]
        for row in self._pages(path, {}):
            if row[target_field] not in (_API + p for p in self.repo.paths(target)):
                raise CollectionError(ReadCode.INVALID)
            if namespace == "review":
                # Une revue non soumise n'appartient pas aux échanges observables.
                if row["state"] == "PENDING" or not row["body"]:
                    continue
                created = updated = _date(row["submitted_at"])
            else:
                created, updated = _date(row["created_at"]), _date(row["updated_at"])
                if updated < created:
                    raise CollectionError(ReadCode.INVALID)
            ident = _positive(row["id"])
            author = row["user"]
            yield Discussion(
                f"{namespace}-{ident}", namespace == "general",
                (RemoteNote(Comment(ident, created, _text(row["body"])), updated,
                            _positive(author["id"]), _text(author["login"]), False, False),),
            )

    def _conversation_for(self, kind, number, *, listing_id=None):
        prefix = "issues" if kind is Kind.ISSUE else "pulls"
        data, _ = self._get(f"/{prefix}/{number}", {})
        ident = _positive(data["id"])
        if _positive(data["number"]) != number or (listing_id is not None and ident != listing_id):
            raise CollectionError(ReadCode.CHANGED)
        if data["url"] not in (_API + path for path in self.repo.paths(f"/{prefix}/{number}")):
            raise CollectionError(ReadCode.INVALID)
        refs = None
        if kind is Kind.MR_MAIN:
            if _positive(data["base"]["repo"]["id"]) != self.repo.id:
                raise CollectionError(ReadCode.INVALID)
            target, head = _sha(data["base"]["sha"]), _sha(data["head"]["sha"])
            comparison, _ = self._get(f"/compare/{target}...{head}", {"per_page": 1})
            if _sha(comparison["base_commit"]["sha"]) != target:
                raise CollectionError(ReadCode.CHANGED)
            refs = (_sha(comparison["merge_base_commit"]["sha"]), target, head)
        elif "pull_request" in data:
            raise CollectionError(ReadCode.CHANGED)
        status = _status(data["state"], data["merged_at"] if refs else None)
        discussions = tuple(self._notes(number, "general"))
        if refs:
            discussions += tuple(self._notes(number, "inline")) + tuple(self._notes(number, "review"))
        if len(discussions) > self.limits.max_items:
            raise CollectionError(ReadCode.LIMIT)
        return CollectedConversation(
            ConversationKey(self.instance, self.repo.id, kind, number),
            _text(data["title"]), _text(data["body"] if data["body"] is not None else ""),
            _date(data["updated_at"]), status, refs, discussions,
        )

    def _scan(self, instance, project):
        if instance != self.instance or project != self.repo.id:
            raise CollectionError(ReadCode.FORBIDDEN)
        self._check_repo()
        rows, seen, size = [], set(), 0
        for kind, path in ((Kind.ISSUE, "/issues"), (Kind.MR_MAIN, "/pulls")):
            for row in self._pages(path, {"state": "all", "sort": "created", "direction": "asc"}):
                if kind is Kind.ISSUE and "pull_request" in row:
                    continue
                number = _positive(row["number"])
                if number in seen:
                    raise CollectionError(ReadCode.CHANGED)
                seen.add(number)
                snapshot = self._conversation_for(kind, number, listing_id=_positive(row["id"]))
                size += len(snapshot.message.body.encode())
                rows.append(snapshot)
                if size > self.limits.max_snapshot_bytes or len(rows) > self.limits.max_items:
                    raise CollectionError(ReadCode.LIMIT)
        return tuple(sorted(rows, key=lambda row: (row.key.kind.value, row.key.iid)))

    def revision_for(self, conversation):
        """Le contrôleur pourra acquérir le head depuis le dépôt cible, pas le fork."""
        key = conversation.key
        if (key.instance != self.instance or key.project != self.repo.id
                or key.kind is not Kind.MR_MAIN or conversation.refs is None):
            raise CollectionError(ReadCode.FORBIDDEN)
        return Revision(key.project, Selection(mr=key.iid), str(key.iid), conversation.refs[2],
                        conversation.refs, f"refs/pull/{key.iid}/head",
                        WEB + "/" + self.repo.full_name + ".git", auth_login="x-access-token")


class _TargetReader(GitHubReader):
    def __init__(self, repo, transport, limits, target, deadline, **options):
        super().__init__(repo, transport, limits, **options)
        self.target, self.caller_deadline = target, deadline

    def check(self):
        self._deadline = min(self._deadline, self.caller_deadline)
        super().check()

    def _scan(self, instance, project):
        self._check_repo()
        snapshot = self._conversation_for(self.target.kind, self.target.iid)
        if len(snapshot.message.body.encode()) > self.limits.max_snapshot_bytes:
            raise CollectionError(ReadCode.LIMIT)
        self.check()
        return (snapshot,)


class GitHubSource:
    """Relit seulement la cible autorisée, avec une borne globale d'octets."""

    readonly_live = True
    profile = "github-repository-v1"

    def __init__(self, repo, transport, limits, *, monotonic=time.monotonic, cancelled=lambda: False):
        self.repo, self.transport, self.limits = repo, transport, limits
        self.monotonic, self.cancelled = monotonic, cancelled

    def _read(self, key, *, timeout, max_bytes, cancelled):
        _bounds(timeout, max_bytes)
        reader = _TargetReader(
            self.repo, _ByteBudget(self.transport, max_bytes),
            replace(self.limits, max_snapshot_bytes=min(max_bytes, self.limits.max_snapshot_bytes)),
            key, self.monotonic() + timeout, monotonic=self.monotonic,
            cancelled=lambda: cancelled() or self.cancelled(),
        )
        if (not isinstance(key, ConversationKey) or key.project != self.repo.id
                or key.instance != reader.instance or key.kind not in (Kind.ISSUE, Kind.MR_MAIN)):
            raise CollectionError(ReadCode.FORBIDDEN)
        return reader, reader.collect_project(key.instance, key.project)[0]

    def current(self, key, *, timeout, max_bytes, cancelled):
        return self._read(key, timeout=timeout, max_bytes=max_bytes, cancelled=cancelled)[1]

    def revision(self, key, refs, *, timeout, max_bytes, cancelled):
        if not isinstance(key, ConversationKey) or key.kind is not Kind.MR_MAIN:
            raise CollectionError(ReadCode.FORBIDDEN)
        reader, current = self._read(key, timeout=timeout, max_bytes=max_bytes, cancelled=cancelled)
        if current.refs != refs:
            raise CollectionError(ReadCode.CHANGED)
        return reader.revision_for(current)
