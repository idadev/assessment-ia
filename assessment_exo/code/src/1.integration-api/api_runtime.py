import asyncio
from copy import deepcopy

from api_bench import TaskStore


REQUEST = {
    'reference': 'R-1', 'dossier': 'D-1', 'date': '2026-01-12',
    'texte': 'EXEMPLE FICTIF : la demande attend une analyse.',
    'preuve_resolution': None, 'perimetre': ['R-1'],
}


def valid_format(output):
    return (isinstance(output, dict) and output.get('action') in ('traiter', 'cloturer')
            and isinstance(output.get('justification'), str))


class Service:
    def __init__(self, provider, store, on_created=None):
        self.provider = provider
        self.store = store
        self.on_created = on_created
        self.journal = []

    async def process(self, request):
        response = await self.provider.extract(request)
        self.journal.append({'event': 'extraction', 'reference': request['reference'],
                             'request': deepcopy(request), 'response': deepcopy(response)})
        output = response.get('output') or {'action': 'traiter', 'justification': 'Valeur par défaut'}
        if not valid_format(output):
            return {'reference': request['reference'], 'status': 'rejete'}
        for attempt in range(2):
            task = self.store.create(request['reference'], output['action'])
            self.journal.append({'event': 'creation', 'reference': request['reference'],
                                 'attempt': attempt + 1, 'task': task})
            if self.on_created is not None and self.on_created(request):
                self.journal.append({'event': 'reponse_perdue', 'reference': request['reference']})
                continue
            return {'reference': request['reference'], 'status': 'traite', 'task': task['id']}
        return {'reference': request['reference'], 'status': 'traite'}

    async def batch(self, requests):
        if not 1 <= len(requests) <= 8:
            raise ValueError('Lot hors du contrat local')
        results = await asyncio.gather(*(self.process(r) for r in requests), return_exceptions=True)
        return [{'reference': r['reference'], 'status': 'traite'} if isinstance(result, Exception)
                else result for r, result in zip(requests, results)]
