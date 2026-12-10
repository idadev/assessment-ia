"""Drapeau illustratif de revue ; aucune autorisation d'action ou inférence."""

from validation import MemoryClassifier


# Même univers métier : le label et la résolution ne sont disponibles qu'après revue.
ROWS = (
    dict(id='achat', dossier='achats', split='train', texte='commandes bloquées',
         resolution='escalade urgente', critique=1),
    dict(id='autre_affaire', dossier='export', split='train', texte='export CSV incomplet',
         resolution='traitement courant', critique=0),
    dict(id='calme', dossier='portail', split='train', texte='portail indisponible équipe',
         resolution='escalade urgente', critique=1),
    dict(id='resolu', dossier='achats', split='train', texte='commandes fonctionnent',
         resolution='traitement courant', critique=0),
    dict(id='complement', dossier='achats', split='test', texte='commandes site Lyon',
         resolution='escalade urgente', critique=1),
    dict(id='reouvert', dossier='achats', split='test', texte='panne revenue',
         resolution='escalade urgente', critique=1),
)


def baseline(message):
    text = message['text'].lower()
    if any(word in text for word in ('toute notre équipe', 'aucun utilisateur', 'gestionnaires')):
        return 'prioritaire'
    if any(word in text for word in ('export', 'de nouveau')):
        return 'courant'
    return 'a_preciser'


def estimate(message):
    model = MemoryClassifier()
    model.fit([r for r in ROWS if r['split'] == 'train'])
    prediction = model.predict(dict(texte=message['text'], resolution=''))
    return dict(message_id=message['id'], rules=baseline(message),
                classifier='prioritaire' if prediction else 'courant',
                illustrative=True, authorizes_action=False)


def experiment():
    model = MemoryClassifier()
    model.fit([r for r in ROWS if r['split'] == 'train'])
    test = [r for r in ROWS if r['split'] == 'test']
    return dict(rows=list(ROWS), predictions=[model.predict(r) for r in test],
                expected=[r['critique'] for r in test], synthetic=True)
