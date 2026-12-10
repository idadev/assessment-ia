"""Collecteur bloquant privé, exécuté uniquement par le superviseur IMAP."""

import json
from pathlib import Path
import sys

# Chemin fixe du code de confiance ; le processus démarre avec Python -I -B.
sys.path.insert(0, str(Path(__file__).resolve().parent))

from support_config import Settings
from support_mail import MailCollector, MailError


MAX_RESULT = 524288


def main(collector_factory=MailCollector):
    try:
        raw = sys.stdin.buffer.read(8193)
        if len(raw) > 8192:
            raise ValueError()
        data = json.loads(raw)
        if (not isinstance(data, dict) or set(data) != {'settings', 'cursor', 'validity', 'limit'}
                or not isinstance(data['settings'], dict)
                or type(data['cursor']) is not int or not 0 <= data['cursor'] <= 4294967295
                or (data['validity'] is not None and (
                    type(data['validity']) is not int or not 1 <= data['validity'] <= 4294967295))):
            raise ValueError()
        collector = collector_factory(Settings(**data['settings']))
        collector.cursor, collector.validity = data['cursor'], data['validity']
        result = collector.collect(data['limit'])
        # Ne publier le curseur qu'après la fermeture, pas après le dernier FETCH.
        output = json.dumps(dict(result=result, cursor=collector.cursor,
                                 validity=collector.validity), ensure_ascii=False).encode('utf-8')
        if len(output) > MAX_RESULT:
            raise ValueError()
    except MailError as error:
        sys.stdout.buffer.write(json.dumps(error.diagnostic()).encode('ascii'))
        return 1
    except Exception:
        # Ni traceback, ni réponse libre du serveur, ni identifiants dans les pipes.
        sys.stdout.buffer.write(b'{"error":"imap_sync_failed","stage":"worker_result"}')
        return 1
    sys.stdout.buffer.write(output)
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
