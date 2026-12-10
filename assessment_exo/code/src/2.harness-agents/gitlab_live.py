"""Adaptateurs explicites : GitLab GET ciblés et un appel OpenRouter sans outil."""

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import replace
from decimal import Context, Decimal, DecimalException, InvalidOperation, Overflow, ROUND_CEILING
import base64
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import time
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlencode
from urllib.request import Request, build_opener, HTTPRedirectHandler, ProxyHandler

from gitlab_collect import GitLabReader, ReadCode, ReadResponse, CollectionError
from gitlab_config import AgentIdentity, GitLabConfig, ConfigError
from gitlab_context import ContextError, DiffPacket, FileChange
from gitlab_policy import Kind
from gitlab_runtime import ProviderReply, Usage, RunCode, RuntimeErrorClosed, _decode
from gitlab_store import JobStatus, Message


class LiveError(ValueError):
    """Message fermé, ne contient ni réponse distante ni secret."""


class _ResponseObject(dict[str, object]):
    """Objet JSON qui conserve les doublons après décodage des noms."""

    def __init__(self, pairs: list[tuple[str, object]]) -> None:
        super().__init__()
        duplicates: set[str] = set()
        for name, value in pairs:
            if name in self:
                duplicates.add(name)
            self[name] = value
        self.duplicate_keys = frozenset(duplicates)


@contextmanager
def open_private_bytes(path: str | Path, *, dir_fd: int | None = None) -> Iterator[tuple[bytes, int, os.stat_result]]:
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=dir_fd)
    except OSError:
        raise LiveError("Configuration inaccessible.") from None
    with os.fdopen(fd, "rb") as stream:
        try:
            info = os.fstat(stream.fileno())
            if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid()
                    or stat.S_IMODE(info.st_mode) not in (0o400, 0o600)):
                raise LiveError("Configuration privée requise (0600).")
            raw = stream.read(65537)
        except OSError:
            raise LiveError("Configuration inaccessible.") from None
        if len(raw) > 65536:
            raise LiveError("Configuration trop grande.")
        yield raw, stream.fileno(), info


def private_bytes(path, *, dir_fd=None):
    with open_private_bytes(path, dir_fd=dir_fd) as (raw, _, _):
        return raw


def read_env(path):
    """Syntaxe KEY=value, guillemets simples/doubles facultatifs ; aucune expansion."""
    try:
        result = {}
        for line in private_bytes(path).decode("utf-8").splitlines():
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            key, sep, value = line.partition("=")
            key, value = key.strip(), value.strip()
            if not sep or not re.fullmatch(r"[A-Z][A-Z0-9_]*", key) or key in result:
                raise LiveError("Syntaxe de configuration invalide.")
            if value[:1] in ("'", '"'):
                if len(value) < 2 or value[-1] != value[0]:
                    raise LiveError("Guillemets de configuration invalides.")
                value = value[1:-1]
            result[key] = value
        return result
    except UnicodeError:
        raise LiveError("Configuration non UTF-8.") from None


def load_env(path, *, require_mr=True):
    try:
        result = read_env(path)
        required = ("GITLAB_URL", "GITLAB_TOKEN", "GITLAB_PROJECT_ID",
                    "OPENROUTER_API_KEY", "OPENROUTER_MODEL", "OPENROUTER_DEDICATED",
                    "GITLAB_SYNTHETIC")
        missing = [key for key in required if not result.get(key)]
        if require_mr and not result.get("GITLAB_MR_IID"):
            missing.append("GITLAB_MR_IID")
        if missing:
            raise LiveError("Configuration manquante : " + ", ".join(missing))
        if result["OPENROUTER_DEDICATED"] != "1" or result["GITLAB_SYNTHETIC"] != "1":
            raise LiveError("Clé dédiée et données synthétiques doivent être confirmées.")
        project = int(result["GITLAB_PROJECT_ID"])
        iid = int(result["GITLAB_MR_IID"]) if result.get("GITLAB_MR_IID") else None
        if (iid is not None and iid <= 0) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.:/-]{0,127}",
                                      result["OPENROUTER_MODEL"]):
            raise LiveError("Cible ou modèle invalide.")
        config = GitLabConfig(result["GITLAB_URL"].rstrip("/"), (project,),
                              AgentIdentity(result.get("GITLAB_USERNAME", "boldcode_io"),
                                            "support"), result["GITLAB_TOKEN"])
        return result, config, iid
    except (UnicodeError, ConfigError, ValueError) as exc:
        if isinstance(exc, LiveError):
            raise
        raise LiveError("Configuration invalide.") from None


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


class HTTPS:
    """Sans proxy implicite, redirection ou retry ; réception bornée."""
    def __init__(self):
        self.opener = build_opener(ProxyHandler({}), NoRedirect())
        self.calls = 0
        self.bytes = 0
        self.deadline = time.monotonic() + 180

    def request(self, method, url, headers, *, timeout, max_bytes, body=None):
        if not url.startswith("https://") or method not in ("GET", "POST"):
            raise LiveError("Requête refusée.")
        self.calls += 1
        if self.calls > 100 or self.bytes >= 4_000_000 or time.monotonic() >= self.deadline:
            raise LiveError("Plafond réseau atteint.")
        request = Request(url, data=body, headers=headers, method=method)
        try:
            with self.opener.open(request, timeout=min(timeout, 15)) as response:
                chunks, count = [], 0
                end = min(self.deadline, time.monotonic() + timeout)
                while True:
                    if time.monotonic() >= end:
                        raise TimeoutError
                    chunk = response.read1(min(16384, max_bytes + 1 - count))
                    count += len(chunk)
                    self.bytes += len(chunk)
                    if count > max_bytes or self.bytes > 4_000_000:
                        raise LiveError("Réponse distante trop grande.")
                    if not chunk:
                        break
                    chunks.append(chunk)
                return ReadResponse(response.status, b"".join(chunks), dict(response.headers))
        except HTTPError as exc:
            try:
                # Aucun corps non borné ni en-tête d'erreur arbitraire en aval.
                allowed = {"retry-after", "ratelimit-remaining", "ratelimit-reset",
                           "ratelimit-resettime", "x-ratelimit-remaining", "x-ratelimit-reset"}
                headers = {k.lower(): v for k, v in exc.headers.items() if k.lower() in allowed}
                marker = b""
                if (exc.code == 403 and url.startswith("https://api.github.com/")
                        and "retry-after" not in headers and headers.get("x-ratelimit-remaining") != "0"
                        and b"secondary rate limit" in exc.read1(min(max_bytes, 4096)).lower()):
                    marker = b"secondary rate limit"
                return ReadResponse(exc.code, marker, headers)
            finally:
                exc.close()
        except TimeoutError:
            raise
        except URLError as exc:
            if isinstance(exc.reason, TimeoutError):
                raise TimeoutError from None
            raise LiveError("Transport distant indisponible.") from None
        except OSError:
            raise LiveError("Transport distant indisponible.") from None


class GitLabGET:
    simulated = False
    readonly_live = True

    def __init__(self, config, iid, http):
        self.config, self.iid, self.http = config, iid, http
        self.root = f"/projects/{config.projects[0]}"

    def get(self, path, params, *, timeout, max_bytes):
        mr = re.escape(self.root + f"/merge_requests/{self.iid}")
        files = re.escape(self.root + "/repository/files/") + r"[^/?#]+"
        if not re.fullmatch(mr + r"(?:/discussions|/versions(?:/[1-9][0-9]*)?)?"
                            + "|" + files, path):
            raise CollectionError(ReadCode.FORBIDDEN)
        url = self.config.url + "/api/v4" + path
        if params:
            url += "?" + urlencode(params)
        return self.http.request("GET", url, {"PRIVATE-TOKEN": self.config.token},
                                 timeout=timeout, max_bytes=max_bytes)


class TargetReader(GitLabReader):
    """Même double scan/normalisation, restreints à la MR explicitement autorisée."""
    def _scan(self, instance, project):
        if project != self.transport.config.projects[0]:
            raise CollectionError(ReadCode.FORBIDDEN)
        iid = self.transport.iid
        resource, _ = self._get(f"/projects/{project}/merge_requests/{iid}", {})
        return (self._conversation(instance, project, Kind.MR_MAIN, iid, resource),)


class GitLabSource:
    simulated = False
    readonly_live = True
    profile = "gitlab-readonly-v1"

    def __init__(self, transport, limits, instance):
        self.transport, self.limits, self.instance = transport, limits, instance

    def reader(self, timeout, max_bytes, cancelled):
        limits = replace(self.limits, max_response_bytes=min(max_bytes, self.limits.max_response_bytes))
        reader = TargetReader(self.transport, limits, cancelled=cancelled)
        reader._deadline = time.monotonic() + timeout
        return reader

    def current(self, key, *, timeout, max_bytes, cancelled):
        if (key.instance != self.instance or key.project != self.transport.config.projects[0]
                or key.kind is not Kind.MR_MAIN or key.iid != self.transport.iid):
            raise ContextError("capability")
        reader = self.reader(timeout, max_bytes, cancelled)
        first = reader._scan(key.instance, key.project)[0]
        second = reader._scan(key.instance, key.project)[0]
        if first.digest != second.digest:
            raise ContextError("obsolete")
        return second

    def diff(self, request, *, timeout, max_bytes, cancelled):
        self.current(request.key, timeout=timeout, max_bytes=max_bytes, cancelled=cancelled)
        reader = self.reader(timeout, max_bytes, cancelled)
        base = f"/projects/{request.key.project}/merge_requests/{request.key.iid}/versions"
        versions = reader._pages(base, {})
        matches = [v for v in versions if tuple(v.get(k) for k in (
            "base_commit_sha", "start_commit_sha", "head_commit_sha")) == request.refs]
        if not matches:
            raise ContextError("obsolete")
        version, _ = reader._get(base + "/" + str(matches[0]["id"]), {})
        if tuple(version.get(k) for k in (
                "base_commit_sha", "start_commit_sha", "head_commit_sha")) != request.refs:
            raise ContextError("obsolete")
        rows = version.get("diffs", [])
        if (version.get("state") != "collected" or not isinstance(rows, list)
                or not rows or len(rows) > 8 or int(version.get("real_size", -1)) != len(rows)):
            raise ContextError("incomplete")
        files, seen = [], set()
        for row in rows:
            old, new = row["old_path"], row["new_path"]
            if (old, new) in seen or any(row.get(k) for k in ("collapsed", "too_large")):
                raise ContextError("incomplete")
            seen.add((old, new))
            # Valide les chemins avant toute lecture ; jamais .env ou configuration.
            FileChange(old, new, None, None)
            blobs = []
            for path, sha, absent in ((old, request.refs[0], row["new_file"]),
                                      (new, request.refs[2], row["deleted_file"])):
                if type(absent) is not bool:
                    raise ContextError("invalid")
                if absent:
                    blobs.append(None)
                    continue
                data, _ = reader._get(f"/projects/{request.key.project}/repository/files/"
                                      + quote(path, safe=""), {"ref": sha})
                if data.get("encoding") != "base64" or data.get("file_path") != path:
                    raise ContextError("incomplete")
                raw = base64.b64decode(data["content"], validate=True)
                if len(raw) > 8192 or b"\x00" in raw:
                    raise ContextError("incomplete")
                blobs.append(raw.decode("utf-8"))
            files.append(FileChange(None if row["new_file"] else old,
                                    None if row["deleted_file"] else new, *blobs,
                                    row["a_mode"], row["b_mode"]))
        return DiffPacket(request, version["id"], len(files), "collected", tuple(files), True)


def money(value: object) -> Decimal:
    try:
        if isinstance(value, bool) or not isinstance(value, (Decimal, str, int)):
            raise ValueError
        amount = Decimal(value)
        if not amount.is_finite() or amount < 0:
            raise ValueError
        return amount
    except (InvalidOperation, ValueError):
        raise LiveError("Tarif ou coût absent/invalide.") from None


class InferenceBudget:
    """Réservations cumulées dans le TOML verrouillé ; aucun remboursement.

    Un work de suivi contient une seule conversation (Store max_conversations=1).
    La session lie sa clé, son modèle et son plafond avant le premier traitement.
    """

    def __init__(self, store, conversation, key, model, ceiling):
        self.store, self.conversation = store, conversation
        self.ceiling = money(ceiling)
        if not 0 < self.ceiling <= 1:
            raise LiveError("Plafond cumulé requis, entre 0 et 1 USD.")
        profile = {"schema": 1, "model": model, "ceiling_usd": str(self.ceiling.normalize()),
                   "key_sha256": hashlib.sha256(key.encode()).hexdigest()}
        record = store.load(conversation)
        session = [m for m in record.messages if m.source == "live:session"]
        if not session:
            if record.jobs or record.messages:
                raise LiveError("Ancien état sans budget lié ; migration manuelle requise.")
            store.append_message(conversation, Message(
                "live:session", "tool", json.dumps(profile, sort_keys=True)))
        else:
            try:
                same_profile = len(session) == 1 and json.loads(session[0].body) == profile
            except ValueError:
                same_profile = False
            if not same_profile:
                raise LiveError("Clé, modèle ou plafond modifié ; aucun reset de budget.")
        self.reserved()  # Refus des journaux incohérents avant le moindre réseau.

    def reserved(self):
        total = Decimal(0)
        reservations = {}
        record = self.store.load(self.conversation)
        for message in record.messages:
            if message.source.startswith("live:reservation:"):
                reservation_id = message.source.removeprefix("live:reservation:")
                job_id = reservation_id.split(":")[0]
                if reservation_id in reservations or not any(j.id == job_id for j in record.jobs):
                    raise LiveError("Réservation financière incohérente.")
                try:
                    amount = money(json.loads(message.body)["reserved_usd"])
                except (ValueError, KeyError, TypeError):
                    raise LiveError("Journal de réservation invalide.") from None
                reservations[reservation_id] = amount
                total += amount
        receipts = set()
        for message in record.messages:
            if message.source.startswith("live:inference:"):
                job_id = message.source.removeprefix("live:inference:")
                try:
                    report = json.loads(message.body)
                    cost = None if report["cost"] is None else money(report["cost"])
                except (ValueError, KeyError, TypeError):
                    raise LiveError("Journal de coût invalide.") from None
                if (job_id in receipts or job_id not in reservations
                        or (cost is not None and cost > reservations[job_id])):
                    raise LiveError("Coût incohérent ; revue financière requise.")
                receipts.add(job_id)
        if total > self.ceiling:
            raise LiveError("Réservations supérieures au plafond ; revue requise.")
        return total

    def reserve(self, job_id, report, *, turn=None):
        total = self.reserved()
        amount = money(report["reserved_usd"])
        reservation_id = job_id if turn is None else f"{job_id}:{turn}"
        source = "live:reservation:" + reservation_id
        record = self.store.load(self.conversation)
        job = next((j for j in record.jobs if j.id == job_id), None)
        if (job is None or job.status is not JobStatus.RUNNING
                or job.turns != (1 if turn is None else turn)
                or (turn is None and job.commands)):
            raise LiveError("Réservation hors du traitement live actif.")
        if any(m.source == source for m in record.messages):
            raise LiveError("Appel déjà réservé ; aucun rejeu.")
        if sum(m.source.startswith("live:reservation:") for m in record.messages) >= 64:
            raise RuntimeErrorClosed(RunCode.BUDGET)
        if total + amount > self.ceiling:
            raise RuntimeErrorClosed(RunCode.BUDGET)
        self.store.append_message(self.conversation, Message(
            source, "tool", json.dumps(report, sort_keys=True)))

    def receipt(self, job_id, report, *, turn=None):
        reservation_id = job_id if turn is None else f"{job_id}:{turn}"
        self.store.record_input(self.conversation, Message(
            "live:inference:" + reservation_id, "tool", json.dumps(report, sort_keys=True)))


class OpenRouter:
    simulated = False
    readonly_live = True
    name = "openrouter"
    origin = "https://openrouter.ai/api/v1"

    def __init__(self, key, model, http, reservation, *, budget=None, job_id=None, read_tools=False,
                 before_post: Callable[[int], None] | None = None,
                 after_cost: Callable[[], object] | None = None):
        self.key, self.model, self.http = key, model, http
        self.reservation = Path(reservation)
        self.budget, self.job_id = budget, job_id
        self.called = False
        self.read_tools = read_tools
        self.before_post = before_post
        self.after_cost = after_cost
        self.turn = 0
        self.report = {"simulated": False, "model": model, "cost": None}

    def api(self, path, *, body=None, timeout=15, max_bytes=1_000_000):
        response = self._request(path, body=body, timeout=timeout, max_bytes=max_bytes)
        return self._decode_response(response, track_duplicates=path in ("/key", "/models"))

    def _request(self, path, *, body, timeout, max_bytes) -> ReadResponse:
        return self.http.request("GET" if body is None else "POST", self.origin + path,
            {"Authorization": "Bearer " + self.key, "Content-Type": "application/json"},
            body=None if body is None else json.dumps(body, ensure_ascii=False).encode(),
            timeout=timeout, max_bytes=max_bytes)

    @staticmethod
    def _decode_response(response: ReadResponse, *, track_duplicates: bool = False):
        if response.status != 200:
            raise LiveError("OpenRouter refuse la requête.")
        try:
            # Le lexème JSON décimal ne doit jamais transiter par un float.
            return json.loads(response.body, parse_float=Decimal,
                              object_pairs_hook=_ResponseObject if track_duplicates else None)
        except (ValueError, InvalidOperation):
            raise LiveError("Enveloppe OpenRouter invalide.") from None

    def reserve(self, messages, max_tokens):
        # Tous les termes financiers sont non négatifs. Arrondir chaque
        # opération vers +inf conserve une borne supérieure, quel que soit
        # le contexte décimal de l'appelant.
        upper = Context(prec=64, rounding=ROUND_CEILING, traps=[InvalidOperation, Overflow])
        key_response = self.api("/key")
        if not isinstance(key_response, _ResponseObject):
            raise LiveError("Données financières OpenRouter invalides.")
        info = key_response.get("data")
        if ("data" in key_response.duplicate_keys
                or (isinstance(info, _ResponseObject)
                    and info.duplicate_keys & {"limit", "limit_remaining", "usage", "limit_reset"})):
            raise LiveError("Données financières OpenRouter ambiguës ; aucune réservation.")
        if not isinstance(info, _ResponseObject):
            raise LiveError("Données financières OpenRouter invalides.")
        limit, remaining = money(info.get("limit")), money(info.get("limit_remaining"))
        used = money(info.get("usage"))
        reserved = self.budget.reserved() if self.budget is not None else Decimal(0)
        if (not 0 < limit <= 1 or "limit_reset" not in info or info["limit_reset"] is not None
                or remaining > limit or used > reserved or upper.add(remaining, used) > limit
                or (reserved == 0 and (used != 0 or remaining != limit))):
            raise LiveError("Clé dédiée sans reset, usage lié et plafond de 1 USD requis.")
        pricing_error = "Tarification OpenRouter ambiguë ; aucune réservation."
        catalogue = self.api("/models")
        if not isinstance(catalogue, _ResponseObject) or not isinstance(catalogue.get("data"), list):
            raise LiveError("Catalogue OpenRouter invalide.")
        if "data" in catalogue.duplicate_keys:
            raise LiveError(pricing_error)
        models = catalogue["data"]
        model = None
        for item in models:
            if not isinstance(item, _ResponseObject):
                raise LiveError("Catalogue OpenRouter invalide.")
            if "id" in item.duplicate_keys:
                raise LiveError(pricing_error)
            if item.get("id") == self.model:
                if model is not None:
                    raise LiveError(pricing_error)
                model = item
        if model is None:
            raise LiveError("Modèle explicite indisponible.")
        pricing = model.get("pricing")
        if not isinstance(pricing, _ResponseObject):
            raise LiveError("Tarification OpenRouter invalide.")
        if model.duplicate_keys & {"pricing", "context_length"} or pricing.duplicate_keys:
            raise LiveError(pricing_error)
        if any(money(v) != 0 for k, v in pricing.items() if k not in ("prompt", "completion")):
            raise LiveError("Tarification supplémentaire non prise en charge.")
        # Borne conservatrice : octets UTF-8 + enveloppe, doublés, sortie maximale.
        input_bound = 2 * (len(json.dumps(messages, ensure_ascii=False).encode()) + 4096)
        try:
            input_cost = upper.multiply(input_bound, money(pricing.get("prompt")))
            output_cost = upper.multiply(max_tokens, money(pricing.get("completion")))
            worst = upper.multiply(upper.add(input_cost, output_cost), Decimal("1.25"))
        except DecimalException:
            raise LiveError("Tarification hors bornes ; aucune réservation.") from None
        if worst > min(Decimal("0.80"), remaining):
            raise LiveError("Coût maximal réservé supérieur au plafond.")
        if input_bound + max_tokens > int(model.get("context_length", 0)):
            raise LiveError("Fenêtre modèle insuffisante pour la borne.")
        self.report.update(reserved_usd=str(worst), max_tokens=max_tokens,
                           input_token_bound=input_bound, status="reserved")
        if self.budget is not None:
            self.budget.reserve(self.job_id, self.report, turn=self.turn if self.read_tools else None)
            return
        # Le fichier survit aux erreurs/timeouts. Aucun remboursement ou rejeu implicite.
        try:
            fd = os.open(self.reservation, os.O_WRONLY | os.O_CREAT | os.O_EXCL
                         | os.O_NOFOLLOW, 0o600)
            with os.fdopen(fd, "w") as stream:
                json.dump(self.report, stream)
                stream.flush()
                os.fsync(stream.fileno())
            parent = os.open(self.reservation.parent, os.O_RDONLY | os.O_DIRECTORY)
            try:
                os.fsync(parent)
            finally:
                os.close(parent)
        except OSError:
            raise LiveError("Réservation existante ou impossible ; aucun nouvel appel.") from None

    def generate(self, request, *, timeout, max_bytes, cancelled):
        allowed = ("list_files", "search", "read_lines", "compare")
        if ((not self.read_tools and (self.called or request.tools or request.transcript))
                or (self.read_tools and (request.tools != allowed or self.budget is None))):
            raise RuntimeErrorClosed(RunCode.CAPABILITY)
        self.turn += 1
        self.report = {"simulated": False, "model": self.model, "cost": None}
        messages = [{"role": "system", "content": request.prompt.text +
                      "\nResponse language: " + request.language},
                     {"role": "user", "content": request.context}]
        if request.transcript:
            messages.append({"role": "user", "content": json.dumps(
                {"untrusted_tool_history": [
                    {"source": m.source, "role": m.role, "body": m.body}
                    for m in request.transcript]}, ensure_ascii=False)})
        if cancelled():
            raise RuntimeErrorClosed(RunCode.CANCELLED)
        self.reserve(messages, 2048)
        if cancelled():
            raise RuntimeErrorClosed(RunCode.CANCELLED)
        if self.before_post is not None:
            self.before_post(self.turn)
        self.called = True
        try:
            response = self._request("/chat/completions", timeout=timeout, max_bytes=max_bytes + 8192,
                body={"model": self.model, "messages": messages, "max_tokens": 2048,
                      "stream": False, "temperature": 0, "response_format": {"type": "json_object"},
                      "provider": {"allow_fallbacks": False}})
            try:
                data = self._decode_response(response, track_duplicates=True)
                if not isinstance(data, _ResponseObject):
                    raise LiveError("Enveloppe OpenRouter invalide.")
            except LiveError:
                if self.after_cost is not None:
                    self.after_cost()  # Réponse reçue, mais aucun coût exploitable.
                raise
            usage = data.get("usage", {})
            if ("usage" in data.duplicate_keys
                    or isinstance(usage, _ResponseObject) and "cost" in usage.duplicate_keys):
                self.report["declared_cost_invalid"] = True
                raise LiveError("Coût OpenRouter ambigu.")
            raw_cost = usage.get("cost") if isinstance(usage, dict) else None
            # Le reçu survit au rejet de la réponse, y compris hors délai.
            if raw_cost is not None:
                try:
                    cost = money(raw_cost)
                except LiveError:
                    # Ne transmettre ni la valeur brute ni un faux coût inconnu.
                    self.report["declared_cost_invalid"] = True
                    raise
                self.report["cost"] = str(cost)
                if cost > money(self.report["reserved_usd"]):
                    raise LiveError("Coût rapporté supérieur à la réservation ; arrêt.")
            if self.after_cost is not None:
                self.after_cost()
            choice = data["choices"][0]
            reason = choice.get("finish_reason")
            self.report.update(finish_reason=reason if isinstance(reason, str) else None,
                               status="received")
            generation_id = data.get("id")
            if (not isinstance(generation_id, str)
                    or not re.fullmatch(r"[A-Za-z0-9_-]{1,160}", generation_id)):
                raise RuntimeErrorClosed(RunCode.INVALID)
            self.report["generation_id"] = generation_id
            # Ne conserver que les compteurs attendus, pas un objet fournisseur libre.
            reported_usage = Usage(usage["prompt_tokens"], usage["completion_tokens"])
            self.report["usage"] = {"prompt_tokens": reported_usage.input_tokens,
                                    "completion_tokens": reported_usage.output_tokens}
            if raw_cost is None:
                raise LiveError("Coût du fournisseur absent.")
            if data.get("model") != self.model:
                raise RuntimeErrorClosed(RunCode.INVALID)
            message = choice["message"]
            if reason == "length":
                raise RuntimeErrorClosed(RunCode.OUTPUT)
            if message.get("refusal") or reason == "content_filter":
                payload = {"type": "refusal", "reason": "Refus du fournisseur."}
            elif reason != "stop" or message.get("tool_calls"):
                raise RuntimeErrorClosed(RunCode.INVALID)
            else:
                # Le validateur du runtime reste l'autorité sur le contrat des sections.
                try:
                    if not isinstance(message.get("content"), str):
                        raise RuntimeErrorClosed(RunCode.INVALID)
                    content = (_decode(message["content"].encode()) if self.read_tools
                               else json.loads(message["content"]))
                    payload = content if self.read_tools else {"type": "final", "result": content}
                except (ValueError, TypeError):
                    raise RuntimeErrorClosed(RunCode.INVALID) from None
            return ProviderReply(self.model, json.dumps(payload, ensure_ascii=False).encode(), reported_usage)
        except RuntimeErrorClosed:
            raise
        except (KeyError, TypeError, ValueError, LiveError):
            raise RuntimeErrorClosed(RunCode.PROVIDER) from None
        finally:
            # Reçu durable, même en cas d'erreur ; coût inconnu != gratuit.
            if self.budget is not None:
                self.budget.receipt(self.job_id, self.report,
                                    turn=self.turn if self.read_tools else None)
            else:
                fd = os.open(self.reservation, os.O_WRONLY | os.O_TRUNC | os.O_NOFOLLOW)
                with os.fdopen(fd, "w") as stream:
                    json.dump(self.report, stream)
                    stream.flush()
                    os.fsync(stream.fileno())
