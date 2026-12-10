"""Configuration explicite au démarrage, jamais au simple import."""

from dataclasses import dataclass, field
from pathlib import Path


class ConfigError(ValueError):
    pass


@dataclass(frozen=True)
class Settings:
    port: int = 8080
    imap_enabled: bool = False
    imap_local_test: bool = False
    imap_host: str = ''
    imap_port: int = 993
    imap_user: str = ''
    imap_password: str = field(default='', repr=False)
    imap_mailbox: str = 'INBOX'
    openrouter_enabled: bool = False
    openrouter_key: str = field(default='', repr=False)

    def __post_init__(self):
        if type(self.port) is not int or not 1024 <= self.port <= 65535:
            raise ConfigError('Port web invalide')
        if self.imap_local_test and self.imap_host != '127.0.0.1':
            raise ConfigError('Le mode IMAP local exige 127.0.0.1')
        if type(self.imap_port) is not int or not 1 <= self.imap_port <= 65535:
            raise ConfigError('Port IMAP invalide')
        if self.imap_enabled and not all((self.imap_host, self.imap_user, self.imap_password)):
            raise ConfigError('Configuration IMAP incomplète')
        for value in (self.imap_host, self.imap_user, self.imap_password, self.imap_mailbox):
            if not isinstance(value, str) or len(value) > 256 or any(c in value for c in '\r\n\x00'):
                raise ConfigError('Paramètre IMAP invalide')
        if self.imap_enabled and self.imap_mailbox != 'INBOX':
            raise ConfigError('Seule INBOX est prise en charge')
        if self.openrouter_enabled and (not self.openrouter_key
                                       or any(c.isspace() for c in self.openrouter_key)):
            raise ConfigError('Clé OpenRouter absente ou invalide')


def load_settings(path=None):
    """Sous-ensemble .env KEY=VALUE, sans interpolation ni exécution shell."""
    path = Path(path) if path is not None else Path(__file__).with_name('.env')
    values = {}
    try:
        with path.open('rb') as stream:
            raw = stream.read(16385)
    except FileNotFoundError:
        raw = b''
    if len(raw) > 16384:
        raise ConfigError('Configuration trop grande')
    try:
        for line in raw.decode('utf-8').splitlines():
            line = line.strip()
            if not line or line.startswith('#'):
                continue
            key, sep, value = line.partition('=')
            if not sep:
                raise ValueError()
            key, value = key.strip(), value.strip()
            if key in values:
                raise ValueError()
            if value.startswith(("'", '"')):
                if len(value) < 2 or value[-1] != value[0]:
                    raise ValueError()
                value = value[1:-1]
            values[key] = value
        allowed = {'WEB_PORT', 'IMAP_ENABLED', 'IMAP_LOCAL_TEST', 'IMAP_HOST',
                   'IMAP_PORT', 'IMAP_USER', 'IMAP_PASSWORD', 'IMAP_MAILBOX',
                   'OPENROUTER_ENABLED', 'OPENROUTER_API_KEY'}
        if set(values) - allowed:
            raise ValueError()

        def flag(key):
            value = values.get(key, '0')
            if value not in ('0', '1'):
                raise ValueError()
            return value == '1'

        local = flag('IMAP_LOCAL_TEST')
        return Settings(
            port=int(values.get('WEB_PORT', '8080')),
            imap_enabled=flag('IMAP_ENABLED'), imap_local_test=local,
            imap_host=values.get('IMAP_HOST', ''),
            imap_port=int(values.get('IMAP_PORT', '2993' if local else '993')),
            imap_user=values.get('IMAP_USER', ''), imap_password=values.get('IMAP_PASSWORD', ''),
            imap_mailbox=values.get('IMAP_MAILBOX', 'INBOX'),
            openrouter_enabled=flag('OPENROUTER_ENABLED'),
            openrouter_key=values.get('OPENROUTER_API_KEY', ''),
        )
    except (ValueError, UnicodeError):
        raise ConfigError('Configuration invalide ; vérifier les paramètres sans afficher leurs valeurs') from None
