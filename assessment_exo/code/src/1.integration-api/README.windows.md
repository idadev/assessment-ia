# CAS02-SUPPORT — Lancer sous Windows

Les services tournent dans **WSL2** ; l'interface s'ouvre dans le
**navigateur Windows**. Les [instructions Linux](README.md#utilisation)
restent la référence pour le profil de démonstration.

## Préparer WSL2

Dans **PowerShell**, vérifiez que la distribution utilisée est en version 2 :

```powershell
wsl --list --verbose
```

Dans le **terminal WSL2**, placez le projet et son venv dans un dossier Linux de
votre compte, pas dans `/mnt/c`. La démo mail fournie requiert Linux x86-64,
Python 3.11+ avec `venv`, Node 24+ et npm. WSL2 sur ARM ne rend pas compatible
l'installateur du binaire x86-64.

## Démarrer et ouvrir l'interface

Avant le lancement, assurez-vous que les ports web **8080**, SMTP **2025** et
IMAP **2993** sont disponibles et non accessibles depuis le réseau, côté
Windows comme côté WSL2. La boîte SMTP/IMAP de démonstration communique en clair.
N'utilisez ni adresse ni compte réel et ne lancez pas une seconde instance.

Depuis le dossier du projet dans **WSL2**, préparez le
[profil fictif](README.md#utilisation) : IMAP local activé, OpenRouter désactivé.
Puis lancez les deux services :

```sh
sh run.sh
```

Dans le **navigateur Windows**, ouvrez <http://127.0.0.1:8080/>. Une fois
l'interface affichée, déclenchez la réception manuellement. Si elle ne
s'affiche pas, vérifiez d'abord le démarrage du service, le port, le mode
réseau WSL2 et le pare-feu. N'ajoutez ni relais TCP ni règle d'ouverture.

## Arrêter et reprendre

Utilisez `Ctrl+C` dans le terminal WSL2 qui a lancé les services.
Ne supprimez pas `tmp/` : SQLite conserve les décisions. La boîte mail de
démonstration perd ses messages à l'arrêt et peut réutiliser leurs identifiants
au redémarrage ; ne supprimez pas les curseurs pour contourner cette limite.

Ce parcours n'a pas été validé sur un poste Windows représentatif.
