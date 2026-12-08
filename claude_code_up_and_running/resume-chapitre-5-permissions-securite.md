# Résumé – Chapitre 5 : Permissions, sécurité et frontières de confiance

> Le chapitre 4 a transformé le lyrics-trainer d'une « niche à chien » en « cabane » (état, tests, mémoire de projet, gestion du contexte). Question suivante : **avant que Claude Code modifie quelque chose qui compte, qu'a-t-il le droit de faire ?**

Les permissions semblent un détail administratif ; en travail agentique, **elles font partie de la conception**. Elles déterminent ce que Claude Code peut inspecter, modifier, exécuter, contacter, et quand il doit s'arrêter pour demander.

Par défaut, Claude Code est **conservateur** : lire et explorer = peu de friction ; éditer, lancer des commandes shell, contacter l'extérieur = permission requise (sauf pré-approbation). Cette friction ralentit le moment exact où **une suggestion devient une action**, mais peut rendre fou dans une boucle test-correction. La tentation est de tout couper ; la bonne réponse est de **décider où placer les portes**.

Deux exemples : le **lyrics-trainer** (brièvement : branche d'abord + test navigateur répétable) et une **petite appli météo Flask**, qui touche le web, parse des entrées utilisateur, gère des dépendances et utilise une clé d'API externe. **Les enjeux dépassent largement le nombre de fichiers.**

---

## 1. La permission fait partie de la conception

Claude Code = **un harnais autour d'un modèle**. Le modèle raisonne ; le harnais fournit espace de travail, outils, mémoire, intégrations et portes de permission. Sans outils, il conseille ; avec, il agit. **La question de sécurité commence à cette frontière.**

Trois requêtes, trois **contrats de confiance** différents :
1. « Lis cette appli Flask et dis-moi où manque la validation » → observation, lecture seule.
2. « Ajoute la validation » → éditions.
3. « Installe ce qu'il faut, ajoute la validation, lance l'appli, pousse la branche quand les tests passent » → dépendances, exécution, démarrage de processus, tests **et publication**.

Un développeur humain sent ces différences par l'expérience douloureuse de la prod ; **un agent ne ressent rien**, il s'appuie sur les frontières qu'on lui donne. Chaque demande de permission marque l'endroit où le plan quitte le modèle pour toucher la machine, les fichiers ou un autre système.

**Mode d'échec : approuver par réflexe.** Quand on ne lit plus les demandes, le système de permissions devient **du théâtre**.

---

## 2. Quand les demandes deviennent du bruit

**Analogie RGPD :** après quelques dizaines de bandeaux cookies, tout le monde clique « Accepter » (ou « Refuser ») sans réfléchir, ce qui annule le but de l'avertissement. C'est la **fatigue des permissions**. Trop de demandes dans Claude Code produisent le même effet… jusqu'au passage en mode bypass par frustration.

Chiffres d'Anthropic : les utilisateurs approuvent **~93 % des demandes**, et plus ils en voient, moins ils supervisent chacune. Après la dixième listage de répertoire inoffensif, la onzième demande ne ressemble plus à une frontière de sécurité.

**Toutes les demandes ne se valent pas.** Habitudes de l'auteur :
- lecture seule (`git status`, lister un répertoire) → approbation automatique ;
- modification de fichiers sur une branche jetable → généralement approuvé ;
- **ce qu'il relit vraiment** : ce qui est poussé sur un dépôt public, ou les changements importants d'une API utilisée par d'autres.
- **Plus c'est public ou difficile à annuler, plus ça mérite réflexion.**

Distinction clé : **faire confiance à une forme de commande** ≠ **faire confiance à toute la tâche**. On peut approuver `git status` quasi automatiquement sans approuver toute commande shell de la session.

Le **mode auto** réduit cette fatigue (classifieur avant exécution) mais ne supprime pas le problème de conception. **Si un workflow génère tant de demandes qu'on ne les lit plus, c'est un signal** : il faut des frontières plus fortes (branche, worktree jetable, règles allow plus étroites, règles deny explicites, sandbox, tâche plus petite). **Objectif : que la demande rare soit la demande significative.**

---

## 3. L'échelle d'escalade

Partir de **la plus petite autorité** qui répond à la question actuelle, et ne monter que si le travail l'exige :

1. Lire le projet.
2. Proposer un plan.
3. Éditer des fichiers dans l'arbre de travail.
4. Lancer des vérifications locales connues.
5. Installer ou mettre à jour des dépendances.
6. Accéder au réseau.
7. Toucher aux credentials ou secrets.
8. Modifier l'historique du dépôt ou publier.
9. Déployer, migrer, acheter, supprimer ou affecter le monde extérieur.

Tous les projets n'utilisent pas tous les échelons (une SPA statique n'a pas de secrets, un refactoring local pas de réseau, une passe de doc juste lecture + édition + `git diff`).

**Discipline : savoir sur quel échelon on est avant que l'agent ne monte.** Prompt d'ouverture recommandé : inspecter en lecture seule et dire ce qu'il faut lire, ce qu'il compte modifier, quelles commandes il prévoit, et si une étape nécessite réseau, credentials, publication git ou services externes ; **rien d'écrit avant approbation du plan**.

- Lyrics-trainer : lecture de quelques fichiers, édition de la navigation et des tests, `npm test`, **aucun réseau, secret, déploiement ou publication**.
- Appli météo : plus large, avec **une frontière externe** (client météo). Même petite, sa **surface de confiance** est réelle.

**Surface de confiance** = partout où les actions de l'agent peuvent affecter quelque chose au-delà du texte qu'il édite : fichiers, commandes, dépendances, réseau, secrets, dépôts, bases de données, déploiements, autres personnes.

> Claude Code peut être excellent dans une surface de confiance qu'on comprend. Il peut aussi **franchir très vite une frontière qu'on a oublié de nommer**.

---

## 4. Les modes sont des choix de workflow

| Mode | Comportement | Quand l'utiliser |
|---|---|---|
| **default** | Lit et explore ; demande avant d'éditer, de lancer certaines commandes ou des appels risqués | Découverte d'un projet, code sensible, revue action par action |
| **acceptEdits** | Crée/édite les fichiers du répertoire de travail sans demander + quelques commandes fichiers courantes ; le reste demande toujours | Quand on est prêt à relire le diff après coup |
| **plan** | Lit, explore, propose sans éditer | Quand on ne sait pas encore quoi changer |
| **auto** | Pas de demandes ordinaires ; un **classifieur séparé** bloque les actions destructives, hors demande, dictées par du contenu hostile ou visant une infra inconnue. Preview de recherche avec prérequis | Direction claire, environnement adapté, revue prévue ensuite |
| **dontAsk** | Refuse tout ce qui n'est pas déjà autorisé | Automatisation verrouillée, checks type CI |
| **bypassPermissions** (= `--dangerously-skip-permissions`) | Saute toutes les demandes | **Uniquement en environnement isolé et jetable** (conteneur, VM, devcontainer, worktree sans secrets ni accès prod) |

**Pas de hiérarchie morale** : `acceptEdits` n'est pas imprudent, `plan` n'est pas de la procrastination. Le bon mode dépend de la tâche, du code et de ce qui est en jeu.

Habitude recommandée au quotidien :
- `plan` ou `default` quand le problème est flou ;
- `acceptEdits` pour des changements locaux qu'on relira avec `git diff` ;
- `auto` quand la direction est claire et l'environnement approprié, avec revue ensuite ;
- `dontAsk` pour l'automatisation contrainte ;
- `bypassPermissions` pour les environnements isolés ou les longues tâches, **pas par confort dans son arbre de travail principal**.

Le mode n'est pas un réglage fixé une fois : **on en change selon la tâche et les enjeux**.

---

## 5. Le mode auto n'est pas un pilote automatique

Expérience de l'auteur **bien meilleure que prévu** : il recourt beaucoup moins à son script `cc_yolo` (bypass). Le classifieur bloque notamment déploiements prod, migrations, suppressions massives, force push, changements d'infra larges, téléchargement + exécution de code, envoi de données sensibles vers des endpoints inattendus.

> Comme **une bonne ceinture de sécurité** : agaçante au début, on s'y habitue, et elle évite de traverser le pare-brise. Mais **une ceinture n'est pas un chauffeur.**

Le mode auto ne connaît ni vos priorités métier, ni votre fenêtre de release, ni vos engagements clients, ni la raison privée pour laquelle une branche ne doit pas encore être poussée, **sauf si c'est explicite**.

Pourquoi il peut être plus sûr qu'un mur de demandes : **la fatigue est réelle**. Si on accepte 19 demandes routinières sans réfléchir, la 20e n'est pas relue avec soin. Le bon objectif est **le routage de l'attention** : laisser passer le travail à faible risque dans des frontières claires, et faire s'arrêter l'humain quand une action est destructive, visible de l'extérieur, coûteuse ou difficile à annuler.

**Détail utile :** les limites énoncées dans la conversation (« ne pousse pas », « attends ma revue avant de déployer ») sont traitées par le classifieur comme **signaux de blocage**.

**Mais la conversation est plus fragile que la configuration** : une limite dite en chat peut être perdue par compaction, résumé ou dérive de session. **Si elle doit tenir, la mettre dans une règle deny**, les settings projet/managés, un script ou les permissions d'infra. **Utiliser les deux** :
- la prose dit l'intention (« tu peux éditer et lancer les tests sur cette branche ; ne pousse pas, ne déploie pas, ne migre pas, ne touche pas aux secrets, ne contacte pas d'API externes ; si tu penses que c'est nécessaire, arrête-toi et explique ») ;
- le fichier de settings donne au harnais **quelque chose à faire respecter** (deny sur `git push`, `curl`, `wget`, lecture de `.env`, `.env.*`, `secrets/**`).

Rappel : `Bash(...)`, `Read(...)`, `Edit(...)`, `WebFetch(...)` sont des noms d'outils Claude Code ; chaque règle nomme un outil et éventuellement une forme plus étroite d'appel.

---

## 6. Listes allow / deny et forme d'une règle

Configuration via `/permissions`, fichiers de settings ou flags CLI.
- **allow** : l'appel passe sans demande ;
- **ask** : force une demande ;
- **deny** : bloque. **Évaluées avant ask et allow** → la deny est l'arrêt dur.

Forme : `Outil` ou `Outil(spécificateur)`, ex. `Bash(npm test)`, `Bash(pytest *)`, `Read(./.env)`, `Edit(/src/**)`, `WebFetch(domain:example.com)`.

**Prudence avec les wildcards Bash :** les commandes shell sont glissantes. `Bash(curl https://api.example.com *)` ressemble à une frontière réseau, mais options, redirections, variables d'environnement, scripts wrappers et commandes composées rendent le filtrage d'URL difficile. Si le réseau est la vraie frontière : sandbox réseau, `WebFetch(domain:...)`, ou **pas de réseau du tout**.

**Prudence avec les allow larges :**
- `--allowedTools "Bash,Read,Edit"` = très large ; acceptable pour un exercice jetable.
- Mieux : `--allowedTools "Read,Edit,Bash(pytest *)"`.

Exemple de settings projet (à titre pédagogique) :
- **allow** : `pytest`, `ruff check`, `git status`, `git diff` ;
- **deny** : `git push`, `rm -rf`, `curl`, `wget`, lecture de `.env`, `.env.*`, `secrets/**`.

→ Tests et inspection de diff = ordinaires ; publication, suppression destructive, réseau ad hoc, lecture de secrets = spéciaux. **Une frontière de cabane en une douzaine de lignes de JSON.**

**Où ranger les règles :**
- **settings projet** : ce que les collaborateurs doivent partager (commandes de test, chemins protégés, deny communes, contraintes d'équipe) ;
- **settings locaux** : préférences personnelles ;
- **settings managés** : politique d'organisation.

**Distinction importante :** `--allowedTools` **pré-approuve**, il ne retire pas les autres outils de la connaissance du modèle. Pour restreindre les outils disponibles : `--tools`. Pour bloquer : règle deny ou `--disallowedTools`. **Pré-approbation ≠ confinement** ; vérifier les règles actives avant de s'y fier.

---

## 7. La branche d'abord

Une fois tests et modules en place, les petits projets accumulent les « juste un dernier changement ». Avant le suivant : `git status` puis `git switch -c feature/navigation` (`git checkout -b` marche toujours).

Éditer sur `main` est **une erreur de débutant**. Les agents savent bien annuler, mais pourquoi prendre le risque ? **Yak shaving** : on met à jour un framework, une dépendance transitive est vulnérable, on change de bibliothèque, ça casse six endroits, on tombe sur un bug qui explique pourquoi le framework ne l'avait pas choisie, on veut tout annuler… et une réunion tombe au milieu. Avec une branche, on la supprime et on fait comme si rien ne s'était passé.

Prompt : inspecter `git status` ; si l'arbre n'est pas propre, **s'arrêter et dire ce qui a déjà changé** ; sinon créer la branche, ajouter la touche flèche droite et un bouton Précédent, garder les tests au vert et en ajouter ; **ne pas pousser**.

L'instruction clé n'est pas la fonctionnalité, c'est **« inspecte git status »** et **« ne pousse pas »**. Ce petit rituel évite :
- d'éditer `main` par accident ;
- de mélanger ses changements non commités avec ceux de l'agent ;
- de perdre la trace de quelle expérience a produit quel diff ;
- de confondre **« terminé » et « publié »**.

(Pas de débat feature branches vs trunk-based : quoi que fasse l'équipe sur le dépôt partagé, **un agent qui expérimente sur votre laptop mérite un endroit où supprimer l'expérience ne coûte rien**.)

---

## 8. L'automatisation navigateur avec Playwright

Les tests unitaires couvrent le cœur de navigation, mais la fonctionnalité traverse **la frontière navigateur** (un appui de touche = événement DOM sur une page avec focus, compteur visible et état stocké).

**Playwright** (open source, Microsoft) pilote de vrais moteurs (Chromium, Firefox, WebKit) en TypeScript, Python, Java ou C#. **Claude Code écrit et lance les tests ; votre travail est de lire les résultats.** Le coût des tests fonctionnels UI tombe presque à zéro : plus d'excuse pour ne pas en avoir. (Réutilisé à grande échelle dans MockHub et au chapitre 9.)

- Outils computer-use / contrôle de navigateur = **smoke checks exploratoires** (« ouvre la page, clique, dis-moi ce qui se passe »).
- Playwright = **la version répétable** (demain, sur une autre machine, en CI).

Prompt ciblé : vérifier départ ligne 1, Next → ligne 2, ArrowRight → ligne 3, Previous → ligne 2, rechargement conserve la ligne, aucune erreur applicative en console ; sur Chrome, Firefox, WebKit, Mobile Chrome, Mobile Safari ; **tableau compact + rapport HTML** ; ne pas coller tout le fichier de test.

- Le rapport HTML **doit être demandé explicitement** (config ou ligne de commande).
- Captures, vidéos, traces : optionnelles car coûteuses, à réserver aux cas où voir l'échec en direct aide.

Résultat : tests unitaires 2 fichiers / 17 tests OK ; matrice navigateurs 5/5 en 2 s ; console OK (requête `favicon.ico` manquante filtrée, échec sur erreur applicative). « Safari » = moteur WebKit et émulation mobile, pas l'appli Safari.

**L'artefact utile, c'est le rapport, pas un transcript collé** : quels comportements couverts, quels navigateurs, quels échecs sur quelles plateformes.

**Encadré – L'accessibilité est une revue, pas un badge :** demander une passe accessibilité (navigation clavier, ordre du focus, contraste, labels, lecteurs d'écran, audio) sans édition, avec sévérité et preuves. L'agent repère labels manquants, contraste faible, régions `aria-live` bruyantes, pièges clavier, souvent mieux qu'un humain. Mais **ce n'est pas une certification** : il ne remplace ni les tests normatifs, ni les tests avec technologies d'assistance, ni les retours de personnes concernées. L'audio généré est **une autre surface d'interface**, pas un raccourci pour éviter le support lecteur d'écran.

---

## 9. Clôturer le lyrics-trainer

Rituel de fin de projet, même petit, avec deux questions :
1. **Revue « prendre du recul »** sur toute l'appli : qu'en penses-tu ? des changements à faire ? du ménage ?
2. **La question qui rapporte** : qu'a-t-on oublié ? qu'ont les applis similaires que nous n'avons pas ? qu'est-ce qui rendrait la nôtre unique ?

Claude Code a vu beaucoup d'applications : il compare à toute la catégorie. Ces questions mènent **toujours** à une courte session supplémentaire avec une demi-douzaine d'ajouts.

Résultats sur la version du chapitre :
- La revue a trouvé une vraie omission : **flèche droite gérée, mais pas flèche gauche**, alors qu'il y a un bouton Précédent. 17 tests unitaires + matrice 5 navigateurs au vert, et l'asymétrie est passée car **personne, tests compris, n'avait pensé à la vérifier**.
- La question « fonctionnalités » a fait mal : **« on a construit un lecteur, pas un entraîneur »**. Rien ne teste le rappel ; les outils de mémorisation reposent sur la pratique de récupération (masquer/révéler, masquage progressif des mots, retaper, répétition espacée). Aussi : retour silencieux de la ligne 14 à la ligne 1 (désorientant), sonnet unique codé en dur alors que le module s'appelle `texts.js`.
- Idée « unique » : comme le texte est un sonnet (rimes ABAB CDCD EFEF GG), **donner en indice la rime partenaire** d'un vers oublié, vraie astuce d'acteur que presque aucune appli de flashcards ne propose.

Chaque ajout repart **sur une nouvelle branche avec les frontières énoncées**. Les questions sont gratuites, les fonctionnalités passent quand même par les portes.

---

## 10. L'appli Python entre dans la cabane

**L'appli :** on tape une ville, elle affiche conditions actuelles et prévisions sur 5 jours. Service REST classique (GET avec paramètres, POST de formulaire), validation d'entrée, géocodage ville → coordonnées. Suivre les conventions standards augmente les chances que les agents fassent juste.

**Historique :** projet étudiant de Rachana Hegde, non maintenu depuis des années, forké, corrigé avec Claude Code (mise en page, bascule d'unités), puis utilisé comme exercice de formation : les stagiaires modernisaient eux-mêmes une base inconnue avec Claude Code.

**Problèmes de « niche à chien » au départ :** un seul `main.py`, appels `requests` directs dans le handler de route, ancienne API OpenWeather 2.5, **aucun test**, un vrai `.env` à ne surtout pas copier, `requirements.txt` bien trop gros.

**Cible : une cabane habitable, pas une appli d'entreprise.**
- page d'accueil avec recherche de ville ;
- route d'affichage ;
- géocodage OpenWeather ;
- API **One Call 3.0** (palier gratuit de 1 000 appels/jour, suffisant pour le développement) ;
- **tests avec fausses clés et faux clients**, sans appels live ;
- `OWM_API_KEY` **jamais versionnée** ;
- page navigateur montrant le vrai parcours : recherche, appel, rendu, récupération en cas d'erreur.

**Pourquoi des tests simulés malgré le palier gratuit ?**
- la météo réelle est **une mauvaise fixture** : elle change entre deux exécutions (tests instables), et on ne peut pas forcer une erreur pour tester le chemin d'échec ;
- raison agentique : une boucle test-correction ne doit pas **marteler un vrai service avec votre vraie clé** pendant que vous ne regardez pas ;
- isoler un système à la fois aide à savoir de quel côté de la frontière est le problème.

**« Ne mockez pas ce que vous ne possédez pas » :** les tests de route le respectent (ils simulent **notre** client météo). Les tests du client supposent la forme des réponses d'OpenWeather : si elle dérive, les faux continuent de passer pendant que la prod casse. **Le palier gratuit sert de contrat** : un passage live occasionnel ou simplement l'usage de l'appli dans le navigateur vérifie le service réel. Pour des services payants à enjeu, échelon suivant : **WireMock** (Java), **vcrpy** / **responses** (Python), qui simulent les réponses HTTP et rejouent des réponses réelles enregistrées.

Même petite, l'appli peut mal tourner de bien des façons : entrée vide, malformée ou hostile ; échec réseau ; fuite de clé ; dépendance cassante ; message d'erreur exposant des détails. **C'est une cabane : quelqu'un peut en dépendre, le toit doit tenir.**

### 10.1 D'abord, la carte de confiance

Prompt en lecture seule : routes et handlers, points d'entrée de l'utilisateur, appels réseau, lecture des credentials, tests existants, permissions nécessaires pour améliorer la sécurité. **Différent de « rends-la sûre » : on dessine d'abord la carte.**

Réponse type :
- `GET /` affiche le formulaire, `POST /` lit la recherche et redirige vers `/<city>` ;
- `/<city>` appelle OpenWeather directement (géocodage puis météo et prévisions) dans la route ;
- `OWM_API_KEY` lue au démarrage ;
- aucun test, rien n'isole l'appel réseau du traitement de la requête ;
- prochaine étape sûre : **frontière de validation + client météo mockable**, testés avec `pytest`, fausses clés, sans réseau.

Aucun code modifié, mais **on sait où sont les frontières**.

### 10.2 Puis un changement étroit

Validation de la ville : refuser vide ou espaces seuls ; supprimer les espaces en bord ; accepter les noms avec espaces (« New York ») ; message d'erreur convivial ; **ne pas appeler l'API si la validation échoue** ; tests de route et de service ; `pytest`. **Pas de dépendance, pas d'appel réseau live, ni lecture ni affichage de vraies clés ; si les tests actuels ont besoin du réseau, s'arrêter et expliquer.**

Frontières : fonctionnalité précise, succès testable, dépendances interdites, réseau interdit, gestion des secrets explicite, **condition d'arrêt nommée**.

**Les contraintes de sécurité améliorent la conception :** si la validation doit être testable sans réseau, il faut une petite frontière entre traitement de requête et recherche météo. **Si les tests exigent des appels live, la conception réclame un client mockable.**

OpenWeather attend la clé en paramètre `appid` de la requête : ça ne doit pas pousser la clé dans le code. **Clé dans l'environnement, ajoutée par le client au dernier moment.**

---

## 11. Les secrets : une frontière à part

Clés d'API, mots de passe de BDD, certificats privés : les agents rendent les erreurs de gestion de secrets **plus faciles à commettre, et plus vite**.

Anecdote : l'auteur, professeur au Trinity College, voit des étudiants sans notion de système de fichiers ni de variables d'environnement. **Committer un secret sur un dépôt public est sa ligne rouge** (bonne nouvelle : ils peuvent demander à Claude comment les cacher). Autocritique : son propre fichier d'init shell contient des dizaines de clés ; une fuite coûterait des heures de rotation.

Règles, avec un ajout : **rendre les erreurs impossibles plutôt que seulement interdites**.
- ne pas coller de vrais secrets dans un prompt ;
- ne pas demander d'afficher un secret « pour vérifier » ;
- ne pas approuver une commande qui vide `.env` dans la conversation ;
- **règles deny** sur `.env`, `.env.*`, `secrets/**`, `config/credentials.json`, pour ne pas dépendre de sa volonté.

⚠️ Ces règles bloquent **les outils de lecture de Claude Code**, pas toute commande shell, tout processus ou outil externe. Si `Bash` est largement autorisé, une commande peut encore lire ces fichiers sans sandbox ou permissions OS. **Défense en profondeur.**

Pattern pour l'appli météo :
- vraie clé dans l'environnement, hors versioning ;
- fausse clé dans les tests ;
- client météo mocké ou fixtures ;
- vérification au démarrage signalant une clé manquante ;
- deny sur `.env` et chemins secrets ;
- pas d'appels réseau live dans les tests ordinaires.

Et le dire à Claude Code : ne pas lire `.env`, ne pas afficher l'environnement, fausse clé et client mocké pour les tests, secrets hors du code et des sorties de test. **Pas de la paranoïa : de l'hygiène professionnelle rendue explicite parce que l'agent va plus vite que votre attention.**

**Encadré – Ce qui quitte votre machine :** chaque prompt, chaque fichier lu, chaque résultat d'outil part sur les serveurs d'Anthropic (là où tourne le modèle). Première question en formation entreprise : où va notre code, qui le garde ?
- rétention et entraînement dépendent du **plan et des réglages** (défauts différents grand public / commercial ; ne se fier qu'à la politique actuelle) ;
- pour rester dans son propre cloud : **Amazon Bedrock, Google Vertex AI, Microsoft Foundry** (chapitre 11) ;
- pour ne rien faire sortir du tout : le harnais Claude Code avec **un modèle local via Ollama** (chapitre 11), avec les compromis de capacité.
- **Les règles deny sont la couche que vous contrôlez** : un fichier que l'agent ne peut pas lire n'entre jamais dans le tuyau. `Read(./.env)` est donc **une règle de gouvernance des données**, pas du simple rangement.

---

## 12. Le sandboxing : une autre couche

- **Permissions** : quels outils Claude Code peut utiliser et quand il doit demander → *la commande doit-elle s'exécuter ?*
- **Sandbox** : ce que les commandes Bash **et leurs sous-processus** peuvent atteindre au niveau OS → *qu'est-ce que la commande peut toucher une fois lancée ?*

Avec `Edit`, la permission gouverne l'édition. Avec `pytest`, le processus peut importer du code, créer des fichiers, lire de la config, ouvrir des sockets, lancer des sous-processus : **c'est la sandbox qui contraint ces effets**.

Support : **macOS, Linux, WSL2** (pas WSL1, pas Windows natif à ce stade). Configuration via `/sandbox`.

Exemple de forme (pas une politique de prod à copier) : sandbox activée ; lecture interdite de `~/.ssh` et `~/.aws/credentials` ; lecture du projet autorisée ; écriture limitée à `.pytest_cache` et `htmlcov` ; plus `allow` sur `pytest` et deny sur `.env`. → L'agent lance la commande attendue, dans le projet attendu, **avec un accès fichiers plus étroit que votre compte utilisateur**.

> Aveu de l'auteur : il n'aime pas le sandboxing et l'évite autant que possible, en se sentant coupable. Il reconnaît que c'est parce qu'il **ne s'est pas encore assez brûlé**. « Faites ce que je dis, pas ce que je fais. »

---

## 13. Le prompt de revue évolue aussi

Après la revue « prendre du recul » du chapitre 4, la revue du chapitre 5 **intègre les permissions** : validation d'entrée, gestion des secrets, appels réseau, tests touchant des services externes, commandes ou scripts risqués pour un agent, opérations de dépôt nécessitant une approbation humaine. Sans édition, avec sévérité, preuves et **une recommandation de frontière de permission ou de changement de workflow**.

La question n'est pas seulement « le code est-il sûr ? » mais **« quelle frontière rendrait le travail agentique futur plus sûr ? »**

Exemples de constats :
- **Moyen** : `/<city>` est une route joker ouverte. Tout chemin autre que `/` ou `/error` y arrive ; la normalisation ne valide ni longueur ni caractères ; des chemins inattendus partent vers le client météo. → Garde de validation explicite (caractères plausibles) avant l'appel.
- **Faible** : un futur test pourrait utiliser la vraie clé. `load_dotenv()` est appelé au chargement du module ; les tests n'évitent le réseau qu'en passant de faux clients. Un `create_app()` nu sur une machine avec `.env` appellerait l'API live en silence. → Forcer `OWM_API_KEY` à une valeur sentinelle dans le setup de test.
- Autres : échouer plus tôt si la clé manque ; les villes ambiguës (« Springfield ») héritent du premier résultat d'OpenWeather sans désambiguïsation.

Pas des problèmes de film d'espionnage, mais **les fuites de frontière ordinaires** qui fragilisent une petite appli dès qu'un agent va vite.

> **Le problème de code et le problème de permission ne font qu'un.** Ce qui est risqué pour un humain fatigué l'est aussi pour un agent aux permissions larges.

---

## 14. À quelle fréquence relire ?

`/code-review` (chapitre 3) relit les derniers changements, avec un argument d'effort optionnel. Même logique que l'échelle d'escalade : **adapter la revue au rayon d'impact**.
- **En cours de travail** : `/code-review` bas ou moyen, limité au diff, peu coûteux, attrape l'évident avant qu'il durcisse.
- **Avant ce qui est difficile à reprendre** (release, travail sur lequel d'autres construiront) : **`/code-review high`**, approfondi mais coûteux (peut lancer plusieurs agents de revue en parallèle et consommer une grosse part du budget de tokens) → **à un jalon, pas à chaque édition**.

Pour l'appli météo : revue rapide avant de commiter un changement de route ; revue approfondie et délibérée avant de déployer ou de la confier à quelqu'un.

⚠️ La valeur est dans **la lecture et le tri des constats**, pas dans le lancement de la commande. Une revue sur laquelle on n'agit pas = **théâtre de revue**, même maladie que les demandes de permission qu'on ne lit plus.

---

## 15. Quand laisser Claude Code travailler

Le **contrat de confiance** pour le changement de validation Flask :

| J'approuverais | Je n'approuverais pas par défaut |
|---|---|
| Lire les fichiers de l'appli et des tests | Installer de nouveaux paquets |
| Éditer routes, service, templates, tests | Lire `.env` |
| Lancer `pytest` | Afficher les variables d'environnement |
| Lancer le formateur ou linter déjà utilisé | Appeler l'API météo live depuis les tests |
| Inspecter `git diff` | Lancer des scripts de déploiement |
| | Pousser sur une branche distante |
| | Modifier l'historique du dépôt |

Ce contrat ne dit pas « Claude Code est sûr » ou « dangereux », mais **« Claude Code peut opérer dans cette frontière pour cette tâche »**.

Après le travail, demander un résumé : fichiers modifiés, tests ajoutés, commandes lancées, **frontières franchies ou non** (réseau, secrets, dépendances, publication, déploiement), et **ce qu'il aurait voulu faire sans en avoir la permission**. Puis vérifier soi-même avec `git diff` et `pytest`. **Le résumé de l'agent est utile ; le dépôt est la source de vérité.**

---

## 16. Le mode bypass, c'est pour les pièces jetables

`--dangerously-skip-permissions` (et `--yolo` chez Gemini CLI) : des flags qui disent clairement ce qu'on fait.

Pour un agent qui tourne des heures sans surveillance, il faut bien contourner les demandes : sinon on revient après une heure pour trouver « puis-je faire cette petite variante de ce que vous avez approuvé douze fois ? (Y/n) ». La bonne façon est de **prévoir les permissions nécessaires à l'avance** (règles allow) ; ça s'apprend avec l'expérience. Faute de mieux, il y a le bypass.

**Si on cède, le faire dans une pièce jetable** : conteneur sans secrets de l'hôte montés, sans credentials de prod, sans accès fichiers sensible, sans chemin de déploiement réel. Là, laisser l'agent courir est réellement productif.

**Arbre de décision : peut-on jeter tout l'environnement à la fin ?** Oui → bypass. Non → mauvais outil.
- votre laptop est familier, **pas isolé** ;
- votre dépôt quotidien est familier, **pas jetable** ;
- votre home directory est **l'inverse de jetable**.
Pour eux : mode auto, acceptEdits, sandbox, règles allow plus étroites ou worktree. **Le but n'est pas de souffrir des demandes, c'est de borner le coût d'une mauvaise action.**

**La « trifecta létale » (Simon Willison)** : un agent avec **accès à des données privées**, **exposition à du contenu non fiable** et **capacité de communiquer avec l'extérieur** peut être piégé, par un contenu qu'il se contente de lire, pour voler vos données et les envoyer à un attaquant.
- La pièce jetable est **une machine à casser la trifecta** : pas de secrets montés (plus de données privées), pas de credentials ni de déploiement (presque plus de portée externe).
- La jambe qu'on ne peut généralement pas retirer : **l'exposition au contenu non fiable**, car lire du code, des dépendances et des pages web est tout le travail de l'agent. Son exploitation (injection de prompt) est racontée au chapitre 10.

---

## À retenir

1. **Les permissions font partie de la conception** : chaque demande marque l'endroit où une suggestion devient une action.
2. **Trois requêtes proches peuvent être trois contrats de confiance** différents.
3. **La fatigue des permissions** (~93 % d'approbations) transforme le système en théâtre ; trop de demandes = signal qu'il faut de meilleures frontières.
4. **Échelle d'escalade** : la plus petite autorité suffisante ; savoir sur quel échelon on est avant de monter. Faire classifier le travail avant de le lancer.
5. **Le mode est un choix de workflow** qu'on ajuste à chaque tâche ; bypass uniquement dans un environnement jetable.
6. **Le mode auto est une ceinture, pas un chauffeur** ; dire les limites en conversation **et** les encoder en règles deny.
7. **Deny > ask > allow** ; se méfier des wildcards Bash et des allow larges ; pré-approbation ≠ confinement.
8. **La branche d'abord**, `git status` avant d'éditer, « ne pousse pas » : terminé ≠ publié.
9. **Playwright rend les tests UI quasi gratuits** ; l'artefact utile est le rapport.
10. **Clôturer un projet par deux questions** (prendre du recul / qu'a-t-on oublié ?).
11. **Dessiner la carte de confiance avant de modifier** ; les contraintes de sécurité améliorent la conception (client mockable).
12. **Secrets : rendre l'erreur impossible**, pas seulement interdite ; une règle deny est aussi une règle de gouvernance des données.
13. **Permissions et sandbox sont complémentaires** : avant l'exécution vs pendant.
14. **Relire en proportion du rayon d'impact**, et agir sur les constats.
15. **Le résumé de l'agent est utile ; le dépôt est la source de vérité.**
16. **Casser la trifecta létale** : données privées, contenu non fiable, communication externe.

*Chapitre suivant (6) : rendre cette machinerie réutilisable avec les skills et les hooks.*
