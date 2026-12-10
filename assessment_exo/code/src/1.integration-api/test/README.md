# Tests du fonctionnement attendu

Tests unitaires et d'intégration : contrats du magasin, workflow, client HTTP
sur doubles, API web locale, configuration, collecte IMAP simulée, superviseur,
diagnostics, SMTP local sur doubles, préchargement et installateur synthétique,
persistance SQLite temporaire et bornes du banc.
Le plafond de seize effets du magasin est vérifié avec des propositions et
décisions distinctes, puis refus du dépassement sans mutation d'état.

Depuis ce dossier, dans le venv de l'application :

```bash
python -I -B -m unittest discover -s . -v
```

Depuis le dossier de l'application : remplacer `-s .` par `-s test`.
Python 3.11+ et les dépendances de `requirements.txt` sont requis.
`support_e2.py` ajoute uniquement l'application au chemin d'import ;
`fixtures_mail.py` contient des messages techniques sans oracle d'audit.
Les doubles HTTP réutilisent `completion`, `fiche`, `rich`, `store` des tests
fournisseur/workflow ; les doubles IMAP restent dans les tests mail.

Aucun accès distant ou appel payant, aucune lecture du `.env` applicatif,
aucune utilisation de la base existante. Les écoutes locales et enfants Python
sont fermés après les contrôles ; fichiers synthétiques sous `/tmp/opencode`.
Les assertions de défauts volontaires ne font pas partie de cette suite.
Ces tests ne prouvent ni compatibilité mail réelle ni sécurité de production.
Ils ne sont pas automatiquement autorisés à la diffusion.
