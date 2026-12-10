# CAS02-SUPPORT — Qualification des demandes de support

## 1. À quoi sert l’application ?

Transformer un email client en **fiche de support**, puis laisser le technicien
choisir : créer un ticket, compléter une affaire, préparer une demande de
précision ou clôturer un ticket. Le technicien corrige la fiche avant d’appliquer
sa décision. Une demande de précision reste locale, **sans envoi d’email**.

Le parcours s’utilise dans un navigateur, manuellement ou avec une préparation
assistée par IA. La démonstration ci-dessous fonctionne **sans clé ni appel IA**.
Un service Python sert l’interface Svelte compilée et conserve l’état dans SQLite.

Le prototype utilise des **données fictives**, sans authentification
multi-utilisateur ni connexion à un outil de ticketing externe. Les adresses
`alice@client.example` et `bob@client.example` identifient les deux clients :
c’est une convention, pas une authentification de l’expéditeur. Une discussion
client peut contenir plusieurs affaires ; elle ne fusionne pas leurs tickets.

<a id="utilisation"></a>
<a id="préparer-des-emails-locaux-avec-go-localmail"></a>

## 2. Comment la lancer ?

**Prérequis :** Linux x86-64, Python 3.11+ avec `venv`, Node 24+ et npm dans
le `PATH`. Les commandes suivantes se lancent depuis le dossier contenant ce README.
Depuis Windows, voir le [parcours WSL2](README.windows.md).
Les ports web **8080**, SMTP **2025** et IMAP **2993** doivent être disponibles ;
ne pas démarrer une seconde instance de l’application ou du serveur mail.

**Avant le lancement :** go-localmail écoute toutes les interfaces en clair.
Utiliser un environnement isolé ou un pare-feu empêchant l’accès distant aux
ports mail. N’employer aucun compte, mot de passe ou email réel.

Créer la configuration seulement si elle est absente :

```sh
cp -n .env.example .env
```

Éditer localement `.env` pour obtenir ce profil de démonstration :

```dotenv
WEB_PORT=8080
IMAP_ENABLED=1
IMAP_LOCAL_TEST=1
IMAP_HOST=127.0.0.1
IMAP_PORT=2993
IMAP_USER=support
IMAP_PASSWORD=local-test
IMAP_MAILBOX=INBOX
OPENROUTER_ENABLED=0
```

**La copie seule ne suffit pas :** `.env.example` active actuellement OpenRouter.
Fixer explicitement `OPENROUTER_ENABLED=0`. Dans un nouveau fichier, laisser
`OPENROUTER_API_KEY` vide ; dans un fichier existant, ne pas remplacer une clé
pour cette démonstration. Préserver les autres valeurs et ne pas dupliquer les
lignes. Garder ce fichier privé (permissions `0600`). Ne jamais publier `.env`,
le charger avec `source` ou le copier dans le front.
Le service le lit au démarrage ; un changement exige un redémarrage.

Lancer les deux services :

```sh
sh run.sh
```

Le script prépare le venv, installe les dépendances, construit le front et
installe go-localmail s’il manque. **L’installation peut nécessiter Internet** ;
Node n’est pas un serveur à lancer séparément. Dix emails fictifs de
`mail_examples/preload/` sont déposés dans la boîte locale avant le démarrage web ;
`mail_examples/new/` n’est pas préchargé. La réception dans l’application reste manuelle.

Ouvrir **http://127.0.0.1:8080/**. Ne pas relancer le script pour actualiser la
page : chaque lancement réalimente la boîte mail.

En cas d’échec, vérifier les ports, le profil ci-dessus et l’erreur affichée,
sans publier les secrets. Un refus de configuration peut venir d’OpenRouter
resté activé sans clé. Si le préchargement SMTP échoue, le serveur web ne démarre
pas : ne pas tenter de recevoir avant sa réussite.

**Arrêter :** `Ctrl+C` dans le terminal du lanceur arrête les deux services.
SQLite conserve les emails importés, fiches, tickets et décisions dans
`tmp/state.sqlite3`, sans rejouer les décisions au redémarrage.
**Ne pas supprimer `tmp/`** : ce n’est pas un cache jetable ; ne pas distribuer la base.
La boîte go-localmail, elle, perd ses messages à l’arrêt. Sa réutilisation des UID
rend la réception après redémarrage non fiable avec la même base : ne pas effacer
les curseurs pour masquer cette limite.

## 3. Comment créer un premier ticket ?

1. Cliquer sur **Recevoir les emails IMAP** et attendre le bilan.
   Chaque réception examine au plus huit UID : cliquer une seconde fois pour
   parcourir les dix exemples. **Actualiser l’affichage** ne reçoit pas d’emails.
2. Choisir **alice@client.example**, puis le message
   **[NEUTRINO] Service indisponible depuis 08 h 35 - erreur 502**.
   Alice signale une erreur 502, six personnes bloquées et des commandes à valider
   avant 10 h 30. Ce sont les informations déclarées dans cet email fictif.
3. Dans **Affaire concernée**, garder **Nouvelle affaire / demande à préciser**,
   puis cliquer sur **Préparer manuellement**. Une fiche apparaît ; aucun appel
   IA n’est effectué et aucun ticket n’est encore créé.
4. Garder le titre et renseigner, par exemple :
   - **Résumé :** Alice signale une indisponibilité de NEUTRINO depuis 08 h 35.
   - **Application :** NEUTRINO.
   - **Symptôme :** page blanche avec erreur 502 Bad Gateway.
   - **Impact déclaré :** six personnes bloquées ; commandes à valider avant 10 h 30.

   Les autres champs peuvent rester à préciser.
5. Dans **Suite choisie**, sélectionner **Créer un ticket**, puis cliquer sur
   **Enregistrer les corrections**. La version de la fiche augmente et le message
   **Corrections enregistrées ; aucun effet appliqué au ticket.** apparaît.
   **Enregistrer une fiche ne crée pas de ticket.**
6. Cliquer sur **Valider et appliquer**. Le nouveau ticket apparaît sous
   **Tickets du client**, à l’état `ouvert`. Déplier l’entrée correspondante sous
   **Effets observables** : `avant` vaut `null`, `apres` contient le ticket créé.
   **C’est l’application de la décision qui crée le ticket.**

Sur un état déjà utilisé, les identifiants et tickets existants restent conservés.
Les capacités sont limitées à 32 messages, huit tickets, 16 fiches et 16 effets :
ne pas supprimer la base pour contourner une limite.

## 4. Où aller ensuite ?

- **Explorer les données :** [inventaire des vingt emails fictifs](mail_examples/README.md)
  et [email du tutoriel](mail_examples/preload/01-neutrino-service-indisponible.eml).
- **Tester le fonctionnement attendu :** [périmètre des tests](test/README.md).
  Depuis ce dossier, après installation :
  `.venv/bin/python -I -B -m unittest discover -s test -v`.
  Ces tests utilisent des doubles, des fichiers temporaires et des écoutes locales,
  sans appel distant ou payant ni lecture du `.env` ou de la base existante.
- **Lire le code :** [interface](frontend/src/App.svelte),
  [service web](web_app.py), [objets et décisions](support_domain.py),
  [préparation assistée](support_workflow.py) et [configuration](support_config.py).
- **Préparation assistée :** le [client OpenRouter](support_provider.py) propose
  une fiche que le technicien peut modifier avant d’appliquer sa décision.
