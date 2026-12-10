"""Charge les EML synthétiques dans go-localmail avant le démarrage web."""

from email import policy
from email.parser import BytesParser
from email.utils import getaddresses
from pathlib import Path
import smtplib
import time


EXAMPLES = Path(__file__).with_name('mail_examples') / 'preload'
RECIPIENT = 'support@service.example'


def seed_examples(directory=EXAMPLES, *, port=2025):
    if type(port) is not int or not 1024 <= port <= 65535:
        raise ValueError('Port SMTP local invalide')
    paths = sorted(Path(directory).glob('*.eml'))
    if not 1 <= len(paths) <= 32:
        raise ValueError('Un à 32 exemples EML requis')

    # Valider tout le lot avant de contacter le serveur. Ne pas reconstruire
    # les messages : conserver notamment Message-ID, In-Reply-To et References.
    messages = []
    identifiers = set()
    for path in paths:
        if path.is_symlink() or not path.is_file():
            raise ValueError('Fichier EML ordinaire requis')
        with path.open('rb') as stream:
            raw = stream.read(65537)
        if not raw or len(raw) > 65536 or b'\x00' in raw:
            raise ValueError('EML vide, invalide ou trop grand')
        raw.decode('utf-8')
        message = BytesParser(policy=policy.default).parsebytes(raw)
        senders = getaddresses(message.get_all('From', []))
        recipients = getaddresses(message.get_all('To', []))
        identifier = message.get('Message-ID')
        if (message.defects or len(message.get_all('From', [])) != 1
                or len(message.get_all('To', [])) != 1
                or len(senders) != 1 or senders[0][1] not in (
                    'alice@client.example', 'bob@client.example')
                or len(recipients) != 1 or recipients[0][1] != RECIPIENT):
            raise ValueError('Adresses synthétiques requises')
        if (not identifier or identifier in identifiers
                or message.get_all('Cc') or message.get_all('Bcc')
                or message.get_content_type() != 'text/plain'
                or not message.get_payload(decode=True)):
            raise ValueError('Exemple EML invalide ou identifiant répété')
        identifiers.add(identifier)
        wire = raw.replace(b'\r\n', b'\n').replace(b'\r', b'\n').replace(b'\n', b'\r\n')
        messages.append((senders[0][1], wire))

    # Honcho lance mail et web en parallèle. Réessayer seulement la connexion,
    # jamais un dépôt dont l'acceptation pourrait être incertaine.
    deadline = time.monotonic() + 10
    while True:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError('SMTP local indisponible')
        try:
            smtp = smtplib.SMTP('127.0.0.1', port, timeout=min(5, remaining),
                                local_hostname='localhost')
            break
        except OSError:
            time.sleep(min(0.2, max(0, deadline - time.monotonic())))
    with smtp:
        smtp.login('support', 'local-test')
        for sender, wire in messages:
            if smtp.sendmail(sender, [RECIPIENT], wire):
                raise ValueError('Dépôt local refusé')
    return len(messages)


def main():
    try:
        count = seed_examples()
    except (OSError, ValueError):
        print("Chargement EML local échoué ; application non démarrée. "
              "Vérifier les exemples et le SMTP local (2025).")
        return 1
    print(f'{count} emails EML synthétiques déposés dans go-localmail.')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
