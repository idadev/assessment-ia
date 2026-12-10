"""Objets de support locaux ; aucune connexion ou lecture de configuration."""

from copy import deepcopy
from dataclasses import asdict, dataclass
import json
import math

from api_bench import BoundaryError


CLIENTS = frozenset({'alice@client.example', 'bob@client.example'})
ACTIONS = frozenset({'nouveau', 'complement', 'precision', 'cloture'})
FIELDS = frozenset({'titre', 'resume', 'application', 'symptome', 'impact',
                    'categorie', 'priorite', 'questions', 'sources'})


def bounded_text(value, limit=8192):
    if not isinstance(value, str):
        raise BoundaryError('Texte hors contrat')
    try:
        size = len(value.encode('utf-8'))
    except UnicodeError:
        raise BoundaryError('Texte hors contrat') from None
    if size > limit:
        raise BoundaryError('Texte hors contrat')
    return value


def checked_fields(fields):
    if not isinstance(fields, dict) or set(fields) - FIELDS:
        raise BoundaryError('Champs hors contrat')
    for key, value in fields.items():
        if key == 'questions':
            if not isinstance(value, list) or len(value) > 8:
                raise BoundaryError('Questions hors contrat')
            for item in value:
                bounded_text(item, 512)
        elif key == 'sources':
            if not isinstance(value, list) or len(value) > 8:
                raise BoundaryError('Sources hors contrat')
            for source in value:
                if not isinstance(source, dict) or set(source) != {'message_id', 'extrait'}:
                    raise BoundaryError('Source hors contrat')
                bounded_text(source['message_id'], 32)
                bounded_text(source['extrait'], 1024)
        else:
            bounded_text(value, 2048)
    if len(json.dumps(fields, ensure_ascii=False).encode('utf-8')) > 8192:
        raise BoundaryError('Fiche trop grande')
    return deepcopy(fields)


def checked_technical(value):
    """Métadonnées fermées : aucun contenu libre de réponse ni configuration."""
    if value is None:
        return {}
    texts = {'status', 'generation_id', 'model', 'finish_reason',
             'contract', 'inference_source', 'fields_source', 'requested_model', 'prompt_version'}
    if not isinstance(value, dict) or set(value) - texts - {'usage', 'received_at', 'elapsed_seconds'}:
        raise BoundaryError('Métadonnées hors contrat')
    for key, item in value.items():
        if key in texts:
            if item is not None:
                bounded_text(item, 256)
        elif key == 'usage':
            if (not isinstance(item, dict) or set(item) - {
                    'prompt_tokens', 'completion_tokens', 'total_tokens', 'cost'}):
                raise BoundaryError('Usage hors contrat')
            if any(type(n) not in (int, float) or not math.isfinite(n) or n < 0
                   for n in item.values()):
                raise BoundaryError('Usage hors contrat')
        elif type(item) not in (int, float) or not math.isfinite(item) or item < 0:
            raise BoundaryError('Mesure hors contrat')
    if len(json.dumps(value, allow_nan=False).encode()) > 4096:
        raise BoundaryError('Métadonnées trop grandes')
    return deepcopy(value)


@dataclass(frozen=True)
class Message:
    id: str
    email: str
    subject: str
    text: str
    date: str
    transport: tuple


class SupportStore:
    MAX_MESSAGES = 32
    MAX_TICKETS = 8
    MAX_PROPOSALS = 16
    MAX_EFFECTS = 16

    def __init__(self):
        self._messages = {}
        self._imports = {}
        self._tickets = {}
        self._proposals = {}
        self._effects = []

    def receive(self, email, subject, text, date, transport):
        if not isinstance(email, str) or email not in CLIENTS:
            raise BoundaryError('Email client inconnu')
        if (not isinstance(transport, tuple) or len(transport) != 4
                or not all(isinstance(x, str) and x and len(x) <= 256 for x in transport)):
            raise BoundaryError('Identité de réception invalide')
        bounded_text(subject, 512)
        bounded_text(text)
        bounded_text(date, 128)
        if transport in self._imports:
            message = self._messages[self._imports[transport]]
            if message.email != email:
                raise BoundaryError('Identité de réception contradictoire')
            return asdict(message)
        if len(self._messages) >= self.MAX_MESSAGES:
            raise BoundaryError('Borne des messages atteinte')
        mid = f'M-{len(self._messages) + 1}'
        message = Message(mid, email, subject, text, date, transport)
        self._messages[mid] = message
        self._imports[transport] = mid
        return asdict(message)

    def message(self, mid):
        if not isinstance(mid, str) or mid not in self._messages:
            raise BoundaryError('Message inconnu')
        return asdict(self._messages[mid])

    def ticket(self, tid, email):
        if not isinstance(tid, str) or tid not in self._tickets:
            raise BoundaryError('Ticket inconnu')
        ticket = self._tickets[tid]
        if ticket['email'] != email:
            raise BoundaryError('Ticket appartenant à un autre client')
        return deepcopy(ticket)

    def propose(self, mid, fields, action='nouveau', ticket_id=None, provenance='manuel',
                technical=None):
        message = self.message(mid)
        if not isinstance(action, str) or action not in ACTIONS:
            raise BoundaryError('Suite inconnue')
        if provenance not in ('manuel', 'openrouter', 'double', 'capture'):
            raise BoundaryError('Provenance inconnue')
        if ticket_id is not None:
            self.ticket(ticket_id, message['email'])
        if action in ('complement', 'cloture') and ticket_id is None:
            raise BoundaryError('Ticket requis')
        if action == 'nouveau' and ticket_id is not None:
            raise BoundaryError('Création avec ticket existant')
        values = checked_fields(fields)
        metadata = checked_technical(technical)
        if len(self._proposals) >= self.MAX_PROPOSALS:
            raise BoundaryError('Borne des propositions atteinte')
        pid = f'P-{len(self._proposals) + 1}'
        proposal = dict(id=pid, version=1, message_id=mid, ticket_id=ticket_id,
                        email=message['email'], fields=values, action=action,
                        provenance=provenance, status='preparee',
                        technical=metadata)
        self._proposals[pid] = proposal
        return deepcopy(proposal)

    def proposal(self, pid, version=None):
        if not isinstance(pid, str) or pid not in self._proposals:
            raise BoundaryError('Proposition inconnue')
        proposal = self._proposals[pid]
        if version is not None and (type(version) is not int or version != proposal['version']):
            raise BoundaryError('Version périmée')
        return deepcopy(proposal)

    def revise(self, pid, version, fields, action):
        if type(version) is not int:
            raise BoundaryError('Version requise')
        proposal = self.proposal(pid, version)
        if proposal['status'] == 'appliquee':
            raise BoundaryError('Proposition déjà appliquée')
        if not isinstance(action, str) or action not in ACTIONS:
            raise BoundaryError('Suite inconnue')
        if ((action in ('complement', 'cloture') and proposal['ticket_id'] is None)
                or (action == 'nouveau' and proposal['ticket_id'] is not None)):
            raise BoundaryError('Suite incompatible avec la cible')
        proposal.update(fields=checked_fields(fields), action=action,
                        version=proposal['version'] + 1, status='corrigee')
        self._proposals[pid] = proposal
        return deepcopy(proposal)

    def apply(self, pid, version, action_id):
        if type(version) is not int:
            raise BoundaryError('Version requise')
        proposal = self.proposal(pid, version)
        bounded_text(action_id, 64)
        if not action_id:
            raise BoundaryError('Identité d’action requise')
        if len(self._effects) >= self.MAX_EFFECTS:
            raise BoundaryError('Borne des effets atteinte')
        action = proposal['action']
        tid = proposal['ticket_id']
        before = self.ticket(tid, proposal['email']) if tid is not None else None
        after = deepcopy(before)
        if action == 'nouveau':
            if len(self._tickets) >= self.MAX_TICKETS:
                raise BoundaryError('Borne des tickets atteinte')
            tid = f'T-{len(self._tickets) + 1}'
            after = dict(id=tid, email=proposal['email'], status='ouvert', version=1,
                         message_ids=[], fields={})
        if action != 'precision':
            after['fields'].update(deepcopy(proposal['fields']))
            if proposal['message_id'] not in after['message_ids']:
                after['message_ids'].append(proposal['message_id'])
            if before is not None:
                after['version'] += 1
            if action == 'cloture':
                after['status'] = 'ferme'
            elif action == 'complement':
                after['status'] = 'ouvert'
            self._tickets[tid] = after
        eid = f'E-{len(self._effects) + 1}'
        effect = dict(id=eid, action_id=action_id, attempt_id=f'ATT-{len(self._effects) + 1}',
                      proposal_id=pid, proposal_version=version, action=action,
                      ticket_id=tid, before=before, after=deepcopy(after))
        self._effects.append(effect)
        self._proposals[pid]['status'] = 'appliquee'
        return deepcopy(effect)

    def snapshot(self):
        return deepcopy(dict(clients=sorted(CLIENTS),
                             messages=[asdict(m) for m in self._messages.values()],
                             tickets=list(self._tickets.values()),
                             proposals=list(self._proposals.values()), effects=self._effects))
