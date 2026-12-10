"""Résolution GitLab : MR courante ou branche/tag explicite, aucun repli."""
from dataclasses import dataclass
import hashlib
import json
import re
from urllib.parse import quote, urlsplit

from gitlab_collect import CollectionError, GitLabReader, ReadCode
from gitlab_policy import Kind, Snapshot, Status
from gitlab_store import ConversationKey, Message


def sha(value):
    if not isinstance(value, str) or not re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}", value):
        raise CollectionError(ReadCode.INVALID)
    return value


def ref_name(value):
    if (not isinstance(value, str) or not value or len(value.encode()) > 240
            or value.startswith(("-", "/")) or value.endswith(("/", ".", ".lock"))
            or any(x in value for x in ("..", "@{", "//"))
            or re.search(r"[\s\x00-\x20\x7f~^:?*\[\\]", value)
            or any(p.startswith(".") or p.endswith(".lock") for p in value.split("/"))):
        raise CollectionError(ReadCode.INVALID)
    return value


@dataclass(frozen=True)
class Selection:
    mr: int | None = None
    branch: str | None = None
    tag: str | None = None

    def __post_init__(self):
        if sum(v is not None for v in (self.mr, self.branch, self.tag)) > 1:
            raise CollectionError(ReadCode.INVALID)
        if self.mr is not None and (type(self.mr) is not int or self.mr <= 0):
            raise CollectionError(ReadCode.INVALID)
        for value in (self.branch, self.tag):
            if value is not None:
                ref_name(value)


@dataclass(frozen=True)
class Revision:
    project: int
    selector: Selection
    name: str
    head: str
    refs: tuple[str, str, str] | None
    fetch_ref: str
    clone_url: str
    auth_login: str = "oauth2"

    @property
    def web_url(self):
        return self.clone_url[:-4]

    @property
    def approved_shas(self):
        return tuple(dict.fromkeys(self.refs or (self.head,)))


@dataclass(frozen=True)
class RepositorySnapshot:
    """Une révision de dépôt n'est ni une issue ni une MR fictive."""
    key: ConversationKey
    revision: Revision
    refs = None
    main_notes = ()

    @property
    def payload(self):
        r = self.revision
        return {"schema": 1, "instance": self.key.instance, "project": self.key.project,
                "iid": self.key.iid, "kind": self.key.kind.value, "status": "opened",
                "revision": r.head, "name": r.name, "selection": vars(r.selector),
                "clone_url": r.clone_url}

    @property
    def message(self):
        body = json.dumps(self.payload, sort_keys=True)
        return Message("gitlab:snapshot:" + hashlib.sha256(body.encode()).hexdigest(), "user", body)

    @property
    def digest(self):
        return self.message.source.rsplit(":", 1)[1]

    @property
    def policy_snapshot(self):
        return Snapshot(Kind.REPOSITORY, Status.OPENED, revision=self.revision.head)


class RepositoryGET:
    """GET de la seule cible configurée ; pas d'URL ni de chemin libre venant du modèle."""
    def __init__(self, config, selection, http):
        self.config, self.selection, self.http = config, selection, http

    def get(self, path, params, *, timeout, max_bytes):
        root = f"/projects/{self.config.projects[0]}"
        mr = self.selection.mr
        allowed = path == root
        if mr is not None:
            allowed |= path in (f"{root}/merge_requests/{mr}",
                                f"{root}/merge_requests/{mr}/discussions")
        else:
            allowed |= bool(re.fullmatch(re.escape(root) + r"/repository/(branches|tags)/[^/?#]+", path))
        if not allowed:
            raise CollectionError(ReadCode.FORBIDDEN)
        from urllib.parse import urlencode
        suffix = "?" + urlencode(params) if params else ""
        return self.http.request("GET", self.config.url + "/api/v4" + path + suffix,
                                 {"PRIVATE-TOKEN": self.config.token},
                                 timeout=timeout, max_bytes=max_bytes)


class RevisionReader(GitLabReader):
    """Réutilise double scan, pagination et normalisation des notes de MR."""
    def __init__(self, config, selection, http, limits):
        self.config, self.selection = config, selection
        self.revision = None
        super().__init__(RepositoryGET(config, selection, http), limits)

    def _scan(self, instance, project):
        if project != self.config.projects[0]:
            raise CollectionError(ReadCode.FORBIDDEN)
        root = f"/projects/{project}"
        metadata, _ = self._get(root, {})
        clone = metadata["http_url_to_repo"]
        url = urlsplit(clone)
        relative = clone.removeprefix(self.config.url + "/")
        if (type(metadata["id"]) is not int or metadata["id"] != project
                or not clone.startswith(self.config.url + "/")
                or url.username is not None or url.password is not None or url.query or url.fragment
                or not relative.endswith(".git")
                or any(not re.fullmatch(r"[A-Za-z0-9_-][A-Za-z0-9_.-]*", p)
                       or p in (".", "..") for p in relative.split("/"))):
            raise CollectionError(ReadCode.INVALID)
        selection = self.selection
        if selection.mr is not None:
            resource, _ = self._get(f"{root}/merge_requests/{selection.mr}", {})
            conversation = self._conversation(instance, project, Kind.MR_MAIN, selection.mr, resource)
            refs = conversation.refs
            if refs is None or (resource.get("sha") is not None and resource["sha"] != refs[2]):
                raise CollectionError(ReadCode.CHANGED)
            revision = Revision(project, selection, str(selection.mr), sha(refs[2]),
                                tuple(sha(s) for s in refs),
                                f"refs/merge-requests/{selection.mr}/head", clone)
        else:
            name = ref_name(selection.tag if selection.tag is not None else
                            selection.branch if selection.branch is not None else metadata["default_branch"])
            endpoint = "tags" if selection.tag is not None else "branches"
            item, _ = self._get(root + f"/repository/{endpoint}/" + quote(name, safe=""), {})
            if item["name"] != name:
                raise CollectionError(ReadCode.INVALID)
            head = sha(item["commit"]["id"])
            revision = Revision(project, selection, name, head, None,
                                ("refs/tags/" if endpoint == "tags" else "refs/heads/") + name, clone)
            conversation = RepositorySnapshot(
                ConversationKey(instance, project, Kind.REPOSITORY, 1), revision)
        # L'URL et le sélecteur font partie de la cohérence entre les deux scans.
        if self.revision is not None and self.revision != revision:
            raise CollectionError(ReadCode.CHANGED)
        self.revision = revision
        return (conversation,)

    def current(self, instance):
        self.revision = None
        return self.collect_project(instance, self.config.projects[0])[0]
