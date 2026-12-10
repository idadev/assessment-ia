"""Exports locaux privés, idempotents et sans écrasement."""
from collections.abc import Iterator
from contextlib import ExitStack, contextmanager
import json
import os
from pathlib import Path
import secrets
import stat

from gitlab_checkout import CheckoutError, open_private_directory, private_directory
from gitlab_live import LiveError, open_private_bytes, private_bytes


class ExportTooLarge(LiveError):
    """Le contenu encodé dépasse la borne d'un fichier exporté."""


class ExportRootError(LiveError):
    """La racine privée attendue n'est pas provisionnée."""


def encode_result(result):
    return json.dumps(result, ensure_ascii=False, sort_keys=True, indent=2).encode("utf-8")


def check_export_size(raw):
    if not isinstance(raw, bytes) or len(raw) > 65536:
        raise ExportTooLarge("Export trop volumineux.")


def export_result(path, result):
    export_bytes(path, encode_result(result))


def require_export_root(path: Path) -> Path:
    """La racine privée est provisionnée par l'exploitation, jamais par E3."""
    try:
        return private_directory(path, create=False)
    except FileNotFoundError:
        raise ExportRootError("Racine d'export absente ; provisionnement requis.") from None


def _export_at(directory: int, name: str, raw: bytes) -> os.stat_result:
    check_export_size(raw)
    try:
        os.stat(name, dir_fd=directory, follow_symlinks=False)
    except FileNotFoundError:
        pass
    else:
        with open_private_bytes(name, dir_fd=directory) as (existing, fd, info):
            if existing != raw:
                raise LiveError("Résultat local différent ; inspection manuelle requise.")
            # Une copie restaurée peut être identique sans être durable.
            os.fsync(fd)
        os.fsync(directory)
        return info
    temporary = ".pending-" + secrets.token_hex(16)
    fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600,
                 dir_fd=directory)
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(raw)
            stream.flush()
            os.fsync(stream.fileno())
            info = os.fstat(stream.fileno())
        os.link(temporary, name, src_dir_fd=directory, dst_dir_fd=directory, follow_symlinks=False)
        os.fsync(directory)
        return info
    finally:
        try:
            os.unlink(temporary, dir_fd=directory)
        except FileNotFoundError:
            pass


def export_bytes(path, raw):
    check_export_size(raw)
    path = Path(path)
    directory = open_private_directory(path.parent, create=True)
    try:
        _export_at(directory, path.name, raw)
    finally:
        os.close(directory)


def _export_chain(stack: ExitStack, root: Path, parts: tuple[str, ...], *, create: bool) -> list[int]:
    try:
        fd = open_private_directory(root)
    except FileNotFoundError:
        raise ExportRootError("Racine d'export absente ; provisionnement requis.") from None
    stack.callback(os.close, fd)
    chain = [fd]
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    for part in parts:
        try:
            child = os.open(part, flags, dir_fd=fd)
        except FileNotFoundError:
            if not create:
                raise
            try:
                os.mkdir(part, 0o700, dir_fd=fd)
            except FileExistsError:
                pass
            child = os.open(part, flags, dir_fd=fd)
        stack.callback(os.close, child)
        info = os.fstat(child)
        if info.st_uid != os.geteuid() or stat.S_IMODE(info.st_mode) != 0o700:
            raise CheckoutError("Répertoire d'export privé requis (0700).")
        chain.append(child)
        fd = child
    return chain


@contextmanager
def export_pair(root: Path, parts: tuple[str, ...], job_id: str, payloads: tuple[bytes, bytes]) -> Iterator[None]:
    """Conserve les descripteurs jusqu'à la fin de l'acquittement."""
    names = (f"{job_id}.json", f"{job_id}.md")
    if any(not name or name in (".", "..") or "/" in name for name in (*parts, job_id)):
        raise LiveError("Chemin d'export invalide.")
    with ExitStack() as stack:
        chain = _export_chain(stack, root, parts, create=True)
        identities = tuple(_export_at(chain[-1], name, raw) for name, raw in zip(names, payloads, strict=True))
        for fd in reversed(chain[:-1]):
            os.fsync(fd)
        # Rouvrir uniquement pour constater l'identité au chemin configuré.
        changed = "Arborescence d'export modifiée ; aucun acquittement."
        try:
            current = _export_chain(stack, root, parts, create=False)
            if any(not os.path.samestat(os.fstat(a), os.fstat(b)) for a, b in zip(chain, current, strict=True)):
                raise LiveError(changed)
            for name, raw, identity in zip(names, payloads, identities, strict=True):
                found = os.stat(name, dir_fd=current[-1], follow_symlinks=False)
                if not os.path.samestat(found, identity) or private_bytes(name, dir_fd=current[-1]) != raw:
                    raise LiveError(changed)
        except (OSError, CheckoutError, LiveError):
            raise LiveError(changed) from None
        yield
