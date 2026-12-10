"""Installation locale de go-localmail, sans démarrer le serveur."""

import hashlib
import io
import os
from pathlib import Path
import platform
import signal
import sys
import tarfile
import tempfile
from urllib.request import HTTPRedirectHandler, build_opener


DIRECTORY = Path(__file__).resolve().parent / 'tmp'
URL = (
    'https://github.com/uar316025/go-localmail/releases/download/v0.0.1/'
    'go-localmail_linux-amd64-v0.0.1.tar.gz'
)
ARCHIVE_SHA256 = '0657ff5ec72476a2d8484595ec463085cdf9df36abc58c31764538b12a3c7ebd'
BINARY_SHA256 = 'a40e3db5ad86334250bd0d0c2f05c600c97884b1947806c1cc7f4eada8b0f91c'
MEMBER = './go-localmail-v0.0.1/go-localmail'
MAX_BYTES = 8 * 1024 * 1024


class LocalmailError(Exception):
    pass


class HTTPSOnly(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if not newurl.lower().startswith('https://'):
            raise LocalmailError('Redirection non HTTPS refusée.')
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def check_binary(path):
    if path.is_symlink() or not path.is_file():
        raise LocalmailError('Binaire ordinaire requis, sans lien symbolique.')
    with path.open('rb') as stream:
        data = stream.read(MAX_BYTES + 1)
    if (len(data) > MAX_BYTES
            or hashlib.sha256(data).hexdigest() != BINARY_SHA256):
        raise LocalmailError('Empreinte du binaire incorrecte ; utilisation refusée.')
    if not os.access(path, os.X_OK):
        raise LocalmailError(
            'Binaire non exécutable ; vérifier permissions et montage noexec.'
        )


def download():
    def expired(signum, frame):
        raise TimeoutError('Échéance du téléchargement dépassée.')

    previous = signal.signal(signal.SIGALRM, expired)
    signal.alarm(60)
    try:
        with build_opener(HTTPSOnly()).open(URL, timeout=10) as response:
            return response.read(MAX_BYTES + 1)
    finally:
        signal.alarm(0)
        signal.signal(signal.SIGALRM, previous)


def ensure_localmail():
    if (platform.system() != 'Linux'
            or platform.machine().lower() not in ('x86_64', 'amd64')):
        raise LocalmailError(
            'La version proposée exige Linux x86-64 ; '
            'aucune compilation ni émulation automatique.'
        )
    if DIRECTORY.is_symlink():
        raise LocalmailError('tmp/ ne doit pas être un lien symbolique.')
    DIRECTORY.mkdir(mode=0o700, exist_ok=True)
    target = DIRECTORY / 'go-localmail'
    if target.exists() or target.is_symlink():
        check_binary(target)
        print('go-localmail v0.0.1 : binaire local vérifié, sans téléchargement.')
        return

    print('Téléchargement de go-localmail v0.0.1 pour Linux x86-64...')
    with tempfile.TemporaryDirectory(prefix='.go-localmail-', dir=DIRECTORY) as work:
        data = download()
        if (len(data) > MAX_BYTES
                or hashlib.sha256(data).hexdigest() != ARCHIVE_SHA256):
            raise LocalmailError('Archive non conforme ; installation refusée.')
        candidate = Path(work) / 'go-localmail'
        with tarfile.open(fileobj=io.BytesIO(data), mode='r:gz') as archive:
            members = [item for item in archive.getmembers() if item.name == MEMBER]
            if (len(members) != 1 or not members[0].isfile()
                    or not 0 < members[0].size <= MAX_BYTES):
                raise LocalmailError('Membre binaire absent ou invalide.')
            with archive.extractfile(members[0]) as source:
                candidate.write_bytes(source.read(MAX_BYTES + 1))
        candidate.chmod(0o700)
        check_binary(candidate)
        try:
            os.link(candidate, target)
        except FileExistsError:
            check_binary(target)
    print('go-localmail v0.0.1 disponible dans tmp/go-localmail.')


def main():
    try:
        ensure_localmail()
    except (LocalmailError, OSError, ValueError, tarfile.TarError) as error:
        message = (
            str(error) if isinstance(error, LocalmailError)
            else f'Installation échouée ({type(error).__name__}) ; '
                 'vérifier réseau HTTPS, disque et permissions.'
        )
        print(f'go-localmail : {message}', file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
