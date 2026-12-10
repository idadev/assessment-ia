"""Fixtures du daemon : HTTP en mémoire et Git contrôleur sur dépôt synthétique."""

from contextlib import closing
from dataclasses import replace
from decimal import Decimal, localcontext
import hashlib
import json
import os
from pathlib import Path
import re
import sqlite3
import subprocess
from typing import NamedTuple
from unittest.mock import patch
from urllib.parse import parse_qs, unquote, urlsplit

from support_e3 import APP
from gitlab_collect import ReadResponse
from gitlab_policy import Action, Kind
from gitlab_prompts import load_issue_reply_prompt, load_prompt
from gitlab_queue import DB_NAME
from gitlab_store import ConversationKey
from test_gitlab_poll import CONFIG, LIMITS, OfflineGitLab, discussion, note


MODEL = "test/model"
CRITERION = "Un impact de 10 doit rester prioritaire."
INSTANCE = hashlib.sha256(CONFIG.url.encode()).hexdigest()


def key(project=1, kind=Kind.ISSUE, iid=42):
    return ConversationKey(INSTANCE, project, kind, iid)


def scope_registry(root):
    """Isole le registre et suppose l'autorisation pour tester la file elle-même."""
    return patch.multiple("gitlab_queue",
                          _scope_registry_root=lambda: root / ".scope-registry",
                          _require_novelty=lambda _: None)


def settings(root, *, projects=(1,), ceiling="1", **changes):
    # Import retardé : les autres suites peuvent réutiliser les fixtures HTTP
    # sans importer le daemon ni lire une configuration locale.
    from gitlab_daemon_config import DaemonConfig
    values = dict(
        gitlab=replace(CONFIG, projects=projects), api_key="FAKE_OPENROUTER_TOKEN",
        model=MODEL, ceiling=ceiling, language="fr", criteria=(CRITERION,),
        data_dir=root / "data", checkout_dir=root / "checkouts",
        output_dir=root / "reports", interval_seconds=30,
        backoff_initial=2, backoff_max=6, read_limits=LIMITS,
    )
    values.update(changes)
    config = DaemonConfig(**values)
    config.output_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
    return config


def write_config(path, *, projects=(1,)):
    """Seulement quatre tables, identifiants fictifs et chemins relatifs privés."""
    (path.parent / "reports").mkdir(mode=0o700, exist_ok=True)
    path.write_text(
        '[gitlab]\nurl = "https://gitlab.example"\n'
        'token = "FAKE_PRIVATE_TOKEN"\n'
        f"projects = {json.dumps(list(projects))}\n\n"
        '[agent]\nusername = "support_bot"\nname = "support"\n\n'
        '[llm]\napi_key = "FAKE_OPENROUTER_TOKEN"\nmodel = "test/model"\n'
        'budget_usd = "1"\nlanguage = "fr"\n'
        f"criteria = [{json.dumps(CRITERION, ensure_ascii=False)}]\n"
        'dedicated = true\nsynthetic = true\n\n'
        '[service]\ndata_dir = "data"\ncheckout_dir = "checkouts"\n'
        'output_dir = "reports"\ninterval_seconds = 30\n'
        'backoff_initial = 2\nbackoff_max = 6\n',
        encoding="utf-8",
    )
    path.chmod(0o600)
    return path


class Clock:
    def __init__(self):
        self.value = 0.0
        self.stopped = False
        self.waits = []
        self.on_wait = None

    def __call__(self):
        return self.value

    def wait(self, seconds, *, cancelled):
        if seconds < 0:
            raise AssertionError("Attente négative")
        self.waits.append(seconds)
        if self.on_wait is not None:
            self.on_wait()
        if not cancelled():
            self.value += seconds


def issue_final(action=Action.ANALYZE):
    return {
        "status": "complete",
        "sections": {name: "Analyse synthétique, aucun code ni test exécuté."
                     for name in load_prompt(action).sections},
    }


def review_final(findings=(), *, status="complete"):
    return {
        "type": "final",
        "result": {
            "status": status, "summary": "Analyse statique synthétique.",
            "findings": list(findings),
            "coverage": "Extraits fournis seulement, aucun test exécuté.",
        },
    }


def read_lines(path="rules.py", start=1, end=2):
    return {"type": "tool", "name": "read_lines",
            "arguments": {"path": path, "start": start, "end": end}}


class DaemonHTTP:
    """Refuse toute origine inattendue et toute écriture GitLab, même simulée.

    Les hooks s'exécutent avant la réponse : ils peuvent altérer les ressources,
    inspecter le journal financier durable ou provoquer une panne sans socket.
    """

    def __init__(self):
        self.gitlab = OfflineGitLab()
        self.calls = []
        self.script = []
        self.get_hook = None
        self.post_hook = None
        self.remote_writes = []
        self.info = {"limit": 1, "limit_remaining": 1, "usage": 0, "limit_reset": None}
        self.pricing = {"prompt": "0.0000001", "completion": "0.0000002"}
        self.cost = "0.0001"
        self.base, self.head = "b" * 40, "a" * 40

    def add(self, *, project=1, iid=42, kind="issues", state="opened", notes=None):
        if notes is None:
            notes = [discussion(note(1, f"Question projet {project} {kind} {iid}.",
                                     project=project))]
        self.gitlab.add(project=project, iid=iid, kind=kind, state=state, notes=notes)
        resource = self.gitlab.resources[project, kind, iid]
        resource["id"] = project * 100_000 + iid
        resource["title"] = f"Synthetic {project}/{kind}/{iid}"
        if kind == "merge_requests":
            resource.update(
                sha=self.head, source_branch="review/change", target_branch="integration",
                diff_refs={"base_sha": self.base, "start_sha": self.base, "head_sha": self.head},
            )
        return resource

    def new_note(self, project=1, kind="issues", iid=42, number=2, body="Nouvelle question."):
        self.gitlab.discussions[project, kind, iid].append(
            discussion(note(number, body, project=project)))

    @property
    def posts(self):
        return [call for call in self.calls if call[0] == "POST"]

    @property
    def requests(self):
        return [json.loads(call[2]) for call in self.posts]

    @property
    def messages(self):
        return [request["messages"] for request in self.requests]

    def _completion(self, request):
        if self.script:
            value = self.script.pop(0)
            if isinstance(value, BaseException):
                raise value
            return value
        system = request["messages"][0]["content"]
        if system.startswith(load_issue_reply_prompt().text):
            return issue_final(Action.REPLY)
        for action in (Action.ANALYZE, Action.REPLY, Action.AUDIT):
            if system.startswith(load_prompt(action).text):
                return issue_final(action)
        # Le prompt de checkout emploie le contrat type/final plutôt que sections.
        from gitlab_review import load_review_prompt
        for action in (Action.AUDIT, Action.REPLY):
            if system.startswith(load_review_prompt(action).text):
                return review_final()
        raise AssertionError("Prompt non prévu par la fixture")

    @staticmethod
    def response(data, status=200, headers=None):
        return ReadResponse(status, json.dumps(data).encode(), headers or {})

    def request(self, method, url, headers, *, timeout, max_bytes, body=None):
        self.calls.append((method, url, body))
        if timeout <= 0 or max_bytes <= 0:
            raise AssertionError("Bornes HTTP requises")
        parsed = urlsplit(url)
        if parsed.scheme != "https":
            raise AssertionError("Origine non HTTPS")
        if parsed.netloc == "openrouter.ai":
            if method == "GET" and parsed.path == "/api/v1/key":
                return self.response({"data": self.info})
            if method == "GET" and parsed.path == "/api/v1/models":
                return self.response({"data": [{
                    "id": MODEL, "pricing": self.pricing, "context_length": 200_000,
                }]})
            if method != "POST" or parsed.path != "/api/v1/chat/completions":
                raise AssertionError("Route OpenRouter inattendue")
            request = json.loads(body)
            if self.post_hook is not None:
                response = self.post_hook(request, len(self.posts))
                if response is not None:
                    return response
            completion = self._completion(request)
            return self.response({
                "id": f"generation-synthetic-{len(self.posts)}", "model": MODEL,
                "usage": {"cost": self.cost, "prompt_tokens": 20, "completion_tokens": 30},
                "choices": [{"finish_reason": "stop",
                             "message": {"content": json.dumps(completion)}}],
            })
        if parsed.netloc != "gitlab.example" or not parsed.path.startswith("/api/v4/"):
            raise AssertionError("Origine hors fixture")
        if method != "GET":
            self.remote_writes.append((method, url, body))
            raise AssertionError("Écriture GitLab interdite")
        path = unquote(parsed.path.removeprefix("/api/v4"))
        params = {name: int(values[0]) if name in ("page", "per_page") else values[0]
                  for name, values in parse_qs(parsed.query).items()}
        if self.get_hook is not None:
            response = self.get_hook(path, params, len(self.calls))
            if response is not None:
                return response
        match = re.fullmatch(r"/projects/([1-9][0-9]*)", path)
        if match:
            project = int(match[1])
            return self.response({
                "id": project, "default_branch": "integration",
                "http_url_to_repo": f"https://gitlab.example/group/project-{project}.git",
                "web_url": f"https://gitlab.example/group/project-{project}",
            })
        return self.gitlab.get(path, params, timeout=timeout, max_bytes=max_bytes)


def git(path, *args):
    """Git contrôleur uniquement ; ni hooks, configuration globale, ni programme du dépôt."""
    env = {"PATH": os.defpath, "HOME": str(path), "LC_ALL": "C",
           "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": os.devnull}
    return subprocess.run(
        ["git", "-c", "core.hooksPath=/dev/null", *args], cwd=path, env=env,
        check=True, capture_output=True, timeout=10,
    ).stdout.decode().strip()


class SyntheticRepository:
    def __init__(self, root):
        self.path = root / "upstream-synthetic"
        self.path.mkdir()
        self.fetches = []
        git(self.path, "init", "-b", "integration")
        git(self.path, "config", "user.email", "synthetic@example.invalid")
        git(self.path, "config", "user.name", "Synthetic daemon fixture")
        (self.path / "rules.py").write_text(
            "def priority(impact):\n    return 1 if impact >= 10 else 2\n")
        (self.path / "DO_NOT_EXECUTE.py").write_text(
            "raise RuntimeError('The audited repository must never be executed')\n")
        (self.path / ".env").write_text("FICTITIOUS_SECRET=DO_NOT_SEND_THIS\n")
        git(self.path, "add", ".")
        git(self.path, "commit", "-m", "Synthetic baseline")
        self.base = git(self.path, "rev-parse", "HEAD")
        git(self.path, "switch", "-c", "review/change")
        (self.path / "rules.py").write_text(
            "def priority(impact):\n    return 1 if impact > 10 else 2\n")
        git(self.path, "commit", "-am", "Synthetic boundary change")
        self.head = git(self.path, "rev-parse", "HEAD")

    def attach(self, http):
        http.base, http.head = self.base, self.head

    def fetch(self, checkout, ref, expected):
        self.fetches.append((checkout.path, ref, expected))
        checkout.git("-c", "protocol.file.allow=always", "fetch", "--no-tags",
                     "--no-recurse-submodules", "--depth=1", self.path.as_uri(), expected)
        if checkout.git("rev-parse", "FETCH_HEAD^{commit}").decode().strip() != expected:
            raise AssertionError("Révision synthétique incorrecte")

    def finding(self):
        return {
            "criterion": "C1", "path": "rules.py", "sha": self.head, "start": 2, "end": 2,
            "quote": "    return 1 if impact > 10 else 2",
            "impact": "Le seuil 10 ne reste plus prioritaire.",
            "check": "Proposer un cas de frontière sans l'exécuter.",
        }


def read_database(root):
    """Connexion indépendante sur l'état commité, sans création ni verrou du daemon."""
    return closing(sqlite3.connect(f"{(root / DB_NAME).as_uri()}?mode=ro",
                                   uri=True, timeout=0))


def ledger_state(root):
    with read_database(root) as db:
        db.execute("BEGIN")
        return (
            db.execute("SELECT id, body FROM budget_profile ORDER BY id").fetchall(),
            db.execute("SELECT * FROM budget_reservations ORDER BY seq").fetchall(),
            db.execute("SELECT * FROM budget_receipts ORDER BY job_id, turn").fetchall(),
        )


class Reservation(NamedTuple):
    job_id: str
    turn: int
    project: int
    amount: Decimal
    report_json: str


def reservations(root):
    with read_database(root) as db:
        return [Reservation(job_id, turn, project, Decimal(amount), report)
                for job_id, turn, project, amount, report in db.execute("""
                    SELECT r.job_id, r.turn, c.project, r.reserved_usd, r.report_json
                    FROM budget_reservations r JOIN jobs j ON j.id = r.job_id
                    JOIN conversations c ON c.id = j.conversation
                    ORDER BY r.seq
                """)]


def reserved_total(root):
    with localcontext() as context:
        context.prec = 140
        return sum((entry.amount for entry in reservations(root)), Decimal(0))
