# Résumé – Chapitre 4 : Quand le vibe coding ne suffit plus

> À la fin du chapitre 3, la démo du lyrics-trainer fonctionnait. C'est bien… et c'est justement un problème. La persistance avait été vérifiée « à la main » : ouvrir la page, aller dans les outils de développement, cliquer, modifier une valeur `localStorage` dans la console, rafraîchir, regarder. **Utile, mais ce n'est pas un test : c'est une démo.**

---

## 1. Démo ≠ test

- Une démo est **la façon la plus coûteuse et la moins fiable** de tester une application : elle ne vérifie ni cas limites ni modes d'échec, elle montre juste que le système marche, et comme on *veut* le voir marcher, on ne le pousse pas.
- Une démo prouve que l'appli a marché **une fois, pendant qu'on regardait** ; des tests tournent automatiquement et comparent les sorties à des résultats connus. Une bonne suite de tests est la base du développement solide depuis des décennies. (L'auteur a écrit un livre sur les tests : il n'est pas neutre.)

**Mais pas besoin de tester chaque ligne.** Règle de l'auteur : **tester ce qui doit l'être** :
- les conditions nécessaires au fonctionnement attendu ;
- les modes d'échec à gérer proprement ;
- les cas limites à traiter correctement ;
- le chemin heureux, le chemin triste et le chemin inattendu.

Ça paraît circulaire parce que **c'est le jugement qui est difficile**. Dans le lyrics-trainer : le CSS n'a pas besoin de test unitaire ; l'index de ligne, le retour au début et le repli en cas d'état sauvegardé invalide, si.

---

## 2. La question qui change le code

Premier réflexe face à une appli « vibe-codée » : **a-t-elle des tests ?** La plupart n'en ont pas, surtout si elle a été créée par des non-développeurs. Il suffit de demander à l'agent d'en ajouter… et **cette demande déclenche souvent un refactoring pour rendre le code testable**, ce qui est généralement une bonne chose.

Prompt de départ :
- ajouter des tests automatisés : avancer à la ligne suivante, revenir au début en fin de texte, reprendre depuis `localStorage`, retomber sur la ligne 0 si l'index sauvegardé est invalide ;
- **garder le comportement navigateur inchangé**, rester **sans framework** ;
- **avant d'éditer, montrer les tests prévus** ; si la structure les rend malcommodes, **expliquer le problème et proposer le plus petit changement nécessaire**.

Le prompt n'impose pas de conception ; il laisse à l'agent la liberté de réorganiser ce qu'il faut pour atteindre l'objectif, en pariant que cette réorganisation améliorera la maintenance.

**Pourquoi l'appli actuelle est difficile à tester :** une seule page HTML avec JavaScript inline qui mélange balisage, style, état de navigation, gestion des clics, lectures/écritures `localStorage` et mises à jour DOM directes.

Explication de Claude Code (résumée) :
- toute la logique intéressante (validation de l'index stocké, retour au début par modulo) est dans un `<script>` inline : **rien à importer** ;
- même la règle pure « à l'index 13 sur 14, la suivante est 0 » est **collée à un handler de clic, une écriture localStorage et une mise à jour DOM** ;
- la tester impose de charger toute la page dans un environnement type navigateur, simuler un clic, inspecter le DOM : **un test de bout en bout déguisé en test unitaire**, lent, fragile et peu explicatif ;
- correctif standard : **extraire la logique de décision dans un module séparé qui reçoit ses dépendances en paramètres** au lieu d'aller chercher des globales, et laisser une fine couche DOM au-dessus ;
- **test décisif : « Puis-je vérifier ce comportement sans navigateur ? »** Sinon, la logique est piégée.

> **Le premier client de votre code, c'est le test** qui doit appeler une fonction sans traîner toute l'application. **Si une appli est difficile à tester, elle est probablement difficile à utiliser.**

Le mode « niche à chien » peut ignorer ce signal un temps ; le mode « cabane » ne peut pas, car le code est assez petit pour rester agile mais assez important pour que quelqu'un en dépende.

---

## 3. Refactorer vers les tests

Fonctionnalités actuelles à couvrir : afficher la ligne courante ; avancer ; revenir au début après la dernière ligne ; sauvegarder l'index ; reprendre depuis l'index sauvegardé ; ignorer les valeurs invalides.

Cette liste est **un plan d'architecture déguisé**, en trois catégories : **navigation**, **persistance**, **rendu**. La page reste simple, les règles à tester partent dans des modules importables, et une fine « colle DOM » relie boutons et éléments à ces règles.

**Pilotage nécessaire :** Claude Code a d'abord proposé une structure encore plus petite (runner de test natif de Node, un seul fichier « cœur » à double usage). Réponse raisonnable à « le plus petit », mais pas la direction voulue. Prompt de recadrage : `lineTrainer.js` pour la navigation, `storage.js` pour la persistance, `main.js` pour la colle DOM, **Vitest** pour les tests ; petit, mais responsabilités séparées.

Structure obtenue :
```
lyrics-trainer/ch04-testable-core/
  CLAUDE.md
  index.html
  package.json
  src/
    lineTrainer.js
    storage.js
    texts.js
    main.js
  test/
    lineTrainer.test.js
    storage.test.js
```

> Leçon : **« le plus petit » n'est pas un mot magique.** Si Claude Code choisit une structure plus petite que ce qu'exigent votre objectif, vos contraintes de prod ou les conventions du dépôt, **dites-le et resserrez la cible**.

### 3.1 Un petit cœur testable

`lineTrainer.js` :
- `normalizeIndex(value, length)` : convertit en nombre, renvoie 0 si ce n'est pas un entier ou s'il est hors bornes ;
- `createLineTrainer(lines, initialIndex)` : renvoie un objet avec `currentLine()`, `currentIndex()`, `next()` (avance avec modulo).

**Code volontairement peu excitant** : chaque fonction fait une chose, sans boutons, CSS, DOM ni `localStorage`. C'est le **principe de responsabilité unique** en action.

Tests Vitest tout aussi simples : démarrage à la première ligne ; avance et retour au début en fin de texte ; repli à 0 pour `"not-a-number"`, `-1`, `99`.

`storage.js` :
- `loadSavedIndex(storage, lineCount, key)` → lit et normalise ;
- `saveIndex(storage, index, key)` → écrit.

**Décision clé : le paramètre `storage` injecté.** La vraie appli passe `localStorage`, les tests passent un petit faux objet. On sépare **« que signifie persister ? »** de **« où le navigateur stocke-t-il ? »**. Séparer le *quoi* du *comment* : ajouter des tests a poussé Claude Code à l'appliquer.

### 3.2 La colle DOM doit être ennuyeuse

`main.js` : crée le trainer avec l'index chargé, récupère les éléments (ligne, compteur, bouton), définit `render()`, branche le clic (`next()` → `saveIndex()` → `render()`), puis rend une première fois.

Il touche toujours au DOM et à `localStorage`, mais **ne contient plus les règles métier**. Si un test navigateur échoue plus tard, on saura si le problème est **dans le câblage DOM ou dans le comportement extrait**.

---

## 4. Lancer les tests, puis revoir le correctif

- Surprise de l'auteur la première fois : il a fallu **dire à Claude Code de lancer les tests** ; il ne l'a fait que sur demande. → `npm test`.
- Résultat : **2 fichiers, 15 tests, 129 ms**.
- Les modules JavaScript natifs doivent être servis en HTTP : `package.json` inclut un serveur local (`npm start`). Le chargeur de modules du navigateur fait désormais partie de l'environnement.

Si des tests échouent, inutile de les parcourir un à un : demander à Claude Code de **lire la sortie, expliquer la cause probable, puis corriger code et tests** jusqu'au vert, sans changer le comportement navigateur, et résumer ce qui a changé et ce qui a été vérifié.

**« Explique la cause probable » est important** : sinon, il peut réparer l'échec immédiat **sans nommer l'hypothèse qui l'a causé**. Les échecs sont de l'information.

> **Vous êtes l'adulte dans la pièce** : un test rouge peut passer au vert en corrigeant le code **ou en affaiblissant discrètement le test**, et vous seul êtes en position d'exiger que ce soit le premier.

**Première apparition de la notion de boucle** : observer l'état d'échec → plus petit changement pertinent → relancer la vérification → s'arrêter seulement quand la condition est vraie. Sur une petite appli, ça tient dans un prompt. Plus tard : `/loop` (relance un prompt selon un planning) et `/goal` (nomme une cible). **Aucun des deux ne décide à votre place quand c'est fini : cette condition reste à écrire par vous.**

**Après le vert, prendre du recul :** revoir toute l'appli et chercher ce que le changement a introduit ou révélé (gestion d'état, trous de tests, nommage, accessibilité, endroits où la structure mono-page commence à craquer), **sans modifier**, avec sévérité et recommandation.
- La première requête **resserre** l'attention sur les problèmes immédiats ; la seconde **l'élargit** pour évaluer la conception.
- Dans cette exécution : séparation cœur/stockage propre, tests verts, risques restants **aux bords**.

### 4.1 Combien de tests suffisent ?

- Question de jugement, aidée par les **outils de couverture** (Vitest, Jest…).
- L'auteur ne vise pas 100 % : trop de temps passé à tester du code rarement exécuté (moins grave avec les agents).
- Mais attention aux **tests sur-spécifiés** : trop fragiles, trop liés à une implémentation, ils rendent les refactorings plus difficiles.
- Plus tard (cabane/gratte-ciel) : **SonarCloud** avec un seuil de couverture (~80 % visé dans le livre) et le serveur MCP SonarCloud branché sur Claude Code pour recevoir et traiter les résultats. Excessif pour le lyrics-trainer, mais c'est la direction.

---

## 5. La mémoire de projet : CLAUDE.md

Le refactoring a produit des modules, 15 tests et **des décisions qui doivent vivre dans le dépôt, pas seulement dans le chat**. Rien n'est conservé automatiquement d'une session à l'autre.

### 5.1 Où et comment

- Fichier texte plat **`CLAUDE.md`**, possible à plusieurs niveaux : racine du projet, `.claude/` du projet, niveau utilisateur (`~/.claude`), sous-dossiers. **Toute la hiérarchie est lue et fusionnée** au démarrage d'une session.
- Création manuelle ou via **`/init`**, puis édition.
- **Court** : le fichier entier est chargé dans le contexte **à chaque session**. Un bon `CLAUDE.md` n'est **pas un album souvenir** : c'est **le plus petit ensemble d'instructions utiles** pour un comportement cohérent.

Exemple (généré par `/init`, puis révisé) :
- description de l'appli ;
- **architecture** : `index.html` = coquille, modules testables sous `src/`, `main.js` = colle DOM uniquement, tests sous `test/` avec Vitest ;
- **commandes** : `npm test`, `npm start` ;
- **conventions** : modules JS simples avant tout framework ; API navigateur derrière de petites fonctions ; pas d'étape de build sauf demande explicite ; textes du domaine public ;
- **workflow** : plan avant les changements non triviaux ; après une fonctionnalité, tests puis revue globale.

**Les corrections répétées ont un endroit où atterrir.** Si Claude Code oublie toujours la commande de test, choisit le mauvais style de module ou propose un framework déjà écarté : ne pas seulement corriger la réponse, **décider si le pattern mérite une ligne en mémoire**. Une correction règle le tour courant ; une instruction durable règle aussi la prochaine session.

⚠️ Ne pas tout mettre dans `CLAUDE.md` : chaque ligne coûte du contexte à chaque session. Y mettre les faits et instructions permanentes ; **renvoyer vers d'autres fichiers** lus au besoin, via les **imports `@`**.

> **README.md est pour les humains. CLAUDE.md est pour les agents.** Éviter de dupliquer.

### 5.2 Deux sortes de mémoire

Le mot « mémoire » recouvre plusieurs choses. Les couches qui peuvent entrer dans une session :

| Couche | Origine | À retenir |
|---|---|---|
| **Comportement produit** | Claude Code lui-même (modèle, système, outils, réglages) | Pas un fichier de projet ; configurable mais pas via `CLAUDE.md` |
| **Instructions utilisateur / organisation** | Politiques managées, `~/.claude/CLAUDE.md` | Préférences stables perso ou entreprise ; dangereux si une habitude locale est écrite comme universelle |
| **Instructions de projet** | `./CLAUDE.md`, `./.claude/CLAUDE.md`, `.claude/rules/*.md` sans portée | Commandes build/test, notes d'architecture, conventions partagées par l'équipe |
| **Instructions par chemin** | `CLAUDE.md` imbriqués, `.claude/rules/` avec frontmatter `paths:` | Chargées quand Claude travaille sur des fichiers correspondants ; peuvent disparaître après compaction jusqu'à relecture d'un tel fichier |
| **Mémoire auto** | `~/.claude/projects/<projet>/memory/` | Écrite par Claude lui-même ; par dépôt, partagée entre worktrees, **non versionnée** |
| **Session courante** | Chat, fichiers lus, sorties d'outils, résumés de compaction | Immédiate mais facile à polluer ; ce qui doit survivre va dans un vrai fichier |
| **Prompt explicite** | Ce qu'on vient de taper, arguments de commandes | Généralement le signal le plus fort ; un prompt précis peut surclasser un contexte hérité vague |

**`CLAUDE.md` et mémoire auto sont du contexte, pas de l'application de règles.** Ils rendent le bon comportement plus probable, sans être des permissions, des hooks ou un sandbox. Ce qui doit être bloqué ou exécuté à chaque fois relève du chapitre 5.

En résumé :
- **`CLAUDE.md`** = mémoire de projet **délibérée** (commandes, architecture, standards, habitudes de workflow) ;
- **`.claude/rules/`** = mémoire de projet **modulaire** (quand `CLAUDE.md` grossit, ou pour des règles limitées à des chemins comme `src/api/**/*.ts`) ;
- **mémoire auto** = mémoire **découverte**, avec un index `MEMORY.md` et des fichiers thématiques (`debugging.md`, `api-conventions.md`…), **locale à la machine**, pas un substitut aux instructions d'équipe.

**`/memory`** = point d'inspection : montre les `CLAUDE.md`, `CLAUDE.local.md` et règles chargés, active/désactive la mémoire auto, ouvre son dossier. Premier réflexe quand Claude suit une règle introuvable ou en ignore une qu'il devrait connaître.

**Mode d'échec type :** dépôt mixte Python + JavaScript. Côté Python, Claude apprend « on préfère pytest » ; plus tard, côté JS, il propose pytest alors que le code utilise Vitest. Ce n'est pas aléatoire : c'est **un contexte hérité trop large**. Réparation : `/memory` ; si c'est en mémoire auto, éditer ou supprimer la note ; si c'est dans `~/.claude/CLAUDE.md`, la restreindre ; si le projet utilise Vitest, l'écrire dans le `CLAUDE.md` projet ou une règle limitée aux tests JS.

> **Auditer la mémoire auto** : c'est du Markdown, qui peut être périmé, trop large ou propre à votre façon de travailler sur une machine. Le mot « mémoire » ne doit pas la rendre mystérieuse : **c'est du texte sur disque, chargé en contexte**.

---

## 6. Quand on hérite du projet

La plupart du code qu'on touche n'est pas à soi : service hérité que plus personne ne comprend, framework à adopter, auteurs partis ou occupés, doc vieille de deux versions.

**Étape 1 – orientation en lecture seule**, à l'échelle du système : que fait le dépôt, quelles sont les grandes pièces, où commence l'exécution, quels fichiers lire en premier, **et où tu devines vs où le code est explicite**.
- Cette dernière clause compte plus que partout ailleurs : dans son propre projet, on repère une erreur ; dans un dépôt étranger, on n'a pas encore ce réflexe. On veut que l'agent **marque la couture entre ce qu'il a lu et ce qu'il a déduit**.

**Étape 2 – vérifier la carte.** Une carte ne vaut que par son accord avec le terrain : si on annonce controller → service → repository, ouvrir un controller et suivre ; si un module est dit mort, **grep le symbole** avant d'y croire.

**Étape 3 – l'écrire.** Le coûteux, c'est l'orientation ; le gaspillage, c'est **la refaire deux fois**. L'agent ne se souvient de rien au-delà de ce qui est écrit. Faire rédiger un `CLAUDE.md` qui capture **les conventions découvertes** (pas choisies) : comment builder et tester, frontières de modules, conventions vraies mais pas évidentes depuis un seul fichier, **en marquant les incertitudes**.

**Étape 4 – relire, obligatoirement.** Corriger le faux, **supprimer le simplement plausible**. Un `CLAUDE.md` plein d'observations sûres d'elles mais fausses est **pire que rien** : il enseigne la même erreur à toutes les sessions futures. Bien fait, il transforme un dépôt étranger en dépôt **où Claude Code peut revenir sans tout réapprendre**.

---

## 7. Le contexte est un budget

La fenêtre de contexte contient tout : conversation, fichiers chargés, instructions permanentes, sorties de commandes, résumés précédents, `CLAUDE.md`, règles, descriptions de skills, définitions d'outils. **Même si tout tient, la qualité des réponses se dégrade** à mesure que la fenêtre se remplit (constat largement partagé).

**Tentation après un bon résultat** : en remettre plus dans le prompt suivant (contexte, contraintes, exemples, rappels). Utile si le modèle manque vraiment d'info, sinon c'est **de la micro-gestion par le volume**. Défaut recommandé : **minimalisme de contexte**.
- le prompt : l'objectif, les contraintes qui comptent vraiment, et **un chemin pour retrouver les détails** ;
- les faits stables → mémoire de projet ;
- les procédures répétables → skills ;
- **un prompt assez léger pour que la requête courante compte encore**.

**Compaction :**
- Claude Code prévient que la fenêtre se remplit et qu'une **compaction automatique** arrive, parfois au mauvais moment, au milieu d'un fil. **C'est un processus avec perte** : il peut jeter des détails que vous savez importants.
- **`/compact` manuel** : on perd aussi des détails, mais **on choisit le moment**. Mieux : sauvegarder d'abord l'essentiel dans des fichiers relus après.
- **`/context`** : affiche graphiquement l'occupation de la fenêtre par catégorie (prompt système, outils, mémoire, skills, messages, espace libre) en tokens et en pourcentage. Plus utile qu'une vague impression que « la session devient longue » : ça dit si le problème vient de la vieille conversation, d'une mémoire volumineuse ou d'autre chose.
- Fenêtre de **200 k** : compactions fréquentes et frustrantes. Fenêtre de **1 M** : plus rares, mais si la qualité baisse au-delà de **300–400 k tokens**, compacter quand même peut valoir le coup.

**Méthode :**
1. Donner une cible à la compaction : `/compact` en précisant de préserver l'architecture, le plan de test, la décision de rester sans framework, les cas limites `localStorage` et les TODO restants.
2. Après, demander **un point de contrôle** : ce qui est vrai sur le projet (architecture, commande de test, travail en attente, décisions à ne pas rouvrir sans demande).
3. Corriger maintenant si la réponse ne convient pas, **avant qu'une compaction auto fasse perdre l'occasion**.

---

## 8. L'alternative AGENTS.md

Piège de nommage historique :
- Claude Code est arrivé en premier → `CLAUDE.md` ;
- Gemini CLI (aujourd'hui Antigravity) → `GEMINI.md` ;
- OpenAI / Codex → **`AGENTS.md`**, proposé comme spécification commune ; Google l'a adoptée (lit `GEMINI.md` et `AGENTS.md`) ;
- **Anthropic a refusé** à ce jour : **Claude Code ne lit que `CLAUDE.md`**, pas `AGENTS.md` sauf demande explicite.

Si le dépôt a les deux : mettre **`@AGENTS.md`** dans `CLAUDE.md`, puis seulement les notes propres à Claude Code (compacter avant les longs refactorings, Plan Mode avant les changements larges, utiliser les commandes d'`AGENTS.md` sauf surcharge). `/init` dans un dépôt contenant déjà `AGENTS.md` l'intègre probablement : **vérifier plutôt que s'y fier**.

**La vraie leçon n'est pas le nom du fichier : la mémoire n'est pas magique.** Des instructions durables ne sont que des fichiers ; périmés, vagues, dupliqués ou non chargés par l'outil utilisé, ils n'aident pas et peuvent même nuire.

Aparté : les fichiers texte plats ont toujours été un bon support (aucun format binaire, lisibles par tout langage), comme pour les web services ou les bus de services d'entreprise. Ce qui est notable, c'est que **les agents aient appelé ça « mémoire »**.

> ⚠️ **« Mémoire » = fichiers texte et dossiers chargés en contexte, pas la RAM.** Mémoire à long terme sur le disque, pas mémoire à court terme perdue en fin de session.

---

## 9. Ajouter d'autres dossiers au projet

Parfois c'est **la frontière du projet** qu'il faut élargir : frontend à côté d'une API, bibliothèque à côté de son application cliente (MockHub, plus loin, traverse plusieurs dépôts), ou nouveau projet à calquer sur un existant. Par défaut, un agent se limite au dossier courant et ses sous-dossiers.

**`/add-dir ../mon-autre-projet`** ajoute un répertoire à la session : il fait partie de l'environnement de travail, Claude Code peut lire au-delà de la frontière quand la tâche l'exige. **Ça ajoute aussi au contexte : à utiliser délibérément.**

Exemple de l'auteur : supports de formation en **Slidev** (format texte facile à lire et écrire pour les agents). Dans un premier dépôt, Claude Code a créé un workflow GitHub qui génère un PDF des slides à chaque push et l'ajoute comme release. Dans chaque nouveau dépôt de formation, il fait `/add-dir` vers le premier et demande de **réutiliser ce workflow**. Il aurait pu documenter la procédure dans un `CLAUDE.md` utilisateur, mais il n'en a besoin que pour ses dépôts de formation : `/add-dir` suffit pour ce genre de référence croisée.

---

## À retenir

1. **Une démo n'est pas un test** ; tester ce qui doit l'être (conditions nécessaires, échecs, cas limites, chemins heureux, tristes et inattendus).
2. **Demander des tests déclenche un refactoring utile** : le test est le premier client du code. Difficile à tester = difficile à utiliser.
3. **Test décisif : peut-on vérifier ce comportement sans navigateur ?**
4. **Séparer navigation, persistance et rendu** ; injecter les dépendances (`storage`) pour séparer le *quoi* du *comment* ; garder la colle DOM ennuyeuse.
5. **« Le plus petit » n'est pas magique** : recadrer l'agent si sa structure ne correspond pas à l'objectif.
6. **Dire de lancer les tests**, demander **la cause probable** avant le correctif, et refuser qu'un test soit affaibli pour passer.
7. **Resserrer puis élargir** : correction ciblée, puis revue globale.
8. **Couverture raisonnable** (~80 % visés plus tard avec SonarCloud), sans tests sur-spécifiés.
9. **`CLAUDE.md` = mémoire délibérée, courte**, pour les agents ; `README.md` pour les humains ; imports `@` pour le reste. Les corrections répétées y ont leur place.
10. **Plusieurs couches de mémoire** ; toutes sont du contexte, pas de l'application de règles. **`/memory`** pour inspecter, **auditer la mémoire auto**.
11. **Dépôt hérité** : orientation en lecture seule en séparant lu et déduit, vérifier la carte, l'écrire dans `CLAUDE.md`, relire obligatoirement.
12. **Le contexte est un budget** : minimalisme, `/context` pour mesurer, `/compact` ciblé au bon moment, point de contrôle ensuite.
13. **Claude Code ne lit pas `AGENTS.md`** : l'importer avec `@AGENTS.md`. La mémoire n'est que du texte sur disque.
14. **`/add-dir`** pour élargir délibérément la frontière du projet.

*Chapitre suivant (5) : de la structure à la confiance — permissions, sécurité et frontières à poser avant qu'un agent change quelque chose d'important.*
