"""Checkout jetable et outils de lecture fermés. Aucun programme du dépôt exécuté."""
from dataclasses import dataclass
import base64
import difflib
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import resource
import selectors
import shutil
import signal
import stat
import subprocess
import time


class CheckoutError(RuntimeError):
    """Diagnostic fermé : ne contient jamais une URL authentifiée ou une sortie Git."""


class ContentUnavailable(CheckoutError):
    """Fichier suivi mais non transmissible (binaire ou secret suspect)."""


@dataclass(frozen=True)
class CheckoutLimits:
    seconds: int = 60
    bytes: int = 32 * 1024 * 1024
    files: int = 1000
    file_bytes: int = 65536
    output_bytes: int = 131072
    jobs: int = 64

    def __post_init__(self):
        if any(type(v) is not int or v <= 0 for v in vars(self).values()):
            raise CheckoutError("Bornes de checkout invalides.")


def open_private_directory(path: Path, *, create: bool = False, expected_mode: int = 0o700) -> int:
    """Ouvre sans liens ; le propriétaire du descripteur doit le fermer."""
    fd = os.open("/", os.O_RDONLY | os.O_DIRECTORY)
    try:
        for part in Path(path).absolute().parts[1:]:
            try:
                child = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fd)
            except FileNotFoundError:
                if not create:
                    raise
                try:
                    os.mkdir(part, 0o700, dir_fd=fd)
                except FileExistsError:
                    pass
                child = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fd)
            os.close(fd)
            fd = child
        info = os.fstat(fd)
        if info.st_uid != os.geteuid() or stat.S_IMODE(info.st_mode) != expected_mode:
            raise CheckoutError(f"Répertoire de travail privé requis ({expected_mode:04o}).")
    except BaseException:
        os.close(fd)
        raise
    return fd


def private_directory(path: Path, *, create: bool = True) -> Path:
    """Traversée sans liens ; création privée seulement si demandée."""
    path = Path(path).absolute()
    os.close(open_private_directory(path, create=create))
    return path


def path_name(value):
    if (not isinstance(value, str) or len(value.encode()) > 240
            or not value or "\\" in value or re.search(r"[\x00-\x1f\x7f]", value)
            or value.startswith("/") or any(p in ("", ".", "..") for p in value.split("/"))
            or len(value.split("/")) > 16):
        raise CheckoutError("Chemin de lecture invalide.")
    return value


def allowed_path(value):
    path_name(value)
    # Pas de lecture de configuration privée, clés ou mémoire, même si suivies.
    for part in PurePosixPath(value).parts:
        lower = part.lower()
        if (lower in (".git", ".chroma", ".ssh", "workdir", "work", "gitlab.toml")
                or lower.startswith(".env") or lower.endswith((".pem", ".key", ".p12", ".pfx"))
                or lower in ("credentials", "credentials.json", "secrets.json", "id_rsa", "id_ed25519")):
            return False
    return True


def contains_secret(text):
    """Refus conservateur des credentials usuels ; pas un détecteur DLP exhaustif."""
    return bool(re.search(
        r"-----BEGIN .*PRIVATE KEY|sk-(?:or-v1-)?[A-Za-z0-9_-]{20,}|glpat-[A-Za-z0-9_-]{15,}"
        r"""|(?i:(?:api[_-]?key|password|token|secret)["']?\s*[:=]\s*["']?[^\s"'\\,}]{6,})""",
        text))


class Checkout:
    tools = ("list_files", "search", "read_lines", "compare")

    def __init__(self, root, job_id, revision, *, limits=CheckoutLimits(), cancelled=lambda: False):
        if not re.fullmatch(r"[0-9a-f]{64}", job_id):
            raise CheckoutError("Identité de job invalide.")
        self.root, self.job_id, self.revision = Path(root), job_id, revision
        self.limits, self.cancelled = limits, cancelled
        self.path = self.root / job_id
        self.deadline = time.monotonic() + limits.seconds
        self.owner = None
        self.trees = {}
        self.calls = 0
        self.sources = []
        self.git_binary = shutil.which("git", path=os.defpath)
        if self.git_binary is None:
            raise CheckoutError("Git est requis.")

    def check(self):
        if self.cancelled():
            raise CheckoutError("Checkout annulé.")
        if time.monotonic() >= self.deadline:
            raise CheckoutError("Échéance du checkout atteinte.")

    def volume(self):
        total = count = 0
        for directory, dirs, files in os.walk(self.path, followlinks=False):
            self.check()
            for name in dirs + files:
                try:
                    info = (Path(directory) / name).lstat()
                except FileNotFoundError:
                    continue  # Git renomme ses fichiers temporaires durant le fetch.
                if stat.S_ISLNK(info.st_mode):
                    raise CheckoutError("Lien symbolique dans le checkout.")
                total += info.st_size
                count += 1
                if total > self.limits.bytes or count > self.limits.files * 4 + 128:
                    raise CheckoutError("Capacité du checkout dépassée.")
        return total

    def git(self, *args, token=None, output_limit=None):
        """Arguments contrôleur seulement ; environnement vide et processus borné."""
        self.check()
        env = {
            "PATH": os.defpath, "HOME": str(self.path), "LC_ALL": "C", "GIT_TERMINAL_PROMPT": "0",
            "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": os.devnull,
            "GIT_CONFIG_SYSTEM": os.devnull, "GIT_ATTR_NOSYSTEM": "1", "GIT_LFS_SKIP_SMUDGE": "1",
            "GIT_ASKPASS": "/bin/false",
        }
        if token is not None:
            # Le jeton reste dans l'environnement du seul fetch, jamais argv/config.
            env.update(GIT_CONFIG_COUNT="1",
                       GIT_CONFIG_KEY_0=f"http.{self.revision.clone_url}.extraHeader",
                       GIT_CONFIG_VALUE_0="Authorization: Basic " +
                       base64.b64encode((self.revision.auth_login + ":" + token).encode()).decode())
        fixed = [
            "-c", "core.hooksPath=/dev/null", "-c", "core.attributesFile=/dev/null",
            "-c", "core.autocrlf=false", "-c", "core.fsmonitor=false",
            "-c", "credential.helper=", "-c", "http.followRedirects=false",
            "-c", "http.sslVerify=true", "-c", "http.proxy=",
            "-c", "protocol.allow=never", "-c", "protocol.https.allow=always",
            "-c", "submodule.recurse=false", "-c", "gc.auto=0",
        ]
        cap = output_limit or self.limits.output_bytes

        def restrict():
            os.umask(0o077)
            resource.setrlimit(resource.RLIMIT_FSIZE, (self.limits.bytes, self.limits.bytes))
            resource.setrlimit(resource.RLIMIT_CPU, (self.limits.seconds, self.limits.seconds))
            resource.setrlimit(resource.RLIMIT_AS, (512 * 1024 * 1024, 512 * 1024 * 1024))
            resource.setrlimit(resource.RLIMIT_NOFILE, (64, 64))

        process = subprocess.Popen(
            [self.git_binary, *fixed, *args], cwd=self.path, env=env,
            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            start_new_session=True, preexec_fn=restrict)
        chunks, size = [], 0
        try:
            with selectors.DefaultSelector() as selector:
                for stream in (process.stdout, process.stderr):
                    os.set_blocking(stream.fileno(), False)
                    selector.register(stream, selectors.EVENT_READ)
                while selector.get_map():
                    self.check()
                    self.volume()
                    for key, _ in selector.select(0.02):
                        data = os.read(key.fd, 16384)
                        if not data:
                            selector.unregister(key.fileobj)
                        else:
                            size += len(data)
                            if size > cap:
                                raise CheckoutError("Sortie Git trop grande.")
                            if key.fileobj is process.stdout:
                                chunks.append(data)
            if process.wait(timeout=max(0.01, self.deadline - time.monotonic())) != 0:
                raise CheckoutError("Commande Git refusée ; aucun checkout de substitution.")
            self.volume()
            return b"".join(chunks)
        finally:
            # Tue aussi les éventuels descendants restants après la sortie du parent.
            try:
                os.killpg(process.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            process.wait(timeout=2)
            process.stdout.close()
            process.stderr.close()

    def fetch(self, ref, expected, token):
        self.git("fetch", "--no-tags", "--no-recurse-submodules", "--depth=1",
                 "--", self.revision.clone_url, ref, token=token)
        if self.git("rev-parse", "--verify", "FETCH_HEAD^{commit}").decode().strip() != expected:
            raise CheckoutError("La référence Git a changé depuis sa résolution.")

    def prepare(self, token, *, fetcher=None):
        self.root = private_directory(self.root)
        if len(list(self.root.iterdir())) >= self.limits.jobs:
            raise CheckoutError("Capacité de jobs atteinte ; aucune purge automatique.")
        self.path = self.root / self.job_id
        self.path.mkdir(mode=0o700)  # Un job existant n'est jamais réinitialisé.
        info = self.path.lstat()
        self.owner = (info.st_dev, info.st_ino)
        marker = {"job": self.job_id, "sha": self.revision.head, "device": info.st_dev,
                  "inode": info.st_ino, "state": "acquiring"}
        with (self.path / "owner.json").open("x", encoding="utf-8") as stream:
            json.dump(marker, stream)
        (self.path / "owner.json").chmod(0o600)
        self.git("init", "--template=", "--object-format=" +
                 ("sha256" if len(self.revision.head) == 64 else "sha1"), ".")
        fetch = fetcher or (lambda checkout, ref, expected: checkout.fetch(ref, expected, token))
        fetch(self, self.revision.fetch_ref, self.revision.head)
        for revision in self.revision.approved_shas:
            if revision != self.revision.head:
                fetch(self, revision, revision)
            self.trees[revision] = self.tree(revision)
        self.git("checkout", "--detach", self.revision.head, "--")
        self.verify()
        return self

    def tree(self, revision):
        entries = {}
        total = 0
        for row in self.git("ls-tree", "-rlz", revision).split(b"\0"):
            if not row:
                continue
            header, name = row.split(b"\t", 1)
            mode, kind, oid, size = header.split()
            name = path_name(name.decode("utf-8"))
            if any(p.lower() == ".git" for p in name.split("/")):
                raise CheckoutError("Chemin Git interne interdit.")
            if mode not in (b"100644", b"100755") or kind != b"blob":
                raise CheckoutError("Liens et sous-modules non pris en charge.")
            size = int(size)
            total += size
            if size > self.limits.file_bytes or total > self.limits.bytes // 2:
                raise CheckoutError("Fichiers du dépôt trop volumineux.")
            if name in entries or len(entries) >= self.limits.files:
                raise CheckoutError("Inventaire du dépôt trop grand ou incohérent.")
            entries[name] = (oid.decode(), size)
        return entries

    def verify(self):
        self.check()
        if self.owner is None or self.path.is_symlink():
            raise CheckoutError("Checkout non acquis.")
        info = self.path.lstat()
        if (info.st_dev, info.st_ino) != self.owner:
            raise CheckoutError("Checkout remplacé ; aucune suppression autorisée.")
        if self.git("rev-parse", "--verify", "HEAD").decode().strip() != self.revision.head:
            raise CheckoutError("SHA du checkout incorrect.")
        # symbol-ref --quiet renvoie 1 sur HEAD détaché ; lire HEAD évite une erreur attendue.
        if not (self.path / ".git/HEAD").read_text().startswith(self.revision.head):
            raise CheckoutError("HEAD doit être détaché.")
        self.git("diff", "--no-ext-diff", "--no-textconv", "--quiet", "HEAD", "--")
        self.volume()

    def text(self, path, revision):
        self.check()
        if revision not in self.trees or not allowed_path(path) or path not in self.trees[revision]:
            raise CheckoutError("Lecture hors des fichiers suivis autorisés.")
        oid, size = self.trees[revision][path]
        if revision == self.revision.head:
            fd = os.open(self.path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
            try:
                parts = path.split("/")
                for part in parts[:-1]:
                    child = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fd)
                    os.close(fd)
                    fd = child
                source = os.open(parts[-1], os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=fd)
                with os.fdopen(source, "rb") as stream:
                    info = os.fstat(stream.fileno())
                    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
                        raise CheckoutError("Type ou liens du fichier invalides.")
                    raw = stream.read(self.limits.file_bytes + 1)
            finally:
                os.close(fd)
        else:
            raw = self.git("cat-file", "blob", oid, output_limit=self.limits.file_bytes + 1)
        algorithm = hashlib.sha256 if len(oid) == 64 else hashlib.sha1
        if len(raw) != size or algorithm(b"blob " + str(size).encode() + b"\0" + raw).hexdigest() != oid:
            raise CheckoutError("Fichier modifié ou incomplet.")
        if b"\x00" in raw:
            raise ContentUnavailable("Fichier binaire non lisible.")
        text = raw.decode("utf-8")
        # Refuse les marqueurs de secrets usuels avant retour au modèle/journal.
        if contains_secret(text):
            raise ContentUnavailable("Contenu sensible suspect ; lecture refusée.")
        if text.startswith("version https://git-lfs.github.com/spec/"):
            raise ContentUnavailable("Objet LFS non acquis ; lecture refusée.")
        return text

    def changed_files(self):
        if self.revision.refs is None:
            return []
        base, _, head = self.revision.refs
        raw = self.git("diff", "--no-ext-diff", "--no-textconv", "--name-only",
                       "-z", base, head, "--")
        paths = [p.decode("utf-8") for p in raw.split(b"\0") if p]
        return [p for p in paths if allowed_path(p)]

    def call(self, name, arguments, *, max_bytes=8192):
        self.verify()
        self.calls += 1
        if self.calls > 8 or name not in self.tools or not isinstance(arguments, dict):
            raise CheckoutError("Outil ou budget de lecture refusé.")
        head = self.revision.head
        result, sources = {}, []
        if name == "list_files" and set(arguments) <= {"prefix"}:
            prefix = arguments.get("prefix", "")
            if not isinstance(prefix, str) or (prefix and not allowed_path(prefix.rstrip("/"))):
                raise CheckoutError("Préfixe invalide.")
            files = [p for p in sorted(self.trees[head]) if allowed_path(p) and p.startswith(prefix)]
            result = {"files": files[:100], "omitted": max(0, len(files) - 100)}
        elif name == "read_lines" and set(arguments) in (
                {"path", "start", "end"}, {"path", "start", "end", "sha"}):
            path, start, end = arguments["path"], arguments["start"], arguments["end"]
            revision = arguments.get("sha", head)
            if type(start) is not int or type(end) is not int or not 1 <= start <= end <= start + 99:
                raise CheckoutError("Plage de lignes invalide.")
            lines = self.text(path, revision).splitlines()
            if end > len(lines):
                raise CheckoutError("Lignes absentes.")
            sources = [{"path": path, "sha": revision, "start": start, "end": end}]
            result = {"lines": lines[start - 1:end], "sources": sources}
        elif name == "search" and set(arguments) in ({"query"}, {"query", "prefix"}):
            query, prefix = arguments["query"], arguments.get("prefix", "")
            if (not isinstance(query, str) or not 1 <= len(query) <= 128
                    or "\n" in query or not isinstance(prefix, str)):
                raise CheckoutError("Recherche littérale invalide.")
            if prefix:
                path_name(prefix.rstrip("/"))
            hits = []
            for path in sorted(self.trees[head]):
                if allowed_path(path) and path.startswith(prefix):
                    try:
                        lines = self.text(path, head).splitlines()
                    except (ContentUnavailable, UnicodeError):
                        continue  # Ne jamais renvoyer un contenu binaire/sensible.
                    for number, line in enumerate(lines, 1):
                        if query in line:
                            hits.append({"path": path, "sha": head, "start": number,
                                         "end": number, "text": line})
                            if len(hits) == 20:
                                break
                if len(hits) == 20:
                    break
            sources = [{k: h[k] for k in ("path", "sha", "start", "end")} for h in hits]
            result = {"hits": hits, "limit": 20, "possibly_truncated": len(hits) == 20}
        elif name == "compare" and set(arguments) == {"path", "before", "after"}:
            path, before, after = arguments["path"], arguments["before"], arguments["after"]
            if (before not in self.trees or after not in self.trees or not allowed_path(path)
                    or not any(path in self.trees[r] for r in (before, after))):
                raise CheckoutError("Comparaison hors des révisions autorisées.")
            left = self.text(path, before) if path in self.trees[before] else ""
            right = self.text(path, after) if path in self.trees[after] else ""
            # Un patch ne fournit pas nécessairement toutes les lignes du fichier.
            # Une citation requiert ensuite read_lines ou un hit de search.
            sources = []
            result = {"patch": "\n".join(difflib.unified_diff(
                left.splitlines(), right.splitlines(), "before", "after", lineterm="")),
                      "sources": sources}
        else:
            raise CheckoutError("Arguments d'outil inconnus.")
        raw = json.dumps(result, ensure_ascii=False).encode()
        if len(raw) > max_bytes:
            raise CheckoutError("Résultat de lecture trop volumineux ; réduire la demande.")
        combined = [dict(t) for t in dict.fromkeys(
            tuple(sorted(s.items())) for s in self.sources + sources)]
        if len(combined) > 64:
            raise CheckoutError("Trop de références de lecture.")
        self.sources = combined
        return result

    def close(self):
        """Pas de purge implicite : fermer laisse le checkout pour inspection."""
        if self.owner is not None:
            info = self.path.lstat()
            if self.path.is_symlink() or (info.st_dev, info.st_ino) != self.owner:
                raise CheckoutError("Propriétaire du checkout changé.")
