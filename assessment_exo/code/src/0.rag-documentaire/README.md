# Audit & Critique (RAG) | Script de référence (fonctionnel)

## Objectif
Ce dépôt contient un prototype RAG minimaliste permettant d’interroger un corpus de textes (réglementaires / financiers) et de produire une réponse en français accompagnée de citations (extraits des passages retrouvés).

**Important :** le code est volontairement propre et exécutable, mais comporte des choix **méthodologiques discutables** destinés à un exercice d’**audit & critique**.  
L’objectif de l’exercice n’est pas de “corriger” en ajoutant des outils, mais de **critiquer scientifiquement** : hypothèses, failles conceptuelles, protocoles d’évaluation.

## Structure
- `rag_c.py` : point d’entrée CLI.
- `rag/` : modules du pipeline (chargement, chunking, embeddings, index, prompting, LLM stub, évaluation, pipeline).

## Installation
```bash
python -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt

## Exécution avec Corpus jouet intégré
python rag_c.py --query "Quelles obligations de documentation sont mentionnées ?"

## Exécution avec Corpus local
python rag_c.py --corpus_path ./mon_corpus_txt --query "Quelle est la règle applicable à ..."