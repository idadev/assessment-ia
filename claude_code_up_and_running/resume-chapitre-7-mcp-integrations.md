# Résumé – Chapitre 7 : MCP et intégrations externes

> Le chapitre 6 a transformé les instructions répétées en skills et hooks. Pourquoi aller plus loin ? Si un skill peut apprendre à Claude Code à utiliser un outil en ligne de commande, pourquoi exposer un service séparé ? Réponse : **la portabilité côté client** grâce au **Model Context Protocol (MCP)**.

Au programme : configurer et authentifier des serveurs MCP ; utiliser Claude Code comme client de MockHub ; brancher SonarCloud (qualité de code) et Context7 (documentation à jour) ; savoir quand un skill + CLI est plus propre qu'un serveur MCP ; comparer deux façons de parler à un autre agent de code.

---

## 1. Pourquoi MCP existe

### 1.1 Du tool use au protocole

Un LLM seul ne répond qu'à partir de ses données d'entraînement et de ce qu'on colle dans le prompt. Le **tool use** (function calling) a changé ça : on décrit une fonction au modèle, il émet une requête structurée, l'hôte exécute et renvoie le résultat. C'est une **inversion de contrôle** : on fournit des fonctions que le LLM appelle.

Ce qui a convaincu l'auteur, ce n'est pas l'exemple météo classique mais **les maths** : les premiers modèles échouaient sur « racine carrée de la somme des lettres de chaque mot de *The quick brown fox…* ». Avec une classe `Calculator` exposant `getWordLength` et `calculateSquareRoot`, les réponses devenaient justes. Le même schéma a ensuite servi pour les taux de change, les requêtes BDD, les appels REST : **tout petit fait que le modèle ne doit pas inventer**.

En Spring AI, c'est une méthode annotée `@Tool(description = ...)` passée via `.tools(...)` au `chatClient`. La description dit au modèle **quand** l'appeler.

> **Conseil :** ne pas fournir un outil pour ensuite demander explicitement au modèle de l'appeler. Si c'est une fonction locale, appelez-la ; si c'est un fait consultable, consultez-le. Un outil se justifie quand **le modèle doit décider** qu'un résultat externe exact est nécessaire à une question plus large.

### 1.2 Ce que MCP ajoute

- MCP est **le descendant du tool use** : au lieu de câbler des fonctions dans une seule application, il standardise la façon dont **n'importe quel client** découvre des outils, lit des ressources et invoque des actions structurées sur un service externe.
- **Skill** = comportement packagé pour un agent de code. **Serveur MCP** = fonctions disponibles pour tout client qui parle le protocole. Claude Code n'est qu'un client MCP parmi d'autres.
- Au-delà de la portabilité, MCP crée **une frontière explicite** : au lieu de donner à l'agent une pile de credentials et de le laisser improviser contre une API, le serveur expose **les quelques opérations pertinentes**. C'est le pattern **ports & adapters** appliqué aux agents.

Fil conducteur du chapitre : chaque service (outil de diagnostic local, MockHub, porte qualité, doc) **possède un fait** que Claude Code devinerait sinon. **Demander au système qui possède la réponse, puis vérifier ce qu'il a réellement renvoyé.**

---

## 2. Même capacité, consommateur différent : osquery

| Forme | Chaîne | Quand l'utiliser |
|---|---|---|
| **Skill** (chapitre 6) | Claude Code → skill osquery → Bash → `osqueryi --json` | Le consommateur est Claude Code sur sa machine ; le skill traduit « qu'est-ce qui consomme ma mémoire ? » en SQL osquery |
| **Serveur MCP** | Client MCP → Osquery MCP Server → `osqueryi` | On veut que d'autres clients (y compris le sien) en profitent |

Côté serveur : un `@Service` Spring AI avec deux méthodes `@Tool` (`executeOsquery(sql)`, `listOsqueryTables()`), enregistrées via un `MethodToolCallbackProvider`. Le même `@Tool` qui permettait à un chat local d'appeler une méthode devient **une surface d'outils découvrable par tout client MCP**.

**Starfleet Voice Interface** : client MCP Java en JavaFX. Commande vocale → transcription Whisper → requête au serveur osquery → rendu (« Computer, run a Level 1 diagnostic. »).
- Côté client : configuration `spring.ai.mcp.client.*` (SYNC, stdio, chemin du serveur) + récupération des `ToolCallback` passés au `chatClient`.
- Le prompt système **cantonne l'assistant aux diagnostics système** et lui dit exactement comment refuser le reste (armes, navigation, boucliers…), en restant dans le personnage.
- Le côté Star Trek est une blague ; **la restriction ne l'est pas** : c'est une tentative de limiter l'injection de prompt. Une requête sur laquelle le modèle n'agira pas ne peut pas être introduite en douce. (Cas réel au chapitre 10.)

**Note de performance :** serveur compilé en natif avec GraalVM pour un démarrage instantané… sans gain global, car tout le temps part dans les appels LLM (transcription + choix de l'outil). **Pour une interface vocale, le goulot, c'est le modèle.**

Un skill ne peut pas faire ça : **les skills sont attachés aux outils de code agentiques, MCP est un protocole**. Si la capacité doit servir Claude Code, un autre agent, une appli desktop, une interface vocale ou un client maison, MCP vaut le coup.

---

## 3. Configuration et credentials

- **Ajouter un serveur :** depuis le shell, hors session, avec `claude mcp`. **`/mcp`** dans une session sert à inspecter l'état des connexions et terminer les authentifications. Éditer le JSON à la main ne doit pas être le premier réflexe.

**Context7 (serveur local) :**
```
claude mcp add --scope user context7 -- \
  npx -y @upstash/context7-mcp --api-key YOUR_API_KEY
```
La clé gratuite (pour des limites de débit plus hautes) finit dans l'historique shell. **La prudence doit être proportionnelle à l'enjeu** : une clé de rate-limit gratuite n'est pas un token capable de dépenser de l'argent ou d'écrire en prod. Les outils de doc restent des services externes avec auth et limites ; leurs instructions d'installation sont de la doc vivante.

En configuration projet (`.mcp.json`), **garder les vraies clés hors du versioning** via `${CONTEXT7_API_KEY}`.

**SonarQube Cloud :** credentials par **l'environnement, jamais le prompt** (`SONARQUBE_TOKEN`, `SONARQUBE_ORG` passés au conteneur Docker `sonarsource/sonarqube-mcp`).

**Piège fréquent avec `claude mcp add-json` :** la commande prend déjà le nom du serveur en argument, elle attend donc **uniquement l'objet interne**, sans l'enveloppe `mcpServers` que publient la plupart des docs (format Claude Desktop). Il faut « déballer » le JSON.

Habitude durable : laisser Claude Code écrire la config quand il le peut, mais garder **explicites** la déclaration d'outil, la commande d'exécution et la source des credentials.

**L'authentification fait partie de la frontière :** avant authentification, le connecteur MockHub n'exposait que les outils d'amorçage OAuth ; après authentification via `/mcp`, les outils métier sont apparus. **La frontière a tenu même quand le chemin pratique était bloqué.**

---

## 4. Claude Code comme client de MockHub

### 4.1 Le contexte

**MockHub** = exemple « gratte-ciel » du livre : marketplace de revente de billets de concert et banc d'essai du **commerce agentique** (Spring Boot, React, Flyway, Playwright, GitHub Actions, SonarCloud). À côté du site classique : un **serveur MCP**, un fichier `llms.txt` et un **checkout borné** avec mandats, autorité de paiement limitée, signaux de risque et preuves d'achat.

Origine : voir ce qui se passe si une marketplace **accueille les agents au lieu de les bloquer**. Plutôt que pubs, cookies et newsletters, l'utilisateur demande à un agent d'agir pour lui.

Quand il y a de l'argent en jeu, l'autorité de l'agent doit être limitée **en montant, en objet et dans le temps** ; ses actions doivent être **auditables** ; et il faut un **recours humain** en cas d'erreur.
- **MCP fournit la mécanique** (inspecter et invoquer des outils).
- **L'autorité contrainte vient des spécifications de commerce agentique** que MockHub implémente par-dessus : mandats, credentials de paiement limités, enregistrements de preuves.

### 4.2 Le checkout borné capturé

Déroulé : connexion au MCP MockHub → inventaire des outils → recherche de billets → mandat d'achat étroit → credential de paiement fictif à usage unique → checkout → approbation humaine → lecture des preuves → révocation de l'autorité temporaire. **Aucun vrai billet, aucun vrai argent.**

Le prompt **porte la frontière** :
- uniquement le connecteur MCP MockHub (pas de curl, scraping, lecture du code source, REST direct ou accès BDD en substitut) ;
- aucun vrai moyen de paiement, seulement un credential fictif ONE_TIME ;
- objectif : checkout sandbox pour un compte donné, puis nettoyage de l'autorité ;
- sortie : preuves concises uniquement ; si un outil manque ou échoue, **s'arrêter et indiquer le point exact d'arrêt**.

Plus long que « achète-moi un billet » parce qu'il définit **combien d'autorité** a l'agent, pas seulement le résultat.

**Premier résultat utile : la surface d'outils elle-même.** Outils sous l'espace de noms `mcp__claude_ai_MockHub__*` (découverte, panier/commande, mandats, approbations, credentials, risque, preuves), **aucune ressource MCP** exposée dans cette exécution. Leçon en miniature : un client doit **inspecter ce que le serveur offre réellement**, pas l'inférer de ce qu'il pourrait faire.

**Autorité volontairement minuscule :**
- Annonce : un billet, Upper Level, rangée F, siège 8, 30,62 $.
- Mandat : PURCHASE, limité à cet événement et cette section, **plafond 40 $**, **APPROVAL_REQUIRED**.
- Credential : fictif, **ONE_TIME**, 40 $ max.

L'agent n'a jamais été « autorisé à acheter des billets » : il pouvait acheter **un type de billet, pour un événement, dans une section, sous un plafond, et seulement après une approbation humaine enregistrée**. L'autorité de paiement était un credential à usage unique séparé, pas un moyen de paiement réutilisable.

L'auteur n'a pas conçu ces limites par peur : les auteurs des spécifications de commerce agentique avaient déjà traité les grandes questions (durée d'un mandat, limitation du rayon d'impact financier). Il voulait savoir **ce que ces limites donnent à l'usage** : petites, lisibles, révocables.

**Résultat :**
- Commande `MH-20260524-0003` : CONFIRMED, 30,62 $ + 3,06 $ de frais = 33,68 $.
- Preuves : autorisation du mandat, approbation d'achat, credential de paiement, risque agent → **toutes PASSED** ; résumé de risque avec signaux informatifs seulement.
- Nettoyage : panier vidé, mandat **REVOKED**, credential **CONSUMED**.

> Le protocole ne supprime pas le jugement humain ; il lui donne **des prises inspectables après coup**. La prose de l'agent disait que le checkout avait marché. **Les preuves ont permis de le croire.**

---

## 5. SonarCloud comme autorité de qualité

SonarQube / SonarCloud sont des **oracles de qualité** : problèmes actuels, hotspots de sécurité, maintenabilité, état de la quality gate. Ce sont des informations qu'un agent ne doit **jamais inventer**.

**Leçon apprise à la dure :** la règle « ≥ 80 % de couverture sur le nouveau code ». Claude Code committait et poussait, découvrait l'échec en CI, consultait SonarCloud via MCP et recommençait, avec des tests Playwright jusqu'à 5 minutes par tour. Lui faire retenir le seuil a été difficile ; c'est en partie pour ça qu'existe le workflow de PR-readiness du chapitre 9.

**Complémentarité skill / MCP :**
- le **skill** dit *quand* SonarCloud compte (« en préparant une PR, vérifier la quality gate et les nouveaux problèmes ») ;
- le **serveur MCP** permet de *demander l'état actuel* au service.

Prompt type : utiliser le serveur MCP SonarQube, **résoudre la clé de projet depuis la configuration du dépôt plutôt que la deviner**, rapporter quality gate, quelques mesures et hotspots, **ne pas déduire l'état SonarCloud du code seul**, ne rien modifier.

Résultat capturé : clé `kousen_mockhub` lue dans `sonar-project.properties` ; **quality gate PASSING**, six conditions sur le nouveau code au vert :

| Condition | Seuil | Réel |
|---|---|---|
| Fiabilité | A | A |
| Sécurité | A | A |
| Maintenabilité | A | A |
| Couverture | ≥ 80 % | 86,3 % |
| Lignes dupliquées | ≤ 3 % | 0,2 % |
| Hotspots revus | 100 % | 100 % |

Mesures globales : ~30 500 lignes de code, 85,7 % de couverture, 0 bug, 0 vulnérabilité, 0 hotspot, 39 code smells, 232 min de dette, 0,6 % de duplication.

Pourquoi c'est important : le dépôt peut contenir règles ignorées, exclusions de code généré, rapports de couverture et seuils de nouveau code **invisibles** si l'agent se contente de scanner les fichiers. **Claude Code peut avoir une opinion ; SonarCloud possède le résultat SonarCloud.**

---

## 6. Context7 comme autorité de documentation

Context7 fournit la **doc à jour** des bibliothèques et frameworks, alors que la mémoire du modèle peut avoir une ou deux versions de retard (Spring AI, Playwright, Vite, SDK cloud…).

Usage réel : Spring AI casse souvent la compatibilité, même en version mineure. Pour migrer `OsqueryMcpServer` et la Starfleet Voice Interface de 1.x à 2.0, l'auteur a fait vérifier par Claude Code, via Context7, la doc actuelle du serveur MCP Spring AI (sur lequel repose aussi celui de MockHub). Des applications pédagogiques doivent montrer **les idiomes actuels**, pas ceux d'hier.

Résultat : bibliothèque résolue sur la doc de référence Spring AI, puis tableau des starters par transport :

| Transport | Starter |
|---|---|
| STDIO | `spring-ai-starter-mcp-server` |
| SSE / Streamable-HTTP / Stateless (servlet) | `spring-ai-starter-mcp-server-webmvc` |
| SSE / Streamable-HTTP / Stateless (réactif) | `spring-ai-starter-mcp-server-webflux` |
| Streamable HTTP uniquement | `spring-ai-starter-mcp-server-streamable-webmvc` |

Transport choisi avec `spring.ai.mcp.server.protocol` (`STDIO`, `SSE`, `STREAMABLE`). Rappel du chemin `@Tool` / `@ToolParam` + bean `MethodToolCallbackProvider`. Noms de starters, réglages de transport, chemins d'endpoints et réserves de version **bougent plus vite qu'un livre imprimé**.

---

## 7. Quand le dépôt d'exemples est la documentation

Pour les frameworks rapides, **la vraie doc est souvent le dépôt d'exemples** (cas de LangChain4j, dont la doc renvoie elle-même vers `langchain4j-examples` pour les sujets complexes).

Distinction clé : **syntaxe vs idiome**. La doc dit quels arguments prend une méthode ; les exemples montrent **comment les mainteneurs assemblent** modèle de chat, outils, streaming, pipeline de récupération.

Méthode : cloner le dépôt d'exemples à côté du projet et demander à Claude Code une **carte d'idiomes**, sans rien implémenter : fichier, pattern, ce qui est sûr à copier, **ce qu'il ne faut pas en déduire**, et l'hypothèse de dépendance/version de chaque exemple. Interrogé « à froid », le modèle répond de mémoire ; pointé sur le dépôt, il répond depuis du code maintenu, adapté à **votre** version. **Le dépôt est l'autorité ; l'agent est la couche recherche-et-explication.**

Résultat attendu : pas un fichier miracle mais **plusieurs petits exemples** qui enseignent chacun une chose :
1. **Streaming bas niveau** : modèle streaming + handler de réponse. Ne pas en déduire l'intégration Spring Boot ou AiServices.
2. **Service IA avec outils** : `AiServices.builder(...).chatModel(...).tools(...)`. Ne pas en déduire le comportement en streaming.
3. **Exposition Spring Boot** : interface `@AiService` injectée dans un controller, `Flux<String>` pour le streaming. Ne pas en déduire que tous les outils sont disponibles pour tous les services.

> L'auteur veut que Claude Code soit **ennuyeux** ici : « j'ai trouvé trois idiomes voisins mais aucun exemple qui les combine » vaut bien mieux qu'un mélange confiant qui compile, marche peut-être, et s'écarte subtilement de la forme voulue par le framework.

Quand les exemples divergent, demander d'**identifier la source des différences** (fournisseur de modèle, auto-configuration Spring Boot, dérive de version) et, en cas de doute, quel fichier ou quelle doc tranchera. **Préserver la friction plutôt que l'effacer** : dans un framework inconnu, la friction est de l'information.

---

## 8. Quand skill + CLI bat MCP

Toutes les intégrations n'ont pas besoin de MCP.
- **Skill + CLI** : outil avec une CLI riche, une sortie prévisible et quelques workflows répétés par le projet.
- **MCP** : service avec une surface d'outils ciblée, des opérations structurées, OAuth, ou des ressources à inspecter sans passer par le shell.

**GitHub et Playwright** : essentiels, mais à grande surface. Un skill qui dit quelles commandes `gh` lancer, quels tests Playwright comptent et où est le rapport HTML peut être **plus économe en contexte** que tout exposer via MCP.

**Revirement sur Playwright :** le serveur MCP Playwright exposait tellement de méthodes que **la liste des outils consommait du contexte avant même le début du travail**. Avec la CLI via un skill, la session n'a besoin que du nom et de la description du skill. Pour les tests, la CLI produit aussi de **meilleurs artefacts** (fichiers de test durables, rapports HTML, captures, traces, commandes compatibles CI). Exception : sandbox ou cloud où la CLI ne peut pas tourner. (« Claude Code + Playwright est si bon que je n'ai plus d'excuse pour sauter les tests UI. »)

**Règle de conception :**

| Situation | Choix |
|---|---|
| L'autorité externe doit être interrogée via une interface ciblée et structurée | **MCP** |
| Workflow répétable étroit, outil sous-jacent large | **Skill + CLI** |
| Vérification à exécuter automatiquement et de façon déterministe | **Hook** |
| Fait stable de contexte | **Instructions de projet** |

La question : quelle option donne à Claude Code **l'interface la plus propre** et à l'humain **le contrôle le plus clair** ?

---

## 9. Parler à Codex : MCP ou CLI headless

Codex peut être un **serveur MCP** (Claude Code ouvre une conversation Codex comme un appel d'outil) ou être lancé en **CLI headless** (comme `claude -p`).

| | CLI headless | Serveur MCP (`codex mcp-server`) |
|---|---|---|
| Avantages | Plus simple, transparent, la sortie arrive dans le transcript, on peut **relancer la commande à la main** | Garde la **conversation vivante** entre appels (un outil pour démarrer un fil, un autre pour le continuer) ; remonte les **demandes d'approbation** de Codex comme événements structurés |
| Cible | Quelqu'un dans un terminal avec la CLI installée | Programmes appelants (Agents SDK) ou clients incapables de lancer un process (ex. Claude Desktop) |

Même règle que pour Playwright : **préférer la CLI, se replier sur MCP quand l'environnement ne peut pas en lancer une**. L'auteur, dans un terminal, appelle Codex en headless. (Chapitre 10 : revue croisée entre modèles.)

---

## 10. Conclusion du chapitre

L'argument habituel : MCP est **un port USB pour les applications IA**. L'analogie tient, avec un amendement :
- les connexions utiles sont celles où **le service en face possède quelque chose dont Claude Code a besoin** : MockHub possède mandats et preuves d'achat, SonarCloud le verdict qualité, Context7 la doc actuelle ;
- mais **un port USB ne dit pas quoi y brancher**. Brancher un serveur tentaculaire aux outils vaguement décrits, c'est la même erreur qu'accorder un accès shell large : **une surface de capacité grande ouverte avec de plus jolies étiquettes**.

Méthode inchangée : partir de la frontière de la tâche, nommer la frontière de confiance, exposer **la plus petite surface d'outils utile**, et vérifier le résultat **en dehors de la parole du modèle**.

> Accueillir les agents, mais **lire les reçus**.

---

## À retenir

1. **MCP = tool use standardisé et portable** : n'importe quel client découvre et invoque les outils d'un service ; Claude Code n'est qu'un client.
2. **Skill = lié à l'agent de code ; MCP = protocole.** MCP se justifie quand plusieurs clients doivent partager la capacité.
3. **MCP comme ports & adapters** : n'exposer que les opérations pertinentes plutôt que des credentials bruts.
4. **Ajouter les serveurs avec `claude mcp`**, inspecter et authentifier avec `/mcp` ; credentials par l'environnement, jamais dans le prompt ni dans Git ; attention à l'enveloppe `mcpServers` avec `add-json`.
5. **L'authentification fait partie de la frontière.**
6. **Inspecter la surface réelle** d'un serveur avant d'agir.
7. **Autorité minimale, lisible, révocable** (mandat plafonné, approbation requise, credential à usage unique) et **preuves vérifiables**.
8. **Demander au système qui possède la réponse** : SonarCloud pour la qualité, Context7 pour la doc, le dépôt d'exemples pour les idiomes.
9. **Préférer « trois idiomes séparés » à un mélange confiant** ; garder la friction.
10. **Skill + CLI souvent plus économe que MCP** pour les outils à grande surface (Playwright, GitHub) ; MCP en repli quand la CLI ne peut pas tourner.
11. **Un port USB ne dit pas quoi y brancher** : la plus petite surface utile, et vérifier hors de la parole du modèle.

*Chapitre suivant (8) : déléguer en interne à des sous-agents, des équipes d'agents ou des plugins réutilisables.*
