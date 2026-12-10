"""Dépose un texte UTF-8 synthétique dans go-localmail sur boucle locale seulement."""

import argparse
from email.message import EmailMessage
from email.utils import formatdate, make_msgid
from pathlib import Path
import smtplib


def send_file(path, *, host='127.0.0.1', port=2025, sender='alice@client.example',
              recipient='support@service.example', subject='Test local — support'):
    if host != '127.0.0.1' or type(port) is not int or not 1024 <= port <= 65535:
        raise ValueError('Destination SMTP non locale ou port invalide')
    if sender not in ('alice@client.example', 'bob@client.example') or recipient != 'support@service.example':
        raise ValueError('Adresses synthétiques locales requises')
    if not isinstance(subject, str) or len(subject.encode('utf-8')) > 512 or '\r' in subject or '\n' in subject:
        raise ValueError('Objet invalide')
    source = Path(path)
    if not source.is_file() or source.is_symlink():
        raise ValueError('Fichier texte ordinaire requis')
    with source.open('rb') as stream:
        raw = stream.read(8193)
    if len(raw) > 8192:
        raise ValueError('Contenu limité à 8192 octets')
    text = raw.decode('utf-8')
    if not text.strip() or '\x00' in text:
        raise ValueError('Contenu UTF-8 non vide requis')
    message = EmailMessage()
    message['From'], message['To'], message['Subject'] = sender, recipient, subject
    message['Date'] = formatdate(localtime=True)
    message['Message-ID'] = make_msgid(domain='client.example')
    message.set_content(text)
    with smtplib.SMTP(host, port, timeout=5, local_hostname='localhost') as smtp:
        smtp.login('support', 'local-test')
        refused = smtp.send_message(message)
        if refused:
            raise ValueError('Destinataire refusé par le serveur local')


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('file', help='Fichier texte UTF-8, 8192 octets maximum')
    parser.add_argument('--host', default='127.0.0.1')
    parser.add_argument('--port', type=int, default=2025)
    parser.add_argument('--sender', default='alice@client.example')
    parser.add_argument('--recipient', default='support@service.example')
    parser.add_argument('--subject', default='Test local — support')
    args = parser.parse_args(argv)
    try:
        send_file(args.file, host=args.host, port=args.port, sender=args.sender,
                  recipient=args.recipient, subject=args.subject)
    except (OSError, ValueError, UnicodeError, smtplib.SMTPException):
        print('Envoi local refusé ou échoué : vérifier fichier UTF-8, paramètres et serveur local.')
        return 1
    print('Email synthétique déposé dans go-localmail.')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
