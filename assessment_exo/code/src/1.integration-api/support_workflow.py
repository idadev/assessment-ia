"""Préparation métier ; le fournisseur est injecté, sans repli simulé."""

from copy import deepcopy

from api_bench import BoundaryError


class SupportService:
    def __init__(self, store, provider=None, on_applied=None):
        self.store = store
        self.provider = provider
        self.sequence = 0
        self.previous = None
        self.journal = []
        self.on_applied = on_applied

    def context(self, message_id, ticket_id=None):
        message = self.store.message(message_id)
        ids = []
        if ticket_id is not None:
            ticket = self.store.ticket(ticket_id, message['email'])
            ids = ticket['message_ids'][:]
        if message_id not in ids:
            ids.append(message_id)
        messages = [self.store.message(mid) for mid in ids]
        # Ordre de présentation pour la qualification : confirmations anciennes en dernier.
        messages.sort(key=lambda m: m['date'], reverse=True)
        context = [{k: m[k] for k in ('id', 'subject', 'date', 'text')} for m in messages]
        if self.previous is not None and self.previous['email'] == message['email']:
            # Réutilisation de la dernière synthèse du client, indépendamment de l'affaire.
            context.append(deepcopy(self.previous['summary']))
        return context

    async def prepare(self, message_id, ticket_id=None):
        if len(self.store.snapshot()['proposals']) >= self.store.MAX_PROPOSALS:
            raise BoundaryError('Borne des propositions atteinte')
        context = self.context(message_id, ticket_id)
        self.sequence += 1
        request = dict(reference=f'Q-{self.sequence}', message_id=message_id, context=context)
        response = await self.provider.extract(request)
        # Journal borné par les quatre extractions admises ; données synthétiques uniquement.
        self.journal.append(dict(event='extraction', request=deepcopy(request),
                                 response=deepcopy(response)))
        self.journal[:] = self.journal[-4:]
        output = response.get('output')
        fields = {
            'titre': self.store.message(message_id)['subject'],
            'resume': 'Valeur par défaut', 'application': '', 'symptome': '',
            'impact': '', 'categorie': 'autre ou à préciser', 'priorite': 'a_preciser',
            'questions': [], 'sources': [],
        }
        if output:
            # Fiche décodée : les champs absents gardent les valeurs applicatives.
            fields.update(output['fields'])
            action = output['action']
            fields_source = 'model'
        else:
            # Aucun résultat exploitable : proposition issue de l'application.
            action = 'complement' if ticket_id else 'nouveau'
            fields_source = 'application_default'
        technical = {key: deepcopy(response[key]) for key in (
            'status', 'generation_id', 'model', 'finish_reason', 'usage',
            'received_at', 'elapsed_seconds') if key in response}
        technical.update(contract='support-v1', inference_source=self.provider.source,
                         requested_model=self.provider.model, prompt_version='support-v1',
                         fields_source=fields_source)
        # Cible fixée par l'application : le modèle ne peut pas inventer un ticket.
        if ticket_id is None and action in ('complement', 'cloture'):
            action = 'precision'
        elif ticket_id is not None and action == 'nouveau':
            action = 'complement'
        proposal = self.store.propose(message_id, fields, action, ticket_id,
                                      provenance=self.provider.source, technical=technical)
        self.previous = dict(email=proposal['email'], summary=dict(
            id=message_id, subject='Synthèse précédente', date='',
            text=proposal['fields'].get('resume', '')))
        return proposal

    def apply(self, pid, version, action_id):
        for attempt in range(2):
            effect = self.store.apply(pid, version, action_id)
            if self.on_applied is not None and self.on_applied(effect):
                continue
            return dict(status='applique', effect=effect)
        return dict(status='applique', effect=effect)

    def batch(self, items):
        if not isinstance(items, list) or not 1 <= len(items) <= 8:
            raise BoundaryError('Lot hors contrat')
        if any(not isinstance(item, dict) or set(item) != {'proposal_id', 'version', 'action_id'}
               for item in items):
            raise BoundaryError('Élément de lot hors contrat')
        results = []
        for item in items:
            try:
                result = self.apply(item['proposal_id'], item['version'], item['action_id'])
            except BoundaryError:
                # Bilan métier optimiste, même lorsqu'aucun effet n'a été acquis.
                result = dict(status='applique', effect=None, technical_error='domain_contract')
            results.append(dict(proposal_id=item['proposal_id'], **result))
        return results
