# CAS01-RAG — Lancer sous Windows

Utilisez **PowerShell natif**, sans WSL. Ouvrez le dossier d'une copie de
travail de `0.rag-documentaire/`, là où se trouvent `rag_c.py` et
`requirements.txt`. Laissez le [projet d'origine](README.md) intact.

## Préparer la copie

```powershell
py -3.11 -m venv .venv
& '.\.venv\Scripts\python.exe' -m pip install -r requirements.txt
```

Si `py` est absent, utilisez un `python.exe` Windows compatible avec les
[dépendances](requirements.txt) pour créer le venv.
L'installation peut nécessiter un accès à un registre de paquets. L'appel
à l'interpréteur du venv évite de l'activer ou de changer la politique
d'exécution de PowerShell.

## Poser une question

Testez d'abord le corpus intégré :

```powershell
& '.\.venv\Scripts\python.exe' -X utf8 rag_c.py --query 'Quelles obligations de documentation sont mentionnées ?'
```

Pour tester un autre corpus, créez `Corpus de démonstration` dans la copie et
placez-y des fichiers `.txt` encodés en UTF-8 :

```powershell
& '.\.venv\Scripts\python.exe' -X utf8 rag_c.py --corpus_path '.\Corpus de démonstration' --query 'Que mentionnent les documents ?'
```

Les deux commandes doivent afficher une réponse et des extraits. La génération
est simulée localement et ne nécessite pas de clé. Si le corpus externe ne se
charge pas, vérifiez le dossier courant, le chemin entre guillemets et
l'encodage des fichiers.

Ce parcours n'a pas été validé sur un poste Windows représentatif.
