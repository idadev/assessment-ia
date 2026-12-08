# Résumé – Chapitre 6 : Skills et hooks

> L'appli météo est désormais une « cabane » terminée : testée, chargée en mémoire de projet, protégée par des permissions, secrets gérés, sandboxée. La suite du livre change d'échelle. La question n'est plus « comment faire ça une fois ? » mais **« comment le faire de façon répétable, dans un système qu'on ne peut pas tenir en tête d'un coup ? »**. Skills et hooks sont le premier pas dans cette direction.

---

## 1. Du prompt engineering au skill

Derrière le battage, le prompt engineering recouvre une vraie pratique : au lieu d'une requête d'une ligne, on écrit un **prompt structuré** qui nomme un rôle, donne le contexte, pose les conditions de départ et décrit ce qui compte comme « terminé ». (Le livre y revient formellement au chapitre 9.)

Mais cet effort semble perdu si on n'utilise le prompt qu'une fois. **Un skill rend un bon prompt réutilisable** : on l'enregistre, on lui donne un nom, on l'invoque quand le même type de travail revient.

- Nom officiel dans Claude Code : **Agent Skills**, accompagné d'une **spécification formelle**. L'idée commence à dépasser Claude Code (standard ouvert multi-éditeurs, agentskills.io).
- Au minimum, un skill = **un dossier portant le nom du skill** contenant **un fichier `SKILL.md`** : un peu de métadonnées en tête (quand l'utiliser) + un corps Markdown (le travail).
- Emplacement : `.claude/skills/my-skill/SKILL.md`, utilisable immédiatement.
- Il peut aussi lancer un script, appeler une CLI ou consulter un fichier de référence, sans que ce soit obligatoire.
- Pas besoin de partir de zéro : le plugin officiel **skill-creator** (marketplace `claude-plugins-official`) vous interviewe sur la tâche et génère le skill.

**Convention de casse du livre :** « skill » en minuscules pour un skill, « Agent Skills » pour la fonctionnalité, `SKILL.md` pour le fichier.

---

## 2. Des commandes personnalisées aux skills

### 2.1 Les commandes slash personnalisées

L'ancêtre : un prompt enregistré dans `.claude/commands/<nom>.md`, dont le nom de fichier devient une commande slash. Leur limite n'est pas d'être inutiles, c'est de ne pas pouvoir **empaqueter un workflow** avec fichiers annexes, métadonnées réutilisables ou politique d'outils.

Exemple `/docs` (`.claude/commands/docs.md`) : mettre à jour `README.md` et `CLAUDE.md`, les créer s'ils n'existent pas, générer `CLAUDE.md` comme le ferait `/init`. ⚠️ Ça modifie ou crée réellement ces fichiers.

| Portée | Commandes | Skills |
|---|---|---|
| Personnelle (tous les projets) | `~/.claude/commands/` | `~/.claude/skills/` |
| Projet | `.claude/commands/` | `.claude/skills/` |

Taper `/` permet de voir commandes et skills disponibles.

**Différence majeure :** une commande est invoquée **par l'utilisateur** ; un skill est souvent invoqué **par l'agent lui-même**, en fonction de sa description. On peut toujours l'invoquer soi-même, ou le rendre **explicite uniquement** pour garder une porte humaine.

### 2.2 Migrer la commande en skill

Anthropic recommande de porter les commandes en skills (les commandes restent supportées). Pour `/docs` : déplacer vers `.claude/skills/docs/SKILL.md` et ajouter un frontmatter `name` + `description`. **Le corps reste le même** ; la valeur ajoutée est dans le frontmatter.

**La description est cruciale :** Claude Code s'en sert pour décider si le skill est pertinent, et charge le corps complet seulement à l'invocation ou au match.
- « Aide au développement » = **une machine à brouillard**.
- « Met à jour README.md et CLAUDE.md pour refléter l'état actuel du projet » = **une vraie condition de correspondance**.

⚠️ **YAML multi-lignes :** une ligne de continuation non indentée sans indicateur de bloc casse le frontmatter. Le plus simple : une seule ligne, ou utiliser `>` (bloc replié), ou demander à Claude Code de vérifier.

**Dossier de skill avec fichiers annexes :**
```
.claude/skills/docs/
  SKILL.md
  templates/
  scripts/
  references/
```
Garder **le point d'entrée court** et pousser le volumineux dans `references/` ou des scripts. Un bon skill n'est pas une encyclopédie privée : il dit **quoi faire, quand consulter le matériel annexe et quoi renvoyer**.

**Ce que les skills permettent et que les commandes ne permettent pas** (vu dans la migration de `modernize-java`, `onboard`, `security-review`) : déclenchement par chemin, pré-approbation d'outils (`allowed-tools`), invocation explicite uniquement, contexte forké, substitution d'arguments.

Exemple `pr-check` :
- `disable-model-invocation: true` → l'agent ne peut pas le déclencher seul ;
- `allowed-tools` → pré-approuve un ensemble étroit (`Read`, `Glob`, `Grep`, `git status`, `git diff`, `./gradlew test`).

> ⚠️ C'est **une commodité dans le modèle de permissions du chapitre 5, pas un sandbox.** Le skill peut dire « ne pas pousser, déployer ou toucher aux secrets », mais **les vrais arrêts** relèvent des règles de permission, de `disallowed-tools` ou des hooks.

> ⚠️ Si un skill et une commande ont le même nom, **le skill gagne** (pratique pendant une migration).

---

## 3. Trois formes de skills

### 3.1 Un skill peut être un dialogue : `/image-prompt`

Créé avec skill-creator en lui donnant les billets de blog et la doc de Google sur le prompting d'images. Résultat : ~250 lignes générées, un **dialogue** qui pose des questions ciblées (sujet, décor, ambiance, composition, lumière, usage, texte, ratio, images de référence), **pas toutes d'un coup** : d'abord les détails manquants qui changeraient le plus le résultat.

Exemple : `/image-prompt un mouflon Marco Polo lisant mon nouveau livre O'Reilly dans un bureau douillet`. Le skill a demandé : texte exact de la couverture, support et couleur/niveaux de gris, ratio et image de référence. Après réponse (couverture réelle, impression en niveaux de gris, 4:5, référence jointe), il a produit un prompt final **en expliquant ses choix** au lieu de répéter la demande. Le prompt, donné au générateur d'images de Gemini, a produit la figure (le mouflon sur la couverture lit sa propre couverture).

**Ce qui compte n'est pas le modèle d'image** : le skill transforme une idée vague en **prompt précis et testable**. Description multi-lignes avec `>`, incluant les mots déclencheurs. Invocation explicite ici, mais elle se déclencherait aussi automatiquement sur la description.

### 3.2 Un skill peut envelopper un outil local : osquery

**osquery** = moniteur système open source interrogeable en SQL (processus, réseau, fichiers…), via la CLI `osqueryi`. Problème : il faut connaître tables, colonnes et dialecte SQL, et la sortie est du JSON peu lisible. **Le vrai gain du skill est la traduction** : question en langage naturel → requêtes → réponse lisible.

`/osquery pourquoi mon ventilateur tourne ?` : le skill **n'a pas répondu de mémoire**. Il a vérifié l'installation (5.23.0) puis lancé trois requêtes `osqueryi --json` :

| Étape | Requête | Pourquoi |
|---|---|---|
| 1 | `fan_speed_sensors` | Régime réel vs min/max |
| 2 | `temperature_sensors` | Chaleur qui ferait tourner le ventilateur |
| 3 | Top 5 des processus par temps CPU | Suspects habituels |

Verdict : ventilateurs à ~1 tr/min de leur minimum, températures basses (35 °C max sur le radiateur GPU), aucun processus ne signalant une charge actuelle. **La réponse utile était négative** : le skill a rapporté ce que montraient les données **au lieu de désigner un coupable**.

Forme idéale car **l'exécutable existe déjà**. L'auteur avait d'abord écrit un serveur MCP osquery (Spring AI, chapitre 7) ; utile comme exercice, mais pour Claude Code en local, un skill qui appelle `osqueryi --json` est bien plus léger.
- **Skill** : un seul agent avec accès shell local.
- **MCP** : capacité à partager entre plusieurs clients.

### 3.3 Un skill peut envelopper une API distante : here.now

Service de publication web pensé pour les agents : créer un site, uploader des fichiers, finaliser → URL sur `{slug}.here.now`. API REST simple en trois étapes.

- Avant : on lisait la doc et on écrivait des appels curl ou un petit client.
- Maintenant : on demande à l'agent de publier, il suit le workflow encodé dans le skill (script `publish.sh` fourni, dépendances `curl`, `file`, `jq`). Installation : `npx skills add heredotnow/skill --skill here-now -g`.
- **Les requêtes GET/POST sont la syntaxe de l'API ; le skill en apporte la sémantique.**

Tendance de fond : les éditeurs **documentent l'API, puis livrent un skill** qui apprend à l'agent comment l'utiliser. **La doc reste la référence ; le skill devient le parcours d'onboarding des agents.** (Ce n'est pas une recommandation du service.)

Contreparties : on publie sur Internet ; les sites anonymes peuvent expirer en 24 h s'ils ne sont pas réclamés ; les clés d'API demandent les mêmes précautions que tout credential ; il faut faire confiance aux scripts.

---

## 4. Trop de skills

**Sécurité :** un skill est un prompt, souvent tiers, que l'agent invoque **automatiquement**. **Traiter un skill qu'on n'a pas écrit comme du code non audité : le lire, ou ne pas l'installer.** (Chapitre 10 : injection de prompt via la sortie de tests.)

**Ambiguïté :** l'agent compare chaque requête aux descriptions. Plus il y a de skills qui couvrent le même terrain, plus il risque **de choisir le mauvais**.

**Collision de noms :** un skill ElevenLabs portait le même nom que la commande intégrée `/agents`. En pleine formation, la commande ne marchait plus car le skill était déclenché à sa place. Les skills de plugin sont aujourd'hui généralement **préfixés par l'éditeur**, mais un skill personnel ou projet non préfixé peut encore masquer une commande.

> **Conseil :** préfixer les skills destinés à être partagés ou installés globalement. `docs` convient dans un projet où tout le monde sait ce que ça veut dire ; un skill public ou global gagne à porter un préfixe de source ou de domaine.

**Arithmétique :** une demi-douzaine de skills, on s'en souvient ; trente, cinquante ou cent, on ne sait plus ce qu'on a. **Trop d'une bonne chose n'est pas forcément bon.**

**Quand créer un skill ?** Quand une procédure se répète : **avoir donné la même instruction trois fois** est le signal habituel. (Chapitre 9 : skill de checklist de PR à grande échelle.)

---

## 5. Les hooks : ce qui doit arriver automatiquement

**Les skills sont des instructions au modèle. Les hooks sont autre chose** : ils s'exécutent à un point défini du cycle de vie de Claude Code.

- Événements courants : `SessionStart`, `UserPromptSubmit`, `PreToolUse`, `PostToolUse`, `Notification`, `Stop` (fin de réponse de l'agent principal). La liste dépend de la version : vérifier la doc.
- Types de handlers : commandes shell, endpoints HTTP, outils MCP, vérifications par prompt envoyées à un modèle, vérifications par agent.

> **Utiliser un hook quand une règle ne doit pas dépendre de la mémoire de l'agent.**

Structure : **un événement déclenche → un matcher filtre → un handler s'exécute**. Exemple : `PostToolUse` avec matcher `Edit|Write` qui lance un script de vérification de format.

### 5.1 L'exemple Pixoo64

Problème : quand Claude Code travaille plusieurs minutes, l'auteur passe à autre chose. Comment savoir que c'est fini, ou pire, que l'agent **attend une réponse ou une permission** ?

Solution : un petit écran pixel **Pixoo64** (64×64, affiche d'habitude la météo), piloté via le projet open source **pixoo-rest** (API REST, serveur en conteneur Docker).
- Hook **`Stop`** → écran **vert**, « DONE ».
- Hook **`Notification`** avec matcher `permission_prompt` → écran **jaune**, « INPUT? ».
- Étendu aux autres agents avec d'autres couleurs (Codex : bleu et violet) : on voit d'un coup d'œil **quel agent** a fini ou attend.

Leçon portable : un hook peut mettre à jour **n'importe quelle surface de statut à faible enjeu** (notification, dashboard, canal de chat, petit écran). Les scripts doivent **sortir proprement si la cible est indisponible** : **les hooks d'ambiance ne sont pas porteurs**.

### 5.2 Bons candidats à grande échelle

- Rejeter une création de tâche sans plan de test.
- Bloquer l'édition directe de fichiers générés.
- Lancer un lint rapide après des modifications frontend.
- Vérifier qu'une migration a été ajoutée quand des entités ont changé.

**Les meilleurs hooks** sont petits, rapides, lisibles, ciblés, et disent **ce qui s'est passé et comment corriger**. **Les pires** sont des moteurs de politique secrets qui bloquent sans raison claire.

**Hooks par prompt ou par agent :** utiles pour des portes de revue, mais **un modèle qui juge n'est pas un test déterministe**. Si la frontière doit être dure, la garder déterministe ou l'appliquer hors de Claude Code. (Chapitre 10 : un hook qui repère des changements non commités et propose une revue en arrière-plan. C'est de l'**orchestration, pas de l'application de règles** : le hook rend la revue difficile à oublier, il ne transforme pas le verdict d'un modèle en équivalent de la CI.)

**Complémentarité avec le chapitre 5 :**
- permissions → « **qu'est-ce qui a le droit de s'exécuter ?** »
- hooks → « **qu'est-ce qui doit se passer quand ça s'exécute ?** »

---

## À retenir

1. **Un skill rend un bon prompt réutilisable** : un dossier, un `SKILL.md`, un frontmatter `name` + `description`.
2. **Les commandes personnalisées sont à migrer en skills** ; le corps change peu, la valeur est dans le frontmatter.
3. **La description est la condition de correspondance** : précise, avec les mots déclencheurs. Attention au YAML multi-lignes.
4. **Point d'entrée court, matériel lourd dans des fichiers annexes.**
5. **`disable-model-invocation` et `allowed-tools`** = commodités, pas un sandbox ; les arrêts durs passent par permissions, `disallowed-tools` ou hooks.
6. **Trois formes** : dialogue (`/image-prompt`), enveloppe d'outil local (osquery), enveloppe d'API distante (here.now). Les éditeurs livrent désormais des skills comme parcours d'onboarding pour agents.
7. **Skill local vs MCP** : un agent avec shell → skill ; plusieurs clients → MCP.
8. **Lire un skill tiers avant de l'installer**, limiter leur nombre, **préfixer** ceux qu'on partage.
9. **Règle des trois fois** pour décider de créer un skill.
10. **Hooks = ce qui ne doit pas dépendre de la mémoire de l'agent** : petits, rapides, lisibles, explicites ; déterministes quand la frontière doit être dure.
11. **Ni les skills ni les hooks ne rendent l'agent plus autonome ; ils le rendent plus fiable.**

*Chapitre suivant (7) : passer des instructions packagées aux capacités packagées, avec MCP quand un workflow a besoin d'une frontière de service vivante.*
