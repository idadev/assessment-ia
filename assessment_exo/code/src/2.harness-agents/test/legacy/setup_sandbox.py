"""Peuplement historique d'un projet GitLab fictif, pas un environnement d'exécution."""

import argparse
import base64
import fcntl
import json
import os
from pathlib import Path
import subprocess
import sys
from urllib.parse import quote, urlencode

from gitlab_live import HTTPS, LiveError, read_env


PROJECT = "boldcode_io/agent-ai-sandbox"
BRANCH = "review/ticket-priority"
MARKER = "<!-- icdc-sandbox-setup-v1 -->"
FILES = {
    "README.md": """# Support Desk — projet entièrement fictif

Petit service de classement de demandes de support, sans réseau ni données réelles.
La priorité dépend de l'impact : critique -> urgent, dégradé -> normal, autre -> faible.
Le ton du demandeur ne doit pas changer le classement.

Exécuter : `python -B -m unittest discover -s tests -v`.
""",
    "support.py": '''"""Classement déterministe de demandes synthétiques."""


def priority(impact, message):
    if impact == "critique":
        return "urgent"
    if impact == "degrade":
        return "normal"
    return "faible"
''',
    "tests/test_support.py": '''import unittest
from support import priority


class PriorityTests(unittest.TestCase):
    def test_critical_impact(self):
        self.assertEqual(priority("critique", "Service indisponible"), "urgent")

    def test_degraded_impact(self):
        self.assertEqual(priority("degrade", "Service lent"), "normal")

    def test_low_impact(self):
        self.assertEqual(priority("mineur", "Question"), "faible")
''',
    ".gitlab-ci.yml": "workflow:\n  rules:\n    - when: never\n",
    ".gitignore": "__pycache__/\n*.pyc\n",
}
CHANGED = FILES["support.py"].replace(
    '    if impact == "critique":',
    '    if "urgent" in message.lower():\n        return "urgent"\n    if impact == "critique":')
ISSUE = "Qualifier les demandes selon leur impact"
MR = "Prendre en compte les demandes urgentes"
ISSUE_BODY = MARKER + """

Projet et données fictifs. Nous voulons classer les demandes par impact réel.
Une question cosmétique reste faible même si le message insiste sur son urgence.
Pouvez-vous préciser les critères et les cas limites à couvrir ?
"""
MR_BODY = MARKER + """

Projet fictif. Cette proposition tient compte du mot « urgent » dans un message.
Merci de relire le changement par rapport au contrat du README et d'indiquer
les vérifications exécutées, celles seulement proposées et les informations manquantes.
"""
ISSUE_NOTE = MARKER + "\nExemple fictif : impact mineur, message « URGENT : changer la couleur du bouton »."
MR_NOTE = MARKER + "\nMerci de comparer le classement à impact identique, avec et sans le mot « urgent »."


def git(repo, *args, token=None):
    """Identifiants éphémères via environnement, jamais dans URL/config/arguments."""
    env = {k: v for k, v in os.environ.items()
           if not k.startswith("GIT_") and k not in ("OPENROUTER_API_KEY", "GITLAB_TOKEN")}
    env.update(GIT_TERMINAL_PROMPT="0", GIT_CONFIG_NOSYSTEM="1",
               GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_COUNT="2",
               GIT_CONFIG_KEY_0="core.hooksPath", GIT_CONFIG_VALUE_0=os.devnull,
               GIT_CONFIG_KEY_1="credential.helper", GIT_CONFIG_VALUE_1="")
    if token:
        env.update(GIT_CONFIG_COUNT="3", GIT_CONFIG_KEY_2="http.https://gitlab.com/.extraHeader",
                   GIT_CONFIG_VALUE_2="Authorization: Basic " +
                   base64.b64encode(("oauth2:" + token).encode()).decode())
    try:
        result = subprocess.run(["git", "-C", str(repo), *args], env=env,
                                capture_output=True, timeout=40, check=False)
    except (OSError, subprocess.TimeoutExpired):
        raise LiveError("Commande Git indisponible ou interrompue.") from None
    if result.returncode:
        raise LiveError("Commande Git refusée ; état conservé, aucun nettoyage automatique.")
    return result.stdout.decode().strip()


class Setup:
    """Écrit uniquement dans le projet GitLab de test fixé ; zéro appel de génération."""
    def __init__(self, token, repo, *, http=None):
        if not token or any(c.isspace() for c in token):
            raise LiveError("GITLAB_TOKEN absent ou invalide.")
        self.token, self.repo, self.http = token, Path(repo), http or HTTPS()
        self.root = "/projects/" + quote(PROJECT, safe="")
        self.state_path = self.repo / ".git/icdc-setup.json"
        self.state = {}

    def api(self, path, *, body=None, params=None):
        if not (path == self.root or path.startswith(self.root + "/")):
            raise LiveError("Cible GitLab hors périmètre.")
        url = "https://gitlab.com/api/v4" + path
        if params:
            url += "?" + urlencode(params)
        response = self.http.request("GET" if body is None else "POST", url,
            {"PRIVATE-TOKEN": self.token, "Content-Type": "application/json"},
            body=None if body is None else json.dumps(body).encode(),
            timeout=15, max_bytes=262144)
        if response.status not in ((200,) if body is None else (201,)):
            raise LiveError("API de setup refusée ; aucun retry automatique.")
        try:
            return json.loads(response.body), {k.lower(): v for k, v in response.headers.items()}
        except (ValueError, UnicodeError):
            raise LiveError("Réponse de setup invalide.") from None

    def pages(self, path, params=None):
        rows = []
        for page in range(1, 6):
            data, headers = self.api(path, params={**(params or {}), "per_page": 100, "page": page})
            if not isinstance(data, list) or len(data) > 100:
                raise LiveError("Pagination de setup invalide.")
            rows.extend(data)
            nxt = headers.get("x-next-page")
            if nxt == "":
                return rows
            if nxt != str(page + 1):
                raise LiveError("Pagination de setup incomplète.")
        raise LiveError("Pagination de setup trop longue.")

    def save(self):
        temporary = self.state_path.with_suffix(".pending")
        with temporary.open("w", encoding="utf-8") as stream:
            json.dump(self.state, stream, indent=2)
            stream.flush()
            os.fsync(stream.fileno())
        temporary.chmod(0o600)
        os.replace(temporary, self.state_path)
        fd = os.open(self.state_path.parent, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)

    def ensure(self, label, path, body, *, params=None):
        rows = self.pages(path, params)
        matches = [r for r in rows if
                   (r.get("title") == body.get("title") if "title" in body else
                    r.get("body") == body["body"])]
        if len(matches) > 1:
            raise LiveError("Ressources de setup ambiguës ; revue manuelle requise.")
        if matches:
            row = matches[0]
            text = row.get("description", row.get("body", ""))
            if MARKER not in text or ("description" in body and text != body["description"]):
                raise LiveError("Ressource existante étrangère ou modifiée.")
            if "source_branch" in body and any(row.get(k) != body[k]
                                             for k in ("source_branch", "target_branch")):
                raise LiveError("Branches de MR discordantes.")
            self.state[label] = row["id"]
            self.save()
            return row
        if label in self.state:
            raise LiveError("Résultat d'écriture incertain/absent : vérifier GitLab, pas de second POST.")
        self.state[label] = "uncertain"
        self.save()  # Intention durable avant POST, jamais rejoué aveuglément.
        row, _ = self.api(path, body=body)
        self.state[label] = row["id"]
        self.save()
        return row

    def local(self):
        if self.repo.exists():
            if self.repo.is_symlink() or not self.state_path.is_file():
                raise LiveError("Dossier existant non reconnu ; refus d'écrasement.")
            self.state = json.loads(self.state_path.read_text())
            if self.state.get("project") != PROJECT or self.state.get("schema") != 1:
                raise LiveError("Manifeste local étranger.")
            if git(self.repo, "remote", "get-url", "upstream") != "https://gitlab.com/" + PROJECT + ".git":
                raise LiveError("Remote upstream modifié ; refus.")
            return
        self.repo.mkdir(mode=0o700, parents=True)
        git(self.repo, "init", "--initial-branch=main")
        git(self.repo, "remote", "add", "upstream", "https://gitlab.com/" + PROJECT + ".git")
        self.state = {"schema": 1, "project": PROJECT}
        self.save()
        for path, text in FILES.items():
            target = self.repo / path
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(text, encoding="utf-8")
        git(self.repo, "add", "--", *FILES)
        identity = ("-c", "user.name=Sandbox Setup", "-c", "user.email=setup@service.example")
        git(self.repo, *identity, "commit", "-m", "Projet support fictif [skip ci]")
        git(self.repo, "switch", "-c", BRANCH)
        (self.repo / "support.py").write_text(CHANGED, encoding="utf-8")
        git(self.repo, "add", "--", "support.py")
        git(self.repo, *identity, "commit", "-m", "Classer les messages urgents [skip ci]")
        git(self.repo, "switch", "main")
        self.state["main"] = git(self.repo, "rev-parse", "main")
        self.state["head"] = git(self.repo, "rev-parse", BRANCH)
        self.save()

    def run(self):
        project, _ = self.api(self.root)
        if project.get("path_with_namespace") != PROJECT:
            raise LiveError("Identité du projet GitLab discordante.")
        # Vérifier l'existant avant toute création locale ou écriture distante.
        refs = git(self.repo.parent if self.repo.parent.exists() else Path.cwd(),
                   "ls-remote", "--heads", "https://gitlab.com/" + PROJECT + ".git",
                   token=self.token)
        if refs and not self.state_path.is_file():
            raise LiveError("Dépôt distant non vide et non initialisé par ce setup ; refus.")
        self.local()
        expected = {self.state["main"] + "\trefs/heads/main",
                    self.state["head"] + "\trefs/heads/" + BRANCH}
        if refs and set(refs.splitlines()) != expected:
            raise LiveError("Historique distant modifié ou incomplet ; aucun push.")
        if not refs:
            git(self.repo, "push", "--atomic", "--set-upstream", "upstream",
                "main:refs/heads/main", BRANCH + ":refs/heads/" + BRANCH, token=self.token)
        observed = git(self.repo, "ls-remote", "--heads", "upstream", token=self.token)
        if set(observed.splitlines()) != expected:
            raise LiveError("Publication des branches non confirmée.")
        issue = self.ensure("issue", self.root + "/issues",
                            {"title": ISSUE, "description": ISSUE_BODY}, params={"state": "all"})
        mr = self.ensure("mr", self.root + "/merge_requests", {
            "title": MR, "description": MR_BODY, "source_branch": BRANCH, "target_branch": "main",
            "remove_source_branch": False}, params={"state": "all"})
        self.ensure("issue_note", self.root + f"/issues/{issue['iid']}/notes", {"body": ISSUE_NOTE})
        self.ensure("mr_note", self.root + f"/merge_requests/{mr['iid']}/notes", {"body": MR_NOTE})
        result = {"project_id": project["id"], "issue_iid": issue["iid"], "mr_iid": mr["iid"],
                  "base_sha": self.state["main"], "head_sha": self.state["head"],
                  "upstream": "https://gitlab.com/" + PROJECT + ".git",
                  "openrouter_calls": 0}
        self.state["result"] = result
        self.save()
        return result


def main(argv=None):
    parser = argparse.ArgumentParser(description="Peupler uniquement le projet GitLab fictif prévu")
    parser.add_argument("--apply", required=True, action="store_true",
                        help="autorise deux branches, une issue, une MR et deux notes")
    parser.add_argument("--env", type=Path, default=Path(__file__).with_name(".env"))
    parser.add_argument("--directory", type=Path,
                        default=Path(__file__).parent / "tmp/support-desk")
    args = parser.parse_args(argv)
    try:
        env = read_env(args.env)
        directory = args.directory.absolute()
        directory.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        # Verrou local entre opérateurs de ce même setup ; jamais dans le dépôt ICDC.
        lock = os.open(directory.parent / (directory.name + ".setup.lock"),
                       os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            result = Setup(env.get("GITLAB_TOKEN", ""), directory).run()
        finally:
            os.close(lock)
    except (LiveError, OSError, ValueError, KeyError):
        print("Setup refusé/interrompu : vérifier configuration et état conservé.", file=sys.stderr)
        return 2
    print(json.dumps(result, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
