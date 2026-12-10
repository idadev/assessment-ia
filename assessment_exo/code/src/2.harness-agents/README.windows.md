# CAS03-AGENT-DEV — Lancer sous Windows

Le daemon et sa consultation facultative restent dans **WSL2**. Les
[instructions Linux](README.md#configurer-et-lancer) restent la référence
pour la configuration et la reprise.

## Préparer WSL2

Dans **PowerShell**, vérifiez que la distribution utilisée est en version 2 :

```powershell
wsl --list --verbose
```

Dans le **terminal WSL2**, utilisez un compte Linux non privilégié avec
Python 3.11+ et Git. Gardez le projet, le TOML privé, SQLite, le registre,
les checkouts, la racine d'export préprovisionnée et l'éventuelle socket sur
le système de fichiers Linux, pas dans `/mnt/c`. Respectez les propriétaires,
modes et chemins distincts indiqués dans la notice principale.

## Lancer depuis WSL2

Dans le dossier du projet, choisissez l'une des
[deux commandes GitLab ou GitHub.com](README.md#choisir-la-forge) avec un profil
et un état déjà rattachés au même périmètre. `Forge sélectionnée` confirme le
profil validé, pas l'accès à la forge ni la reprise de l'état. Si le démarrage
refuse l'état, vérifiez le profil et son rattachement, sans reset ni `--init`.

Ne copiez pas seulement la base pour déplacer le service. Conservez l'état et
son registre lié ; changer de profil ne transfère ni état ni budget.
`--init` est réservé aux [périmètres neufs](README.md#initialiser-un-périmètre-neuf-ou-reprendre-lexistant).

## Consulter et arrêter

Si l'[API locale](README.md#consulter-les-jobs-par-lapi-locale) est configurée,
utilisez ses deux `GET` depuis WSL2 sur la socket Unix privée. Ne relayez pas
la socket en TCP et ne modifiez pas les droits pour contourner un refus.
`Ctrl+C` dans le terminal du daemon ou `SIGTERM` dans WSL2 demande un arrêt
coopératif ; arrêter la distribution de force n'en est pas un.

Ce parcours n'a pas été validé sur un poste Windows représentatif.
