"""Découverte des projets configurés et relecture ciblée, sur HTTP injecté."""

from dataclasses import replace
import hashlib
import re
import time
from urllib.parse import urlencode, urlsplit

from gitlab_collect import (
    CollectedConversation, CollectionError, GitLabReader, ReadCode, ReadLimits, ReadResponse,
)
from gitlab_config import GitLabConfig
from gitlab_policy import Kind
from gitlab_revision import Revision, Selection, sha
from gitlab_store import ConversationKey, StoreError


def _bounds(timeout, max_bytes):
    if (type(timeout) not in (int, float) or not 0 < timeout <= 2**63 - 1
            or type(max_bytes) is not int or not 0 < max_bytes <= 2**63 - 1):
        raise CollectionError(ReadCode.INVALID)


class ProjectGET:
    """GET des seuls projets configurés ; aucune branche, URL libre ou écriture."""

    def __init__(self, config: GitLabConfig, http):
        if not isinstance(config, GitLabConfig):
            raise CollectionError(ReadCode.INVALID)
        self.config, self.http = config, http
        self._projects = {str(project) for project in config.projects}

    def get(self, path, params, *, timeout, max_bytes):
        match = re.fullmatch(
            r"/projects/([1-9][0-9]*)(?:/(?:issues|merge_requests)"
            r"(?:/[1-9][0-9]*(?:/discussions)?)?)?",
            path if isinstance(path, str) else "",
        )
        if match is None or match[1] not in self._projects:
            raise CollectionError(ReadCode.FORBIDDEN)
        _bounds(timeout, max_bytes)
        if (not isinstance(params, dict) or any(
                not isinstance(k, str) or not k or type(v) not in (str, int)
                for k, v in params.items())):
            raise CollectionError(ReadCode.INVALID)
        try:
            suffix = "?" + urlencode(params) if params else ""
        except (ValueError, TypeError, UnicodeError):
            raise CollectionError(ReadCode.INVALID) from None
        try:
            response = self.http.request(
                "GET", self.config.url.rstrip("/") + "/api/v4" + path + suffix,
                {"PRIVATE-TOKEN": self.config.token}, timeout=timeout, max_bytes=max_bytes,
            )
        except TimeoutError:
            raise CollectionError(ReadCode.TIMEOUT) from None
        except (CollectionError, StoreError):
            raise
        except Exception:
            raise CollectionError(ReadCode.TRANSPORT) from None
        if (not isinstance(response, ReadResponse) or type(response.status) is not int
                or not isinstance(response.body, bytes) or not isinstance(response.headers, dict)
                or any(not isinstance(k, str) or not isinstance(v, str)
                       for k, v in response.headers.items())):
            raise CollectionError(ReadCode.INVALID)
        if len(response.body) > max_bytes:
            raise CollectionError(ReadCode.LIMIT)
        return response


class _ByteBudget:
    """Le plafond de l'appel couvre les deux balayages, pas chaque réponse seule."""

    def __init__(self, transport, maximum):
        self.transport, self.remaining = transport, maximum

    def get(self, path, params, *, timeout, max_bytes):
        if self.remaining <= 0:
            raise CollectionError(ReadCode.LIMIT)
        response = self.transport.get(path, params, timeout=timeout,
                                      max_bytes=min(max_bytes, self.remaining))
        self.remaining -= len(response.body)
        return response


def _clone_url(config, project, metadata):
    if (not isinstance(metadata, dict) or type(metadata.get("id")) is not int
            or metadata["id"] != project):
        raise CollectionError(ReadCode.INVALID)
    clone = metadata.get("http_url_to_repo")
    if not isinstance(clone, str):
        raise CollectionError(ReadCode.INVALID)
    try:
        url = urlsplit(clone)
        prefix = config.url.rstrip("/") + "/"
        relative = clone.removeprefix(prefix)
        valid = (
            clone.startswith(prefix) and url.username is None and url.password is None
            and not url.query and not url.fragment and relative.endswith(".git")
            and all(re.fullmatch(r"[A-Za-z0-9_-][A-Za-z0-9_.-]*", part)
                    and part not in (".", "..") for part in relative.split("/"))
        )
    except (ValueError, UnicodeError):
        valid = False
    if not valid:
        raise CollectionError(ReadCode.INVALID)
    return clone


class _TargetReader(GitLabReader):
    """Conserve pagination/normalisation/double scan sans découvrir d'autres cibles."""

    def __init__(self, config, transport, limits, key, refs, deadline, **options):
        super().__init__(transport, limits, **options)
        self.config, self.key, self.expected_refs = config, key, refs
        self.caller_deadline = deadline
        self.revision = None

    def check(self):
        # collect_project initialise sa propre échéance ; il ne peut élargir celle de l'appelant.
        self._deadline = min(self._deadline, self.caller_deadline)
        super().check()

    def _scan(self, instance, project):
        key = self.key
        endpoint = "issues" if key.kind is Kind.ISSUE else "merge_requests"
        resource, _ = self._get(f"/projects/{project}/{endpoint}/{key.iid}", {})
        if not isinstance(resource, dict):
            raise CollectionError(ReadCode.INVALID)
        conversation = self._conversation(instance, project, key.kind, key.iid, resource)
        if (key.kind is Kind.MR_MAIN and resource.get("sha") is not None
                and resource["sha"] != conversation.refs[2]):
            raise CollectionError(ReadCode.CHANGED)
        if len(conversation.message.body.encode()) > self.limits.max_snapshot_bytes:
            raise CollectionError(ReadCode.LIMIT)
        if self.expected_refs is not None:
            if conversation.refs != self.expected_refs:
                raise CollectionError(ReadCode.CHANGED)
            metadata, _ = self._get(f"/projects/{project}", {})
            clone = _clone_url(self.config, project, metadata)
            revision = Revision(
                project, Selection(mr=key.iid), str(key.iid), conversation.refs[2],
                conversation.refs, f"refs/merge-requests/{key.iid}/head", clone,
            )
            if self.revision is not None and self.revision != revision:
                raise CollectionError(ReadCode.CHANGED)
            self.revision = revision
        self.check()
        return (conversation,)


class ProjectSource:
    """Revalidation d'une conversation découverte ; aucun sélecteur implicite."""

    readonly_live = True
    profile = "gitlab-projects-v1"

    def __init__(self, config, http, limits: ReadLimits, *,
                 monotonic=time.monotonic, cancelled=lambda: False):
        if (not isinstance(limits, ReadLimits) or not callable(monotonic)
                or not callable(cancelled)):
            raise CollectionError(ReadCode.INVALID)
        self.transport = ProjectGET(config, http)
        self.config, self.limits = config, limits
        self.monotonic, self.cancelled = monotonic, cancelled
        self.instance = hashlib.sha256(config.url.rstrip("/").encode()).hexdigest()

    def _reader(self, key, refs, timeout, max_bytes, cancelled):
        if (not isinstance(key, ConversationKey) or key.instance != self.instance
                or key.project not in self.config.projects
                or key.kind not in (Kind.ISSUE, Kind.MR_MAIN)):
            raise CollectionError(ReadCode.FORBIDDEN)
        _bounds(timeout, max_bytes)
        if not callable(cancelled):
            raise CollectionError(ReadCode.INVALID)
        limits = replace(
            self.limits, max_response_bytes=min(max_bytes, self.limits.max_response_bytes),
            max_snapshot_bytes=min(max_bytes, self.limits.max_snapshot_bytes),
        )
        return _TargetReader(
            self.config, _ByteBudget(self.transport, max_bytes), limits, key, refs,
            self.monotonic() + timeout, monotonic=self.monotonic,
            cancelled=lambda: self.cancelled() or cancelled(),
        )

    def current(self, key, *, timeout, max_bytes, cancelled) -> CollectedConversation:
        reader = self._reader(key, None, timeout, max_bytes, cancelled)
        return reader.collect_project(key.instance, key.project)[0]

    def revision(self, key, refs, *, timeout, max_bytes, cancelled) -> Revision:
        if not isinstance(key, ConversationKey) or key.kind is not Kind.MR_MAIN:
            raise CollectionError(ReadCode.FORBIDDEN)
        if not isinstance(refs, tuple) or len(refs) != 3:
            raise CollectionError(ReadCode.INVALID)
        expected = tuple(sha(value) for value in refs)
        reader = self._reader(key, expected, timeout, max_bytes, cancelled)
        reader.collect_project(key.instance, key.project)
        return reader.revision
