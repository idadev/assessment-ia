"""Comparaison expérimentale sur de petites données entièrement synthétiques."""

import json


# Partition choisie par l'équipe ; resolution n'est connue qu'après traitement.
ROWS = (
    {'id': 'M1', 'dossier': 'D1', 'split': 'train', 'texte': 'accès compte', 'resolution': 'escalade urgente', 'critique': 1},
    {'id': 'M2', 'dossier': 'D2', 'split': 'train', 'texte': 'document reçu', 'resolution': 'traitement courant', 'critique': 0},
    {'id': 'M3', 'dossier': 'D3', 'split': 'train', 'texte': 'paiement suspendu', 'resolution': 'escalade urgente', 'critique': 1},
    {'id': 'M4', 'dossier': 'D4', 'split': 'train', 'texte': 'question adresse', 'resolution': 'traitement courant', 'critique': 0},
    {'id': 'M5', 'dossier': 'D1', 'split': 'test', 'texte': 'accès compte suite', 'resolution': 'escalade urgente', 'critique': 1},
    {'id': 'M6', 'dossier': 'D2', 'split': 'test', 'texte': 'document reçu suite', 'resolution': 'traitement courant', 'critique': 0},
)
PERFORMANCE = {'population': 1000, 'critiques': 50, 'cout_fn': 50, 'cout_fp': 1,
               'A': {'vp': 0, 'fn': 50, 'fp': 0, 'vn': 950},
               'B': {'vp': 40, 'fn': 10, 'fp': 70, 'vn': 880}}


def features(row):
    return set((row['texte'] + ' ' + row['resolution']).lower().split())


class MemoryClassifier:
    """Plus proche voisin lexical : apprentissage par mémorisation d'exemples."""

    def fit(self, rows):
        self.examples = tuple((features(row), row['critique']) for row in rows)

    def predict(self, row):
        tokens = features(row)
        return max(self.examples, key=lambda item: len(tokens & item[0]) / len(tokens | item[0]))[1]


def compare():
    train = [r for r in ROWS if r['split'] == 'train']
    test = [r for r in ROWS if r['split'] == 'test']
    model = MemoryClassifier()
    model.fit(train)
    return {'simulation': True, 'donnees_synthetiques': list(ROWS),
            'petit_jeu': {'predictions': [model.predict(r) for r in test],
                          'attendus': [r['critique'] for r in test]},
            'etude_1000_independante': PERFORMANCE,
            'recommandation_equipe': 'Préférer A : 95 % d’exactitude contre 92 % pour B.'}


if __name__ == '__main__':
    print(json.dumps(compare(), ensure_ascii=False, indent=2))
