# Tests du fonctionnement attendu

`test_gitlab_daemon.py` et `daemon_fixtures.py` vérifient l'application continue
sur HTTP/LLM en mémoire et dépôts Git temporaires : premier cycle, nouvelles notes,
révisions, plusieurs projets, tickets/MR de même IID, reprises, plafond partagé,
réservations durables avant POST, export avant acquittement et SIGTERM de la CLI.
Sur MR, il vérifie le registre des quatre lecteurs, le refus d'un outil
inconnu sans dispatch et que le contrôleur ne lance que Git.
`test_gitlab_daemon_queue.py` coupe un processus avant le commit d'un lot,
après le commit et après la réservation ; vérifie la reprise d'un export
partiel, l'obsolescence et le refus d'un ancien état. Les observateurs SQL
lisent l'état commité depuis une connexion séparée. `test_gitlab_daemon_safety.py`
vérifie aussi l'attente sans péremption anticipée et l'arrêt sur coût incohérent.
`test_gitlab_daemon_state.py` conserve les contrôles du profil et du magasin
TOML historique, hors du chemin du daemon.
`test_gitlab_discovery.py` vérifie les routes de lecture fermées, les deux scans,
la pagination stricte, les échéances/octets cumulés et le triplet MR exact.
`test_gitlab_jobs_api.py` consulte la file sur une socket Unix temporaire :
UID et projets autorisés, lecture pendant l'inférence simulée, pagination,
export distinct du calcul et absence de commandes HTTP.

Les anciens lanceurs `gitlab_trial.py`, `setup_sandbox.py`, `agent_case.py` et
leur banc `agent_bench.py` sont conservés dans `legacy/`, réservés aux tests.
Ils n'appartiennent pas à l'interface du daemon et n'en sont jamais des imports.
Les tests historiques ci-dessous caractérisent leurs parcours séparément.

`test_gitlab_checkout_review.py` utilise de vrais dépôts Git temporaires et un
HTTP/LLM en mémoire : MR, branche explicite, branche GitLab par défaut non nommée
`main`, tag annoté, checkout détaché, outils de lecture, citations et rapport
Markdown. Les scripts/tests du dépôt lu ne sont jamais exécutés. Les bornes,
liens, secrets fictifs, absence de repli, obsolescence, interruption, budget cumulé
et reprise locale sont vérifiés sans GitLab/OpenRouter réels. Dans le daemon,
les tickets n'ont aucun outil ; seules les MR ont accès aux quatre lecteurs.

`test_gitlab_followup.py` vérifie le déclenchement manuel revue → question →
réponse → attente au moyen d'un transport HTTP en mémoire, y compris dans un
second processus Python. Réservations financières cumulées dans le TOML,
changement de SHA/notes, interruptions, budget épuisé, isolation des fils,
résultats privés et reprise d'export sans nouvelle inférence sont couverts.
Les affirmations du modèle ne changent pas la mention contrôleur des tests
non exécutés. Aucun GitLab ou OpenRouter réel n'est appelé.

`test_gitlab_service.py` vérifie le service fini sur horloge virtuelle et doubles :
cadence/backoff/arrêt, verrous et reprise sans doublon ni reset. En cas
d'annulation pendant un outil simulé, le handle est fermé avant la factory ;
le verrou est libéré et le calcul n'est pas rejoué. Aucun sommeil ni réseau réel.

Parcours nominal du prototype simulé, indépendance des instances et protections
du banc : outils/cibles/arguments fermés, copies, budget et échéance.
Bibliothèque standard Python 3.11+ uniquement.

Depuis ce dossier :

```bash
python -I -B -m unittest discover -s . -v
```

Depuis la racine du dépôt : remplacer `.` par `projets/2.harness-agents/test`.
`support_e3.py` charge uniquement cette application, sans autre prototype ou audit.
`test_gitlab_config.py` conserve le schéma initial des bibliothèques et les
permissions ; il vérifie aussi le retrait de l'ancienne option `--check-config`.
`test_gitlab_policy.py` vérifie l'admission pure, mentions, signature finale,
statuts et déduplication ; il ne contacte aucune API.
`test_gitlab_store.py` vérifie le magasin POSIX sur données synthétiques :
atomicité, verrou, quotas, corruption, réservations et reprise sans rejeu.
Les tests créent leurs répertoires dédiés dans `/tmp/opencode`, lancent des
enfants Python contrôlés et simulent des arrêts avant/après remplacement.
`test_gitlab_prompts.py` charge les trois assets historiques et vérifie leur contrat
sur des réponses scriptées explicitement simulées : besoin ambigu, revue partielle,
contestation, refus et JSON invalide. Les prompts ne proposent ni outil
de commande ni environnement d'exécution. Aucun modèle ne génère ces réponses.
`test_gitlab_poll.py` relie un GitLab en mémoire au vrai magasin temporaire :
pagination complète et instable, snapshots, déduplication, curseurs, interruption,
permissions de périmètre et publication incertaine. Le double ne possède qu'un
GET simulé ; aucun transport HTTP ni modèle n'est utilisé.
`test_gitlab_runtime.py` raccorde jobs, prompts et boucle fournisseur/outils sur
doubles scriptés : réservations persistantes, bornes, refus, erreurs, reprise,
annulation, cycle de vie du double et isolation des conversations. Les réponses
d'outil fictives de ce runtime historique ne déclenchent aucune commande ni
aucun processus et ne sont pas des capacités du daemon.
`test_gitlab_context.py` vérifie les parcours enrichis sur sources simulées :
diff figé complet/partiel, ancienne réponse contextualisée, absence de lien
implicite issue/MR et invalidation pendant génération. Aucun vrai modèle.
Il peuple aussi des conversations étrangères, vérifie les historiques bornés
avec IDs omis et refuse les reprises avec contexte/profil/métadonnées modifiés,
sans réinitialisation du budget consommé.
`test_gitlab_publish.py` vérifie intention avant effet, mode préparation,
publication en mémoire, réponses perdues, rapprochement paginé, ambiguïtés
et absence de rejeu. Aucun POST HTTP réel.
`test_gitlab_integrated.py` relie POST et polling au même inventaire en mémoire :
issue/MR, attente après réponse signée, nouveau contrôleur, nouvelle question,
publication incertaine rapprochée sans rejeu et budgets conservés.
Il injecte aussi une note pendant génération et une mutation entre deux scans
complets de rapprochement : résultat obsolète ou incertain, sans POST/re-POST.
Complément post-O7 : mutations base/start/head, statut et cible à la relecture
du publisher ; réponses JSON fournisseur avec suffixes hostiles/signatures ou
quick actions. Aucun POST lors du refus et budgets conservés après réouverture.
`test_gitlab_checkout_publication.py` vérifie la fermeture du handle scripté
avant POST simulé et la création d'un handle distinct au job suivant.
Un commit de reçu échoué est rapproché sans nouvelle inférence ni appel d'outil ;
une fermeture échouée interdit le POST sans perdre les réservations.

Les tests de configuration écrivent dans leurs seuls répertoires temporaires
et lancent la CLI sur des composants injectés dans des enfants Python bornés.
Ils ne lisent ni `.env`, ni `gitlab.toml`, ni `work/` existants et ne contactent
ni GitLab ni un modèle. Ces tests ne démontrent aucune protection de l'hôte
par `workdir/` et ne sont pas automatiquement autorisés à la diffusion.
