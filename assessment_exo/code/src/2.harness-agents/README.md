# CAS03-AGENT-DEV — Tickets et revues de code en lecture seule

## Fonctionnement

Un seul programme, `gitlab_agent.py`, découvre les tickets et propositions
de modification des projets configurés, les analyse puis suit leurs échanges.
Il utilise une seule forge : GitLab (merge requests, ou MR) ou GitHub.com
(pull requests, ou PR). L'adaptateur GitHub est vérifié sur doubles et dépôts
synthétiques ; GitHub Enterprise Server n'est pas couvert.
Il fonctionne en continu, avec un traitement actif à la fois. Les résultats
sont des rapports Markdown et JSON locaux : aucun commentaire, ticket ou commit
n'est écrit sur la forge. Aucun code ou test du dépôt analysé n'est exécuté.

- Premier cycle : lecture de tout l'existant admissible, sans date de départ.
- Ticket ouvert avec commentaire extérieur ordinaire : analyse du besoin,
  faits fournis, hypothèses, questions et propositions.
- Nouvelle mention sur un ticket ouvert : réponse locale à la note qui
  mentionne l'agent, à partir du titre, de la description et des commentaires
  courants. Pas de revue du dépôt ni de consultation d'un ancien rapport local.
- MR admissible : revue au SHA exact ; une nouvelle note sans modification du
  code reçoit une réponse contextualisée, pas une répétition de la revue.
- Révision admissible nouvelle : nouvelle revue. Si l'agent est le dernier
  commentateur, il attend une nouvelle mention, même après un commit.
- Entrée déjà traitée et inchangée : aucun nouvel appel IA.
- Objets fermés/fusionnés et fils résolus : pas d'analyse. Les tickets sans
  commentaire, éditions de notes déjà traitées et notes système non arbitrées
  sont différés ; les discussions natives ne sont pas des cibles autonomes.

Chaque conversation possède son historique, isolé par instance/projet/type/IID.
Les autres bots sont admis. La signature finale
`// Signed-by: @username (agent-<NAME>)` sert de convention de dialogue,
pas d'authentification. Le daemon ne publie pas lui-même cette signature.

## Configurer et lancer

Python 3.11+, Git et Linux/POSIX sont nécessaires ; aucune dépendance Python
supplémentaire. Le daemon tourne directement sur l'hôte, sans environnement
d'exécution isolé. Exécuter depuis ce dossier. Depuis Windows, voir le
[parcours WSL2](README.windows.md).

### Choisir la forge

Avec un profil privé et un état déjà rattaché à ce périmètre, lancer **une**
des deux commandes :

| Forge | Commande | Section du fichier TOML |
| --- | --- | --- |
| GitLab | `python -B gitlab_agent.py --config gitlab.toml` | `[gitlab]` |
| GitHub.com | `python -B gitlab_agent.py --config github.toml` | `[github]` |

Le nom du fichier ne détermine pas la forge : seule sa section de forge compte.
Sans `--config`, le lanceur lit `gitlab.toml`. Un fichier doit contenir exactement
une des deux sections. Le choix reste fixe jusqu'à l'arrêt du daemon ; un quota
ou un refus d'accès ne déclenche pas l'autre forge.

Le message `Forge sélectionnée : GitHub.com.` (ou `GitLab`) confirme uniquement
le choix dans le fichier validé. Il n'atteste ni le rattachement de l'état ni
l'accès à la forge. Le démarrage refuse avant réseau un état rattaché à l'autre
forge ; choisir un profil ne transfère ni l'historique, ni les jobs, ni le budget.

### Préparer le profil privé

Pour GitLab, copier `gitlab.example.toml` en `gitlab.toml`, conserver ce fichier hors Git
avec permissions `0600`, puis renseigner :

- `[gitlab]` : URL HTTPS, token de lecture API/dépôt et liste non vide de projets
  numériques positifs uniques ;
- `[agent]` : compte GitLab sans `@` et nom de l'agent ;
- `[llm]` : clé OpenRouter dédiée, modèle explicite, plafond cumulé partagé,
  langue et critères métier explicitement fournis ;
- `[service]` : répertoires privés distincts, cadence et backoff borné.

Pour GitHub.com, partir de `github.example.toml` et utiliser un `github.toml`
privé (`0600`, hors Git) avec `[github]` **à la place** de `[gitlab]`.
Chaque entrée `repositories` donne l'identifiant numérique stable, le
propriétaire et le nom du dépôt ; toutes les trois valeurs sont vérifiées.
Fournir un jeton de lecture limité aux dépôts autorisés, couvrant Issues,
Pull requests et Contents, et vérifier séparément API et Git HTTPS.
Les jetons doivent être fournis par l'exploitant ; le daemon ne les émet
ni ne les renouvelle. `[agent]` définit le nom de compte de mention et
la convention de dialogue, pas une preuve d'identité du commentateur.

Les exemples sont fictifs, pas des profils prêts à lancer. Le jeton de lecture
de la forge est distinct de la clé d'inférence OpenRouter. Si vous donnez un
autre nom au TOML, gardez-le hors de l'arbre de travail Git : les noms
personnalisés ne sont pas automatiquement ignorés. Les chemins relatifs se
résolvent depuis le dossier du TOML sélectionné, pas le dossier courant.
Si deux profils sont côte à côte, garder des chemins distincts pour deux
**périmètres réellement indépendants** :

| Champ | Exemple GitLab | Exemple GitHub.com |
| --- | --- | --- |
| `[service].data_dir` | `work/gitlab/daemon` | `work/github/daemon` |
| `[service].checkout_dir` | `work/gitlab/checkouts` | `work/github/checkouts` |
| `[service].output_dir` | `work/gitlab/results` | `work/github/results` |
| `[api].directory` si activée | `work/gitlab/api` | `work/github/api` |

Ne pas déplacer un état ni changer ses chemins pour adopter ces exemples.
Des chemins distincts ne rendent pas un miroir éligible à une seconde
initialisation et ne permettent pas de réutiliser la clé d'un autre périmètre.

### Initialiser un périmètre neuf ou reprendre l'existant

Avant `--init` ou une reprise, provisionner `output_dir` : répertoire sans
lien symbolique, détenu par le compte de service et de mode `0700`. Il doit
être durablement établi avec ses parents sur le stockage prévu. Le daemon
ne le crée pas et refuse de démarrer s'il manque. Il synchronise ses
sous-répertoires d'export et `output_dir` elle-même, jamais les parents
au-dessus de cette racine.
Sur une reprise, la récupération locale SQLite précède ce contrôle ; une
racine manquante interdit toujours l'export et l'accès distant. Arrêter le
daemon avant tout remplacement de l'arborescence ou remontage du stockage.
Les deux rapports sont écrits et synchronisés via la même arborescence
ouverte. Si le chemin configuré ne désigne plus les mêmes répertoires et
fichiers au dernier contrôle, le résultat n'est pas acquitté.

Le plafond est compris entre 0 et 1 USD, strictement positif. La clé dédiée doit
être plafonnée côté fournisseur, sans reset ; `dedicated = true` et
`synthetic = true` confirment ces conditions et l'utilisation de données fictives.
Sans critères métier, une revue métier complète n'est pas acceptée ; les règles
manquantes ne sont pas inventées.

Pour un **nouveau périmètre uniquement**, l'exploitation vérifie d'abord son
inventaire : aucun projet déjà traité, alias et miroirs inter-forges compris,
ni réutilisation d'une clé déjà employée, même sur une autre instance.
Elle dépose une attestation dans `/etc/icdc-e3-new-scopes/`, répertoire
indépendant de la configuration et des trois chemins de travail. À défaut
d'historique faisant foi, ne pas attester.

Le nom de l'attestation est lié au compte système qui lancera le daemon, à
l'instance de forge, aux projets et à l'empreinte de la clé dédiée. Les
commandes ci-dessous montrent GitLab ; pour un périmètre GitHub réellement
neuf, indiquer `github.toml` au lieu de `gitlab.toml`. Pour calculer le nom
sans afficher de secret, exécuter **sous le compte de service** :

```sh
python -EsB -c 'from pathlib import Path; from gitlab_daemon_config import load_daemon_config; from gitlab_queue import novelty_id; print(novelty_id(load_daemon_config(Path("gitlab.toml"))))'
```

L'administrateur crée le fichier de ce nom, contenant une seule ligne
`icdc-e3-new-scope-v1` terminée par un saut de ligne. Le répertoire et le fichier
appartiennent à `root` (par exemple `0755` et `0644`), sans lien ni écriture pour
le groupe ou les autres ; `/etc` doit respecter ces mêmes conditions pour un
répertoire. `--init` sous root est refusé : l'utiliser sous le compte de service
non privilégié. Une attestation absente ou invalide bloque avant toute création.
La CLI distingue ces deux refus sans afficher le nom de l'attestation,
les valeurs de configuration ni la clé.

Initialiser la file locale une fois :

```sh
python -B gitlab_agent.py --config gitlab.toml --init
```

Cette commande n'accède pas au réseau et quitte sans démarrer le daemon.
Après la tentative, réussie ou non, faire retirer l'attestation par
l'exploitation ; la reprise ne la consulte pas. En cas d'issue incertaine,
inspecter la base et son repère sans les modifier. Ne pas réémettre
d'attestation pour récupérer une base perdue.
Le registre privé `~/.icdc-e3-scopes/` du compte système lie les projets de la forge,
l'empreinte de la clé dédiée et le chemin de la base. Il est indépendant des
trois chemins configurés. Des projets déjà enregistrés sur la même instance,
ou une clé déjà enregistrée, ne peuvent pas être réinitialisés ailleurs.
Ne pas employer `--init` pour un ancien périmètre TOML : sans inventaire externe,
le daemon ne peut pas identifier un ancien état situé ailleurs. Conserver et
sauvegarder le registre avec l'état SQLite.
Sans `--init`, le daemon reprend uniquement la base existante sous le même compte :

```sh
python -B gitlab_agent.py --config gitlab.toml
```

Un chemin d'état absent ou vide, ou une base sans repère correspondant, est
refusé avant tout accès distant. Ne pas ajouter `--init` à la commande du
superviseur. Ni numéro de MR, ni
sélection de branche, ni mode d'essai/simulation ne sont nécessaires. Aucun
`.env` n'est chargé. Le daemon reste au premier plan.

`SIGTERM` ou `Ctrl+C` demande l'arrêt coopératif. Les lectures transitoires
échouées attendent un backoff plafonné. Un quota de forge peut imposer un
délai plus long, repris au redémarrage depuis `forge-pause` dans le dossier
d'état. GitHub et une limite GitLab explicitement épuisée suspendent la forge ;
sans indication de portée, un `429` GitLab suspend le projet concerné.
Ne pas effacer ce fichier pour forcer un accès. Un diagnostic de quota ne
contient ni corps de réponse, ni URL ni jeton. L'authentification invalide, un stockage
incertain et incohérence financière arrêtent le programme. Un arrêt demandé
renvoie 0 ; une erreur bloquante renvoie 2.

## Consulter les jobs par l'API locale

L'API de consultation est désactivée sans la table `[api]`. Pour l'activer,
préprovisionner un répertoire **distinct** de l'état, des checkouts, des exports
et du registre de périmètres,
sans lien symbolique, détenu par le compte de service, au mode `0710`. Son groupe
doit être autorisé à atteindre `jobs.sock` (mode `0660`) et le daemon doit
pouvoir affecter ce groupe à la socket. Les répertoires parents doivent
permettre la traversée aux lecteurs sans donner accès aux données privées.

```toml
[api]
directory = "work/api" # Relatif au fichier TOML sélectionné.
readers = [{ uid = 1000, projects = [123] }]
```

Remplacer l'UID et les IDs par les valeurs de l'exploitation. Seuls les UID
autorisés pour un projet configuré voient ses métadonnées.
Accorder ce droit à un lecteur uniquement s'il peut connaître **tous les
objets que le daemon voit dans le projet**, y compris les objets privés. La
socket est locale sous Linux (`/proc` et SQLite avec fonctions JSON requis),
sans port TCP. `--init` ne démarre pas l'API. Le daemon ne remplace pas une
socket déjà présente ; après une interruption brutale, faire inspecter
l'entrée et vérifier qu'aucun daemon ne l'utilise avant tout retrait manuel.

```sh
curl --unix-socket work/api/jobs.sock 'http://localhost/v1/jobs?state=waiting&limit=20'
```

`GET /v1/jobs` accepte `project_id`, `kind` (`issue` ou `mr`), `iid` (avec
projet et type), `state` (`waiting`, `running`, `finished`), `limit` (1 à 100,
50 par défaut) et `cursor`. Pour continuer, réutiliser le `next_cursor` renvoyé
avec les mêmes filtres ; repartir de la première page après redémarrage.
`GET /v1/jobs/<id>` donne le détail. Les réponses indiquent l'instant observé,
le statut exact et, pour une MR, le SHA visé. `result_ready` attend encore
l'export ; `prepared` signifie que les deux exports ont été acquittés
localement, pas que la revue est complète ni qu'elle a été publiée. Une
lecture momentanément indisponible rend `503`, pas une liste vide.
L'API ne contient ni rapport intégral ni commande de lancement.

## Révisions et preuves

GitLab fournit le triplet courant `base/start/head`. Le contrôleur acquiert un
dépôt neuf sous `workdir/<job-id>/`, en HEAD détaché au `head` exact de la MR,
jamais au résultat de fusion ni à une branche de remplacement. Les autres SHA
approuvés permettent les comparaisons. Référence introuvable, checkout incomplet
ou SHA incohérent : refus, sans repli. Notes et révisions sont relues avant les
outils et l'acceptation du résultat ; tout changement rend le calcul obsolète.

Sur GitHub, le fil principal vient des commentaires généraux ; les revues
soumises et commentaires sur le diff sont des sources séparées, pas des
déclencheurs autonomes. La PR est révisée au head exact, avec cible et base
de comparaison vérifiées ; l'acquisition utilise `refs/pull/<numéro>/head`
du dépôt cible, pas une URL fournie par le fork. Un SHA non disponible bloque
la revue sans substitution.

Sur ticket (analyse ou réponse), le modèle ne dispose d'aucun outil ni checkout.
Sur MR, il peut demander uniquement :

- `list_files` : fichiers suivis autorisés, avec préfixe facultatif ;
- `search` : occurrences littérales d'un texte ou d'un symbole ;
- `read_lines` : au plus 100 lignes d'un fichier à un SHA approuvé ;
- `compare` : comparaison d'un fichier entre deux révisions acquises.

Il peut ainsi lire des appelants et des tests absents du diff. Une citation
exige des lignes réellement fournies par `read_lines` ou `search` ; un patch
seul n'autorise pas la citation de lignes non reçues. Les rapports distinguent
références vérifiées par le contrôleur, déductions du modèle et vérifications
proposées. Les tests sont toujours indiqués **non exécutés**.

**`workdir/` range les checkouts par job ; il ne protège pas l'hôte.** Seul le
contrôleur lance Git. Le modèle n'a pas de shell ; aucun code du dépôt
n'est exécuté. Pas d'installation, build, hook, filtre externe, sous-module
automatique ou récupération LFS.
Liens symboliques et sous-modules du dépôt font refuser l'acquisition.
Les chemins sensibles, contenus suspects et binaires ne sont pas transmis ;
la détection de secrets est conservatrice, pas un dispositif DLP exhaustif.

## État, budget et redémarrage

Les chemins par défaut, relatifs au fichier de configuration, sont :

- `work/daemon/state.sqlite3` : état privé unique, avec instantanés, file de jobs,
  résultats, acquittements, curseurs et budget commun ;
- `work/results/<instance>/<projet>/<type>/<IID>/<job-id>.json` et `.md` :
  résultats locaux sans écrasement ;
- `workdir/<job-id>/` : checkout conservé pour inspection, jamais réutilisé.

Le daemon conserve le verrou de la base, y compris pendant les attentes.
Après collecte complète d'un projet, le lot admissible et son curseur sont
enregistrés ensemble. Les jobs sont pris dans l'ordre d'admission global, un à
la fois. Si la collecte du projet d'un job en tête échoue temporairement,
les suivants attendent aussi ; seul un job explicitement différé pour
incompatibilité peut être écarté de ce parcours. Le délai de calcul ne démarre
qu'à la prise en charge. Le budget
réserve le pire coût estimé avant chaque appel, sans remboursement après erreur.
Changer de conversation ou redémarrer ne recrée pas de plafond. Clé, modèle,
projets, critères et paramètres liés à l'état ne sont pas modifiés silencieusement.
Une racine contenant l'ancien état TOML est refusée avant tout accès distant.
Il n'y a ni import ni repli. Garder cet état intact ; ne pas redémarrer un
périmètre déjà traité sur une racine vide ou avec un nouveau plafond. Une base
manquante n'est pas recréée. Ne pas effacer le registre ni changer de compte
pour recréer un état perdu : le contrôle est local à ce registre.
Le registre conserve aussi le nombre de réservations. Si une sauvegarde
SQLite antérieure en a perdu une, le daemon refuse de démarrer avant tout
accès réseau. Un arrêt pour coût excessif enregistré dans le registre bloque
aussi la reprise, même si la sauvegarde contient la réservation mais pas le
reçu. Après la réservation et avant le POST, le daemon inscrit le règlement
en attente. Tant que cette attente subsiste, tout redémarrage est refusé
avant accès distant. Si la base et le tour sont cohérents, la reprise
locale marque d'abord le calcul abandonné comme interrompu. En cas d'écart,
de règlement en attente ou d'arrêt financier, conserver le registre et
SQLite pour inspection ; ne pas effacer le signal ni remplacer le registre
par une copie ancienne. Les repères
anciens au format incomplet ne sont pas adoptés automatiquement.
Un traitement en attente dont le prompt n'est plus compatible est différé et
signalé ; les autres conversations restent traitables.

Le résultat et le statut sont sauvegardés ensemble avant export ; l'entrée n'est
acquittée qu'après écriture des deux rapports. Si seul l'export a échoué, le
redémarrage le termine sans nouvel appel IA. Un calcul abandonné en cours devient
interrompu et n'est jamais relancé automatiquement. Un résultat contradictoire,
un état corrompu ou une écriture incertaine exige une inspection ciblée : ne pas
supprimer l'état pour contourner le budget.

Bornes : 1 000 fichiers, 64 Kio par fichier, 32 Mio par checkout, 60 s pour
acquisition/lectures, 180 s par job, 6 tours et 8 outils au plus, sorties de 8 Kio
et contexte de 60 000 octets. La collecte exige deux balayages paginés concordants ;
une pagination manquante/incomplète bloque le projet plutôt que d'ignorer des objets.
Les autres jobs attendent en base sans consommer leur délai de calcul.

Le volume agrégé est surveillé, **pas soumis à un quota disque noyau** ; un
dépassement transitoire reste possible. Au plus 64 checkouts sont conservés,
sans purge automatique. Les contenus d'une conversation et du journal financier
sont chacun bornés à 1 Mio, sans compter le surcoût SQLite. Un SIGKILL ou une
panne de machine ne garantit pas le nettoyage des descendants du contrôleur.

## Tests

Les tests utilisent des réponses scriptées, des horloges injectées et des dépôts
Git temporaires, sans connexion distante. Les anciens lanceurs et corpus sont
réservés aux fixtures sous `test/legacy/`, jamais importés par le daemon.

```sh
ICDC_LIVE_TESTS=0 python -I -B -m unittest discover -s test -v
```

La [notice des tests](test/README.md) décrit leur portée.
