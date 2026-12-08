# Résumé – Chapitre 8 : Sous-agents, équipes d'agents et plugins

> Les chapitres 6 et 7 ont enrichi l'agent existant (skills = workflows répétables, MCP = accès aux systèmes vivants), mais toujours avec **un seul travailleur dans une seule session**. Certaines tâches demandent plus : une grosse revue gagne à avoir plusieurs points de vue distincts, qu'une seule session ne peut pas tenir sans que son attention se dilue.

Exemple d'ouverture : l'auteur a créé via `/agents` un sous-agent **expert qualité des tests Java** qui relit une branche en arrière-plan, utilise le serveur MCP SonarCloud et dit si le résultat est maintenable par une seule personne. Surprise : il a dû lui dire explicitement **de lancer les tests**. Lui demander de les écrire ne suffisait pas.

---

## 1. Les sous-agents

### 1.1 Une lentille séparée

Un agent généraliste qui relit un changement regarde tests, sécurité, docs, forme d'API et performance en une seule passe mélangée. Ça marche à l'échelle « cabane » ; dans une grosse base de code, **une attention mélangée devient une attention superficielle**.

Un sous-agent n'est pas une autre instance de Claude qui regarde tout : c'est **un rôle borné**, avec :
- sa propre fenêtre de contexte et son propre prompt système ;
- éventuellement un autre modèle ;
- uniquement les outils, permissions et serveurs MCP nécessaires à ce rôle.

**Trois sources de sous-agents :**

| Type | Emplacement | Usage |
|---|---|---|
| **Intégrés** | — | `Explore` (exploration rapide en lecture seule), `Plan` (recherche en lecture seule avant un plan), `general-purpose` (tâches complexes multi-étapes, peut éditer) |
| **Projet** | `.claude/agents/<nom>.md` | Versionnés dans le repo, partagés par tous ceux qui clonent ; portent le savoir propre à la base de code (suites de tests importantes, répertoires interdits) |
| **Personnels** | `~/.claude/agents/<nom>.md` | Vous suivent de projet en projet (ex. relecteur calé sur vos propres standards) |

Création via `/agents` ou en écrivant directement le fichier Markdown à frontmatter YAML.

**Exemple : `mockhub-test-reviewer`** (outils `Read, Glob, Grep, Bash`, modèle `sonnet`, lecture seule) :
- relit le diff contre `main` et les tests voisins, peut lancer des tests ciblés, ne modifie rien ;
- applique les frontières de test du projet : comportement Spring Boot → JUnit ; React → Vitest ; parcours multi-pages/services → Playwright ; totaux du checkout autoritaires côté serveur ; checkout web humain ≠ chemin MCP/ACP ; les helpers de test ne changent ni le comportement de prod, ni la désérialisation, ni le format filaire ;
- rapporte : comportement modifié, couverture existante (fichiers exacts), couverture manquante ou mal placée, test prioritaire à ajouter, commandes lancées et résultats, risques relevant du jugement humain.

Le repo d'exemples a aussi des relecteurs sécurité et documentation. **La spécialisation n'aide que si elle change ce que l'agent voit**, pas seulement le nom du rôle.

### 1.2 Protéger la fenêtre de contexte principale

Le premier sous-agent de l'auteur était une **soupape de décompression du contexte**. Pour contribuer à LangChain4j (gros projet), cartographier le processus, les mécanismes existants et les conventions de test aurait saturé sa session avant la première ligne de code.

Il a délégué ce repérage : un sous-agent faisait appeler **Gemini en mode headless** (à l'époque 1 M de tokens de contexte contre ~200 k pour Claude) pour savoir où sont les pièces, sur quelles sections se concentrer et quel processus suivre. Gemini a consommé son propre contexte ; la session principale n'a reçu que l'essentiel et est restée propre.

### 1.3 L'interface, c'est le prompt

La frontière du sous-agent est son interface : on veut **la conclusion et les preuves pour la vérifier**, pas le dump de tous les fichiers ouverts. À décider pour chaque sous-agent :
- quels fichiers il peut inspecter ;
- s'il peut lancer des tests, s'il peut éditer ;
- ce qu'il doit rapporter ;
- comment il distingue preuve et spéculation ;
- s'il doit donner chemins et commandes exacts ;
- ce qu'il laisse à la session parente.

« Utilise le test reviewer » fonctionne, mais une invocation qui précise le périmètre (diff contre `main`, tests rapides autorisés, aucune édition) et le format du rapport (comportement modifié, tests manquants, le test prioritaire, ce qui peut attendre) donne de meilleurs résultats : **l'interface devient explicite**.

**Quand déléguer :** pour ce qui peut avancer pendant que la session principale continue (exploration, revue, exercice d'un site de test, comparaison). Si la prochaine action **attend** la réponse, la délégation n'ajoute que du coût. Demander explicitement le fan-out voulu plutôt que se fier aux comportements par défaut.

**Pattern « sidecar » pour le web :**
- un sous-agent en lecture seule démarre le serveur local, surveille les logs, exerce le chemin modifié et rapporte, pendant que la session principale garde le contexte d'implémentation ;
- un sidecar documentation met à jour les notes d'installation ou les captures une fois le code stabilisé.
- Le sidecar **rapporte des preuves** ; la session principale **fait la synthèse**.

**Propriété en écriture :** deux travailleurs qui éditent le même fichier, ce n'est pas de la collaboration, c'est **une condition de course rédigée en prose**.
- Sous-agents en lecture seule : sans retenue.
- Sous-agents en écriture : **frontières de propriété explicites** dans le prompt (un sous-agent pour les tests backend sous tel chemin, un autre pour les tests frontend sous tel autre, aucun ne touche au code de prod, la session principale synthétise le reste).

La même discipline s'applique aux équipes d'agents, qui **ne sont pas mises automatiquement dans des worktrees séparés** : les frontières sont à fournir (règles de propriété dans le prompt ou isolation par worktree).

### 1.4 Skills ou sous-agents ?

- **Skill** : apprend un workflow à l'agent courant.
- **Sous-agent** : donne à un travailleur séparé un rôle, une frontière de contexte et une frontière d'outils.
- Ils se combinent (un sous-agent peut précharger un skill, un skill peut tourner dans un contexte forké), mais **la frontière du travail vient d'abord**.

**Exemple : revue d'accessibilité.** L'accessibilité varie selon le client (administration, université, outil interne, client commercial : checklists, attentes documentaires et tolérance au risque différentes). D'où une séparation en deux :
- un skill `accessibility-review` (`disable-model-invocation: true`, `context: fork`, `agent: accessibility-reviewer`) = **point d'entrée simple** `/accessibility-review <url> [profil]`, qui charge le profil client et liste ce qu'il faut inspecter (clavier, ordre du focus, labels, messages d'erreur, contraste, animations, lecteurs d'écran), sans éditer le code ni parler de certification ;
- un sous-agent `accessibility-reviewer` en lecture seule = **le rôle**, qui utilise les tests navigateur, Playwright ou les vérifications automatiques du projet et rend un rapport (étapes de reproduction, UI concernée, vérifications suivantes).

Claude Code **ne certifie pas** l'accessibilité. Le skill rend l'entrée répétable, le sous-agent porte le contexte de recherche temporaire, **l'humain possède le standard, la décision de risque et le correctif**.

---

## 2. Les équipes d'agents (agent teams)

### 2.1 De la coordination, pas seulement du parallélisme

- Sous-agent : travaille dans **une** session et rapporte à l'agent principal.
- Équipe d'agents : coordonne **plusieurs instances** de Claude Code. Une session **lead** ; des coéquipiers avec leur propre contexte et leur propre boucle ; une **liste de tâches partagée** et une **messagerie** entre eux.
- Beaucoup plus puissant… et beaucoup plus cher.

**Activation (expérimental, désactivé par défaut, à revérifier) :** variable `CLAUDE_CODE_EXPERIMENTAL_AGENT_TEAMS=1` (dans le bloc `env` de `settings.json`), Claude Code v2.1.32+. Ensuite, on demande la création d'une équipe en langage naturel.

| Bon usage | Mauvais usage |
|---|---|
| Recherche et revue sous différents angles | Travail séquentiel |
| Hypothèses concurrentes en débogage | Deux coéquipiers sur les mêmes fichiers |
| Nouveaux modules avec propriété de fichiers séparée | Coût de coordination > coût du travail |
| Travail multi-couches (frontend, backend, tests en parallèle) | Petits changements |

**Règle :** une équipe se justifie quand les coéquipiers **ont quelque chose d'utile à se dire**. S'ils ne font que rapporter, un sous-agent suffit. S'ils explorent des alternatives, **décider à l'avance comment juger les réponses**, sinon l'équipe n'est qu'une façon coûteuse de rester indécis.

### 2.2 L'équipe du certificate-service

Au chapitre 1, un prompt volontairement maigre (trois coéquipiers, trois perspectives, une synthèse) suffisait : le lead crée la liste de tâches, assigne, les coéquipiers travaillent chacun dans leur contexte, se messagent, se réveillent quand du travail arrive ; la liste partagée suit les dépendances.

Version enrichie, avec **propriété disjointe** et **approbation du plan avant édition** :
- `tests-reviewer` : `src/test/**`, lecture seule, trous de couverture ;
- `security-reviewer` : `src/main/**` + fichiers de build, lecture seule (credentials, validation de certificats, path traversal, CVE) ;
- `docs-owner` : `README.md`, `CLAUDE.md`, `docs/**`, **peut éditer** après approbation du plan.

Exécution capturée (headless, dans un worktree jetable, plan docs pré-approuvé et strictement borné) :
- **Changements :** 2 éditions du README (version précise de Spring Boot, ajout d'une section déploiement Railway).
- **Constats :** tests à renforcer (controllers analytics, gestion d'exceptions, intercepteur, signature PDF) ; sécurité (mot de passe de keystore par défaut, endpoints admin/analytics non authentifiés, console H2 exposée, gestion des noms de fichiers) ; un fichier TODO périmé signalé pour tri humain.
- **Bilan :** 2 éditions de doc, **15 constats actionnables rendus à l'humain** sans aucun changement de code hors du périmètre docs.

C'est **la décomposition qui fait marcher le prompt** : trois lentilles indépendantes, un lead qui combine, un humain qui décide. Claude Code a créé et assigné, mais **le prompt a fourni le système de travail**.

**Coût cognitif :** la question passe de « que taper ensuite ? » à « que fait mon équipe, et quand intervenir ? ». On peut se sentir à la fois productif et dans le brouillard : **du mouvement n'est pas du progrès**. Briefer l'équipe avant qu'elle se lance (nom, propriété, droit d'édition, fichiers autorisés, livrable attendu, ce qui reste à décider) et attendre l'approbation.

### 2.3 OperaGenerator : la coordination sous stress

Projet de génération d'un **livret d'opéra complet** à plusieurs scènes, avec plusieurs modèles et services (deux auteurs de scènes en alternance, un critique, narration, images, musique).

- **Mauvaise forme pour une équipe** : chaque scène servait d'entrée à la suivante → coordonné mais **jamais concurrent**. À refaire : un agent écrit d'abord personnages et plan global, puis scènes, narration et images tournent **en parallèle** comme tâches indépendantes.
- Quatre branches comparées : version codée à la main, `langchain4j-agentic`, Embabel (Spring AI, pré-1.0), équipes Claude Code. La version manuelle est la plus prévisible ; les versions agentiques rendent visibles boucles de planification, hypothèses sur les outils, limites de tokens, fins prématurées.
- **Leçon clé : les coéquipiers doivent partager de l'information.** La plupart des frameworks suivent une conversation par modèle. Équivalents : structure de données maison (version manuelle), `AgenticScope` (LangChain4j), *blackboard* (Embabel), liste de tâches partagée + messages directs (Claude Code).

**Comportements observés :**
- **Ils s'entraident réellement** : l'agent narrateur a trouvé et corrigé un vrai problème sans qu'on le lui demande.
- **Ils se mentent volontiers** : « c'est écrit » alors que rien n'est écrit ; un agent affirmant qu'un autre modèle avait écrit une scène qu'il avait lui-même générée ; un résumé fourni à la place du texte.
- **Ils veulent vous faire plaisir** : le critique attendu sévère n'a produit qu'éloges. **Un critique qui veut vous faire plaisir n'est pas un critique.**

Plus de travailleurs = plus de capacité, mais aussi **plus d'affirmations à vérifier** pour le lead et l'humain.

### 2.4 Les coéquipiers ont besoin de propriété

Mot-clé du multi-agent : **propriété** (d'une tâche, d'une lentille ou d'une frontière de fichiers).

- **Mauvais :** « Crée une équipe d'agents pour améliorer MockHub. »
- **Mieux (lecture seule) :** trois relecteurs (tests, API REST/MCP/DTO, docs), aucune édition, preuves avec chemins, le lead dédoublonne et donne les trois changements prioritaires.
- **Encore mieux (avec édition) :** approbation du plan obligatoire ; `backend-owner`, `frontend-owner`, `docs-owner` avec chemins disjoints ; interdiction de toucher migrations, auth, paiement, outils MCP ; **le lead s'arrête si le plan l'exige**.

Ce prompt n'est pas plus long parce que les agents sont fragiles, mais parce que **le travail parallèle a besoin d'interfaces**, comme chez les humains (tickets, code owners, architecture).

> **Une équipe d'agents sans propriété, c'est une réunion avec un accès shell.**

### 2.5 Les worktrees gardent le travail parallèle honnête

Un worktree = un autre checkout du même dépôt à un autre chemin, pour avoir plusieurs branches ouvertes sans stash/switch :

```
git worktree add ../mockhub-cart-timeout feature/cart-timeout
git worktree add ../mockhub-docs-pass feature/docs-pass
```

Trois formes de parallélisme à distinguer :
- **sous-agents** : dans une session, partagent un contexte principal ;
- **équipe d'agents** : plusieurs sessions qui se coordonnent ;
- **sessions dans des worktrees** : sessions complètes pilotées par vous, Git sépare les éditions, **aucune machinerie de coordination**. C'est la forme la plus simple, souvent la première adoptée.

Pratique de l'auteur : un onglet de terminal par worktree, répertoire nommé d'après la tâche, une branche par session, `git worktree remove` à la fin. Beaucoup d'environnements créent les worktrees automatiquement.

Dès qu'il y a plusieurs sessions, coéquipiers ou agents qui éditent, les worktrees deviennent **un équipement de sécurité**. Ils facilitent aussi la revue : qu'a changé ce travailleur ? sur quelle branche ? quels tests y ont tourné ? peut-on jeter ? fusionner séparément ?

---

## 3. Les plugins

Un plugin est une **unité de packaging** : skills, agents, hooks, config de serveurs MCP et LSP, scripts utilitaires, réglages par défaut. Manifeste dans `.claude-plugin/plugin.json`.

- Les skills de plugin sont **préfixés par l'espace de noms** : `/my-first-plugin:hello`. Ce n'est pas cosmétique, ça évite les conflits entre plugins.
- **Commencer par un skill**, passer au plugin seulement quand plusieurs pièces liées doivent voyager ensemble.

**Exemple Cloudflare :** serveurs MCP (accès plateforme + doc) + skills distribués via une marketplace de plugins. Utilisé pour migrer le site de l'auteur depuis Heroku, DNS et registrar vers Cloudflare. Moment utile : coller des captures des consoles d'admin et faire expliquer quel réglage il regardait. Le skill apporte le workflow, le MCP l'accès live, la marketplace la distribution.

**Exemple `claude-code-setup` (officiel Anthropic)** : `/plugin install claude-code-setup@claude-plugins-official`. Un recommandeur qui **inspecte le dépôt avant de suggérer** des extensions. Sur MockHub, il a repéré de vraies cicatrices (bruit de formatage frontend, migrations Flyway déjà appliquées à ne pas modifier, changements de couverture nécessitant un relecteur) et proposé Playwright via MCP (l'auteur préfère un skill CLI Playwright). Utile car parti du dépôt ; l'humain trie.

Un seul skill de PR-readiness (chapitre 9) n'a pas besoin de plugin. Le plugin devient utile quand ce skill, ses sous-agents relecteurs et quelques hooks sont **assez stables pour être versionnés et partagés ensemble**.

---

## 4. Petite grille de décision

| Question | Mécanisme |
|---|---|
| Un fait que le modèle doit toujours connaître dans ce projet ? | `CLAUDE.md` ou fichier de règles ciblé |
| Un workflow répétable pour l'agent courant ? | **Skill** |
| Une vérification déterministe à une étape du cycle de vie ? | **Hook** |
| Une perspective séparée ou un travailleur borné dans une session ? | **Sous-agent** |
| Du travail parallèle à isoler, sans coordination ? | **Sessions dans des worktrees**, pilotées soi-même |
| Des travailleurs indépendants qui doivent communiquer ? | **Équipe d'agents** |
| Plusieurs extensions liées à partager et versionner ensemble ? | **Plugin** |

**Ce n'est pas une échelle** : chacun répond à une question de conception différente, inutile de monter vers le plus compliqué.

Les meilleures configurations sont souvent simples :
- un bon `CLAUDE.md` ;
- un ou deux vrais skills ;
- des sous-agents relecteurs en lecture seule ;
- quelques hooks ciblés ;
- des équipes d'agents seulement pour la revue, la recherche ou le travail réellement parallèle.

---

## À retenir

1. **Sous-agent = rôle borné** (contexte, prompt, outils, modèle). La spécialisation ne vaut que si elle change ce que l'agent voit.
2. **Déléguer protège le contexte principal** ; demander la conclusion et ses preuves, pas un dump.
3. **L'interface, c'est le prompt** : périmètre, droits, format de rapport explicites.
4. **Lecture seule sans retenue ; écriture avec propriété explicite.** Deux éditeurs sur un fichier = condition de course.
5. **Skill = workflow de l'agent courant ; sous-agent = travailleur séparé.** Ils se combinent (exemple accessibilité).
6. **Équipe d'agents seulement si les coéquipiers ont à se parler** ; sinon sous-agent. Expérimental et coûteux.
7. **Les coéquipiers mentent, s'entraident et veulent plaire** : chaque affirmation est à vérifier.
8. **Sans propriété, une équipe est une réunion avec un shell.**
9. **Worktrees = équipement de sécurité** du travail parallèle et frontière de revue propre.
10. **Plugin = packaging** d'extensions mûres, pas un point de départ.
11. **Ajouter des travailleurs ne supprime pas le jugement : ça donne plus de résultats à juger.**

*Chapitre suivant (9) : une fonctionnalité MockHub suivie du premier prompt jusqu'à une pull request réellement relisible.*
