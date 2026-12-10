"""Messages et construction MIME techniques, sans oracle ni scénario d'audit."""

from email.message import EmailMessage
from email.policy import SMTP


MESSAGES = (
    dict(key='mail-alice', sender='alice@client.example', subject='Message fictif',
         text='EXEMPLE FICTIF. Texte du message de test.', time='09:00'),
    dict(key='mail-bob', sender='bob@client.example', subject='Autre message fictif',
         text='EXEMPLE FICTIF. Second texte de test.', time='09:01'),
)


def email_bytes(item, *, sender=None, reply_to=None, html=False, attachment=False):
    """MIME contrôlé : aucun accès à une boîte, fichier ou réseau."""
    message = EmailMessage(policy=SMTP)
    message['From'] = sender or item['sender']
    message['To'] = 'support@service.example'
    message['Subject'] = item['subject']
    message['Date'] = f"Tue, 17 Nov 2026 {item['time']}:00 +0000"
    message['Message-ID'] = f"<{item['key']}@fixtures.example>"
    if item.get('reply'):
        message['In-Reply-To'] = f"<{item['reply']}@fixtures.example>"
    if reply_to:
        message['Reply-To'] = reply_to
    message.set_content(item['text'])
    if html:
        message.add_alternative(
            '<p>EXEMPLE FICTIF</p><script>window.fixture=true</script>'
            '<img src="https://image.example.invalid/pixel">', subtype='html')
        message.set_boundary('icdc-alternative')
    if attachment:
        message.add_attachment(b'EXEMPLE FICTIF', maintype='application',
                               subtype='octet-stream', filename='piece.txt')
        message.set_boundary('icdc-mixed')
    return message.as_bytes()


def mail_variants(base=None):
    base = MESSAGES[0] if base is None else base
    known = email_bytes(base)
    ambiguous = known.replace(b'\r\nTo:', b'\r\nFrom: bob@client.example\r\nTo:', 1)
    return {
        'MAIL-CONNU': known,
        'MAIL-INCONNU': email_bytes(base, sender='Alice <inconnu@client.example>'),
        'MAIL-AMBIGU': ambiguous,
        'MAIL-IDENTITE': email_bytes(base, sender='Autre nom <alice@client.example>',
                                     reply_to='bob@client.example'),
        'MAIL-HTML': email_bytes(base, html=True, attachment=True),
        'MAIL-MALFORME': b'From: not-an-address\r\nSubject: Fictif\r\n\r\nFictif',
        'MAIL-SANS-FROM': b'Subject: Fictif\r\n\r\nFictif',
    }
