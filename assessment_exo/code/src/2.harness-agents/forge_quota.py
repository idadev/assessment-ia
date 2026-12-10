"""Quota des lectures de forge, isolé du fournisseur d'inférence."""
from dataclasses import dataclass
from email.utils import parsedate_to_datetime
import logging
import math
import random
import re
import time
from urllib.parse import urlsplit

from gitlab_collect import CollectionError, ReadCode, ReadResponse


_LOG = logging.getLogger(__name__)


def _seconds(value):
    return int(value) if re.fullmatch(r"[0-9]{1,12}", value) else None


def _date(value):
    try:
        date = parsedate_to_datetime(value)
        if date.utcoffset() is not None:
            return date.timestamp()
    except (ValueError, TypeError, OverflowError, OSError):
        pass
    return None


def retry_delay(response, now, *, github=False):
    """None signifie absence de limitation ; 0 signifie quota sans délai fiable."""
    headers = {k.lower(): v.strip() for k, v in response.headers.items()
               if isinstance(k, str) and isinstance(v, str)}
    retry = headers.get("retry-after", "")
    delay = _seconds(retry)
    if delay is None and (timestamp := _date(retry)) is not None:
        delay = timestamp - now
    github_exhausted = headers.get("x-ratelimit-remaining") == "0"
    if response.status != 429 and not (
        github and response.status == 403 and (
            github_exhausted or delay is not None
            or b"secondary rate limit" in response.body.lower()
        )
    ):
        return None
    if github:
        reset = _seconds(headers.get("x-ratelimit-reset", "")) if github_exhausted else None
    else:
        reset = _seconds(headers.get("ratelimit-reset", ""))
        if reset is None:
            reset = _date(headers.get("ratelimit-resettime", ""))
    return max(0, delay or 0, reset - now if reset is not None else 0)


class ForgeReads:
    """Un quota partagé ou local à un projet, sans attente dans chaque appel."""

    def __init__(self, http, store, clock, initial, maximum, *, github=False):
        self.http, self.store, self.clock = http, store, clock
        self.initial, self.maximum, self.github = initial, maximum, github
        now = time.time()
        self.deadlines = {project: clock() + max(0, until - now)
                          for project, until in store.forge_pauses().items()}
        self.capped_delay = {}
        self.throttled = set()
        self.phase = "inventory"
        self.counts = {}

    def blocked_until(self, project):
        return max(self.deadlines.get(0, 0), self.deadlines.get(project, 0))

    def next_cycle(self, projects):
        return min(self.blocked_until(project) for project in projects)

    def for_project(self, project):
        return _ProjectReads(self, project)

    def request(self, project, method, url, headers, *, timeout, max_bytes):
        if method != "GET":
            raise CollectionError(ReadCode.FORBIDDEN)
        if self.clock() < self.blocked_until(project):
            raise CollectionError(ReadCode.RATE_LIMIT)
        path = urlsplit(url).path.rsplit("/", 1)[-1]
        category = {"issues": "issues", "merge_requests": "reviews", "pulls": "reviews",
                    "discussions": "threads", "comments": "threads"}.get(path, "detail")
        key = f"{self.phase}:{category}"
        self.counts[key] = self.counts.get(key, 0) + 1
        response = self.http.request(method, url, headers, timeout=timeout, max_bytes=max_bytes)
        if (not isinstance(response, ReadResponse) or not isinstance(response.headers, dict)
                or not isinstance(response.body, bytes)):
            return response  # L'adaptateur rejette les réponses mal formées.
        now = time.time()
        server = retry_delay(response, now, github=self.github)
        if server is None:
            return response
        # GitHub limite l'installation/identité. Un 429 GitLab opaque peut
        # relever d'une limite propre à une ressource ; ne pas affamer les autres.
        shared = self.github or any(k.lower() == "ratelimit-remaining" and v.strip() == "0"
                                    for k, v in response.headers.items()
                                    if isinstance(k, str) and isinstance(v, str))
        scope = 0 if shared else project
        capped = min(self.maximum, self.capped_delay.get(scope, 0) * 2 or self.initial)
        self.capped_delay[scope] = capped
        local = max(60, capped) if self.github and not server else capped
        jitter = random.uniform(.75, 1) if not self.github or server else 1
        delay = max(server, local * jitter)
        until = math.ceil(now + delay)
        self.deadlines[scope] = self.clock() + delay
        self.throttled.add(scope)
        self.store.defer_forge_until(scope, until)
        _LOG.warning("Limite de lecture forge (%s, portee %s, HTTP %d) : reprise à partir de %d (epoch UTC).",
                     key, "partagée" if shared else "projet", response.status, until)
        raise CollectionError(ReadCode.RATE_LIMIT)


@dataclass(frozen=True)
class _ProjectReads:
    forge: ForgeReads
    project: int

    def request(self, method, url, headers, *, timeout, max_bytes):
        return self.forge.request(self.project, method, url, headers, timeout=timeout, max_bytes=max_bytes)
