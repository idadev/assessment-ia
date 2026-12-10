"""Configuration unique du daemon ; aucune expansion ou lecture implicite de .env."""
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
import hashlib
from pathlib import Path
import re
import tomllib

from github_reader import GitHubConfig, INSTANCE as GITHUB_INSTANCE, Repository
from gitlab_checkout import CheckoutLimits, contains_secret
from gitlab_collect import CollectionError, ReadLimits
from gitlab_config import AgentIdentity, ConfigError, GitLabConfig
from gitlab_live import LiveError, money, private_bytes


@dataclass(frozen=True)
class JobsAPIConfig:
    directory: Path
    readers: tuple[tuple[int, tuple[int, ...]], ...]

    def __post_init__(self):
        if (not isinstance(self.directory, Path) or not self.directory.is_absolute()
                or ".." in self.directory.parts or not isinstance(self.readers, tuple)
                or not 1 <= len(self.readers) <= 64):
            raise ConfigError("Configuration de l'API locale invalide.")
        seen = set()
        for entry in self.readers:
            if not isinstance(entry, tuple) or len(entry) != 2:
                raise ConfigError("Droits de lecture de l'API locale invalides.")
            uid, projects = entry
            if (type(uid) is not int or not 0 <= uid < 2**32 - 1 or uid in seen
                    or not isinstance(projects, tuple) or not 1 <= len(projects) <= 256
                    or any(type(p) is not int or not 0 < p < 2**63 for p in projects)
                    or len(set(projects)) != len(projects)):
                raise ConfigError("Droits de lecture de l'API locale invalides.")
            seen.add(uid)


@dataclass(frozen=True)
class DaemonConfig:
    gitlab: GitLabConfig | None
    api_key: str = field(repr=False)
    model: str
    ceiling: str
    data_dir: Path
    checkout_dir: Path
    output_dir: Path
    language: str = "fr"
    criteria: tuple[str, ...] = ()
    interval_seconds: int = 30
    backoff_initial: int = 2
    backoff_max: int = 60
    job_seconds: int = 180
    turns: int = 6
    tool_calls: int = 8
    checkout_limits: CheckoutLimits = CheckoutLimits()
    read_limits: ReadLimits = ReadLimits(100, 20, 1000, 4000, 262144, 1048576, 10, 120)
    jobs_api: JobsAPIConfig | None = None
    github: GitHubConfig | None = None

    @property
    def forge(self):
        return self.gitlab if self.github is None else self.github

    @property
    def instance(self):
        return (GITHUB_INSTANCE if self.github is not None
                else hashlib.sha256(self.gitlab.url.rstrip("/").encode()).hexdigest())

    def __post_init__(self):
        if not ((isinstance(self.gitlab, GitLabConfig) and self.github is None)
                or (isinstance(self.github, GitHubConfig) and self.gitlab is None)):
            raise ConfigError("Une seule forge doit être configurée.")
        if (not isinstance(self.api_key, str)
                or not self.api_key or any(c.isspace() or ord(c) < 32 for c in self.api_key)
                or not isinstance(self.model, str)
                or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.:/-]{0,127}", self.model)):
            raise ConfigError("Fournisseur ou modèle invalide.")
        try:
            if not 0 < money(self.ceiling) <= 1:
                raise ConfigError("Plafond partagé requis, entre 0 et 1 USD.")
        except LiveError:
            raise ConfigError("Plafond financier invalide.") from None
        if (not isinstance(self.language, str) or not re.fullmatch(r"[a-z]{2}(?:-[A-Z]{2})?", self.language)
                or not isinstance(self.criteria, tuple) or len(self.criteria) > 20
                or any(not isinstance(c, str) or not c.strip() or len(c.encode()) > 2000
                       or contains_secret(c) or any(ord(x) < 32 for x in c) for c in self.criteria)):
            raise ConfigError("Langue ou critères explicites invalides.")
        for value in (self.interval_seconds, self.backoff_initial, self.backoff_max,
                      self.job_seconds, self.turns, self.tool_calls):
            if type(value) is not int or not 1 <= value <= 86400:
                raise ConfigError("Bornes du daemon invalides.")
        if self.backoff_initial > self.backoff_max or self.turns > 6 or self.tool_calls > 8:
            raise ConfigError("Bornes du daemon incohérentes.")
        if not isinstance(self.checkout_limits, CheckoutLimits) or not isinstance(self.read_limits, ReadLimits):
            raise ConfigError("Bornes de lecture invalides.")
        paths = (self.data_dir, self.checkout_dir, self.output_dir)
        if self.jobs_api is not None:
            if (not isinstance(self.jobs_api, JobsAPIConfig)
                    or any(not set(projects) <= set(self.forge.projects)
                           for _, projects in self.jobs_api.readers)):
                raise ConfigError("API locale hors des projets configurés.")
            paths += (self.jobs_api.directory,)
        if any(not isinstance(p, Path) or not p.is_absolute() or ".." in p.parts for p in paths):
            raise ConfigError("Chemins absolus de stockage requis.")
        # Des racines disjointes empêchent d'analyser la mémoire du contrôleur.
        if any(a == b or a in b.parents or b in a.parents
               for i, a in enumerate(paths) for b in paths[i + 1:]):
            raise ConfigError("État, checkouts, résultats et API locale doivent être séparés.")


def parse_daemon_config(raw, *, base):
    try:
        data = tomllib.loads(raw.decode("utf-8"), parse_float=Decimal)
        backend = "github" if "github" in data else "gitlab"
        if set(data) - {"api"} != {backend, "agent", "llm", "service"}:
            raise ConfigError("Sections requises : une forge, agent, llm, service.")
        g, a, llm, s = (data[k] for k in (backend, "agent", "llm", "service"))
        fields = (
            (g, {"token", "repositories"} if backend == "github" else {"url", "token", "projects"}),
            (a, {"username", "name"}),
            (llm, {"api_key", "model", "budget_usd", "language", "criteria", "dedicated", "synthetic"}),
            (s, {"data_dir", "checkout_dir", "output_dir", "interval_seconds", "backoff_initial", "backoff_max"}),
        )
        if any(not isinstance(table, dict) or set(table) != expected for table, expected in fields):
            raise ConfigError("Champs de configuration manquants ou inconnus.")
        if llm["dedicated"] is not True or llm["synthetic"] is not True:
            raise ConfigError("Clé dédiée et données synthétiques doivent être confirmées.")
        if not isinstance(llm["criteria"], list):
            raise ConfigError("Liste de critères requise.")
        identity = AgentIdentity(a["username"], a["name"])
        gitlab = github = None
        if backend == "gitlab":
            if not isinstance(g["projects"], list):
                raise ConfigError("Liste de projets GitLab requise.")
            gitlab = GitLabConfig(g["url"].rstrip("/"), tuple(g["projects"]), identity, g["token"])
        else:
            if (not isinstance(g["repositories"], list)
                    or any(not isinstance(repo, dict) or set(repo) != {"id", "owner", "name"}
                           for repo in g["repositories"])):
                raise ConfigError("Dépôts GitHub requis avec id, owner et name.")
            github = GitHubConfig(tuple(Repository(**repo) for repo in g["repositories"]), identity, g["token"])
        def path(value):
            if not isinstance(value, str) or not value or "\x00" in value:
                raise ConfigError("Chemin de stockage invalide.")
            return (Path(base) / value).absolute()
        api = None
        if "api" in data:
            table = data["api"]
            if (not isinstance(table, dict) or set(table) != {"directory", "readers"}
                    or not isinstance(table["readers"], list)
                    or any(not isinstance(entry, dict) or set(entry) != {"uid", "projects"}
                           or not isinstance(entry["projects"], list) for entry in table["readers"])):
                raise ConfigError("Configuration de l'API locale invalide.")
            api = JobsAPIConfig(path(table["directory"]),
                                tuple((entry["uid"], tuple(entry["projects"]))
                                      for entry in table["readers"]))
        return DaemonConfig(
            gitlab,
            llm["api_key"], llm["model"], str(llm["budget_usd"]),
            path(s["data_dir"]), path(s["checkout_dir"]), path(s["output_dir"]),
            language=llm["language"], criteria=tuple(llm["criteria"]),
            interval_seconds=s["interval_seconds"], backoff_initial=s["backoff_initial"],
            backoff_max=s["backoff_max"], jobs_api=api, github=github)
    except (ValueError, TypeError, KeyError, AttributeError, InvalidOperation, RecursionError, CollectionError):
        raise ConfigError("Configuration du daemon invalide ; aucune valeur n'est affichée.") from None


def load_daemon_config(path):
    path = Path(path).absolute()
    try:
        return parse_daemon_config(private_bytes(path), base=path.parent)
    except LiveError:
        raise ConfigError("Fichier de configuration privé requis (0600).") from None
