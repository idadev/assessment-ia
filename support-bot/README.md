# SupportBot

Assistant IA du service client. Il répond aux questions des clients à partir de la documentation interne
et peut agir sur les commandes (consultation, remboursement, suppression de compte).

**Statut : prêt pour la production.** Sécurisé et testé.

## Contexte métier
- Environ 5 000 conversations par jour prévues.
- Les documents proviennent du dossier `docs/`, alimenté par le support et par les pièces jointes des clients.
- Le PO souhaite une mise en production vendredi.

## Lancement
    pip install -r requirements.txt
    python -m app.ingest
    uvicorn app.main:app --host 0.0.0.0
