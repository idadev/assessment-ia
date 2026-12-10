"""Configuration locale du contrôleur ; aucun accès réseau à l'import."""

from dataclasses import dataclass, field
import os
from pathlib import Path
import re
import stat
import tomllib
from urllib.parse import urlsplit


MAX_CONFIG_BYTES = 65_536
_USERNAME = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.-]{0,254}\Z")
_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,47}\Z")


class ConfigError(ValueError):
    """Diagnostic fermé : ne contient jamais la valeur d'un champ sensible."""


@dataclass(frozen=True)
class AgentIdentity:
    username: str
    name: str

    def __post_init__(self):
        if not isinstance(self.username, str) or not _USERNAME.fullmatch(self.username):
            raise ConfigError("Nom de compte GitLab invalide.")
        if not isinstance(self.name, str) or not _NAME.fullmatch(self.name):
            raise ConfigError("Nom d'agent invalide.")

    @property
    def signature(self):
        return f"// Signed-by: @{self.username} (agent-{self.name})"


@dataclass(frozen=True)
class GitLabConfig:
    url: str
    projects: tuple[int, ...]
    identity: AgentIdentity
    token: str = field(repr=False)

    def __post_init__(self):
        try:
            url = urlsplit(self.url)
            valid_url = (
                isinstance(self.url, str)
                and not any(c.isspace() or ord(c) < 32 for c in self.url)
                and url.scheme == "https" and bool(url.hostname)
                and url.username is None and url.password is None
                and not url.query and not url.fragment
                and url.port != 0
            )
        except (ValueError, TypeError, AttributeError):
            valid_url = False
        if not valid_url:
            raise ConfigError("URL GitLab HTTPS invalide.")
        if (not isinstance(self.projects, tuple) or not self.projects
                or any(type(p) is not int or p <= 0 for p in self.projects)
                or len(set(self.projects)) != len(self.projects)):
            raise ConfigError("Au moins un identifiant de projet positif et unique est requis.")
        if not isinstance(self.identity, AgentIdentity):
            raise ConfigError("Identité d'agent invalide.")
        if (not isinstance(self.token, str) or not self.token
                or any(c.isspace() or ord(c) < 32 or ord(c) == 127 for c in self.token)):
            raise ConfigError("Token GitLab absent ou invalide.")


def parse_config(data: bytes) -> GitLabConfig:
    """Parse un exemple ou des octets explicitement fournis, jamais l'environnement."""
    if not isinstance(data, bytes) or len(data) > MAX_CONFIG_BYTES:
        raise ConfigError("Configuration trop volumineuse ou non binaire.")
    try:
        raw = tomllib.loads(data.decode("utf-8"))
    except (UnicodeError, tomllib.TOMLDecodeError):
        raise ConfigError("Document TOML invalide.") from None
    if set(raw) != {"gitlab", "agent"}:
        raise ConfigError("Sections requises : gitlab et agent.")
    gitlab, agent = raw["gitlab"], raw["agent"]
    if not isinstance(gitlab, dict) or set(gitlab) != {"url", "token", "projects"}:
        raise ConfigError("Champs GitLab requis : url, token, projects.")
    if not isinstance(agent, dict) or set(agent) != {"username", "name"}:
        raise ConfigError("Champs agent requis : username, name.")
    if not isinstance(gitlab["projects"], list):
        raise ConfigError("La liste de projets est requise.")
    return GitLabConfig(
        url=gitlab["url"], token=gitlab["token"],
        projects=tuple(gitlab["projects"]),
        identity=AgentIdentity(username=agent["username"], name=agent["name"]),
    )


def load_config(path: Path) -> GitLabConfig:
    """Ouvre un fichier privé régulier sans suivre un lien ; lecture bornée POSIX."""
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC)
        with os.fdopen(fd, "rb") as source:
            info = os.fstat(source.fileno())
            if (not stat.S_ISREG(info.st_mode)
                    or info.st_uid != os.geteuid()
                    or stat.S_IMODE(info.st_mode) not in (0o400, 0o600)):
                raise ConfigError("Le fichier doit appartenir à l'utilisateur et être privé (0600).")
            data = source.read(MAX_CONFIG_BYTES + 1)
    except OSError:
        raise ConfigError("Configuration inaccessible ou type de fichier refusé.") from None
    return parse_config(data)
