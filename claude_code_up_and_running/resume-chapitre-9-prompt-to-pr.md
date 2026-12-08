# Résumé – Chapitre 9 : Du prompt à la pull request

> Fil rouge : une seule fonctionnalité de MockHub (plateforme de billetterie Spring Boot / React / PostgreSQL) suivie de bout en bout : **l'étape « revue de commande » entre le panier et le paiement** (issue GitHub #39).

---

## 1. L'idée centrale

Le chemin d'une fonctionnalité reste le même avec ou sans agent : **prompt → plan → implémentation → vérifications → pull request**. Claude Code ne change pas la forme de ce chemin, il change **la place du développeur** dessus :

- l'agent produit le code (la partie mécanique) ;
- l'humain fournit la direction, les conditions de succès, la vérification et le jugement.

Le niveau de formalisme dépend de l'échelle :

| Échelle | Caractéristiques |
|---|---|
| **Niche à chien** (petit projet perso) | On décrit, on regarde, on teste, on commit. Impact limité. |
| **Cabane** (quelqu'un dépend du code) | Branche, plan avant édition, tests obligatoires avant merge. |
| **Gratte-ciel** (projet multi-couches) | Backend + frontend + BDD + tests + CI + SonarCloud + déploiement. Le process doit porter ce que la mémoire humaine ne peut pas retenir. |

La **pull request** est l'ancre du chapitre car elle force à répondre à : qu'est-ce qui a changé ? pourquoi ? comment c'est vérifié ? quels risques restent ? que doit relire un humain ? le système est-il plus ou moins maintenable ?

---

## 2. Partir d'une issue bien bornée

- À l'échelle « gratte-ciel », tout commence par une **issue** ou une tâche explicitement délimitée : critères de succès, hors-périmètre, surfaces autorisées à changer.
- Avant même l'issue, l'auteur utilise Claude Code comme partenaire produit (« quelles fonctionnalités nous manquent ? », « quelle est la prochaine étape logique ? »), puis lui fait transformer l'idée retenue en issues.
- L'issue #39 listait **six améliorations** du checkout : c'était un mini-backlog, pas une tâche. Avec Claude Code, elle a été réduite à **une seule tranche** (*slice*) : la plus petite unité implémentable et vérifiable seule → l'étape de revue de commande.
- Le premier prompt **nomme la frontière** avant de demander du code : se limiter à ce sous-point, et ne pas toucher au chemin de paiement agentique (MCP/ACP).

---

## 3. Définir ce que « terminé » veut dire : la spec de travail

### Le vocabulaire du Design by Contract (DbC)

| Terme | Sens appliqué à un agent |
|---|---|
| **Postconditions** | Ce qui doit être vrai à la fin de la tranche (comportement observable, preuves vérifiables). On commence par là. |
| **Préconditions** | Ce qui doit déjà être vrai pour que le travail soit possible (état du repo, données de test, variables d'env, permissions). Elles découlent souvent des postconditions. |
| **Invariants** | Ce qui doit rester vrai pendant toute la modification (règles de sécurité, compatibilité des données, API publiques). |
| **Critères négatifs** | Ce qui ne doit **pas** arriver (pas de vrai moyen de paiement, pas d'affaiblissement des validations, pas de nouvelle dépendance…). |

Exemple de la pile : après `push(x)`, la pile a un élément de plus et `x` est au sommet ; `pop()` n'a de sens que si la pile n'est pas vide (précondition déduite de la postcondition).

### Pourquoi décrire le contrat plutôt que les étapes
- Une procédure pas-à-pas se dégrade quand le contexte se remplit (étapes sautées, fusionnées, oubliées).
- Un objectif, lui, peut être **re-vérifié à tout moment** contre l'état actuel : « suis-je fini ? » a une réponse concrète. Même instinct que le TDD.

### Spec-driven development (SDD) : la mise en garde
- Le risque : un « waterfall déguisé » (spec complète → livraison automatique), ce qui n'a jamais marché.
- La différence aujourd'hui est **économique** : une spec régénérable en quelques minutes peut rester **vivante** et évoluer à chaque itération.
- La partie durable d'une spec = ce qui est **vérifiable** (contrats, tests, checks). La prose est jetable.
- La première spec sera fausse par endroits ; c'est normal, l'itération suivante corrige.

### Application à #39
- **Postconditions** : étape « Order Review » obligatoire entre panier et paiement ; une ligne par billet (section, rang, siège, prix unitaire, quantité, total) ; sous-total, frais, total ; signal de changement de prix conservé ; retour au panier sans perte d'état ; passage au paiement.
- **Invariants clés** : le serveur reste l'autorité sur les totaux ; frais de service de 10 % inchangés ; chemin MCP/ACP intact ; format des objets order/cart/payment inchangé.
- Le vrai contrat : **la page de revue ne devient pas une nouvelle source de vérité**.

---

## 4. Planifier, puis implémenter

- Le plan montre si l'agent comprend le code, l'architecture et le **rayon d'impact** (backend, frontend, BDD, MCP, docs, tests, CI, SonarCloud, déploiement — sans supposer que tout est touché).
- Le plan doit aussi parler de **coût de maintenance** : une méthode de service propre + un test rend le futur moins cher ; des conditions éparpillées dans six fichiers sans doc sont une dette.

**Checklist « terminé » côté maintenance :**
- Comportement couvert par des tests au bon niveau ?
- Code plus compréhensible qu'avant ?
- Complexité accidentelle retirée ou ajoutée ?
- Docs, exemples, migrations, notes ops mis à jour ?
- Chemin clair pour rollback, suite ou suppression ?

**Sur #39 :**
- Claude Code a remarqué qu'un composant `OrderReview` existait déjà à côté du paiement : le travail était de **transformer la revue en barrière**, pas d'inventer un composant.
- **Correction humaine** : l'agent proposait un état d'étape dans une seule route (moins cher) ; l'auteur a imposé des **routes distinctes** (`/checkout/review` puis `/checkout`) pour rendre la frontière de confiance plus lisible et préparer l'indicateur de progression.
- Implémentation finale : un module de « review gate » basé sur `sessionStorage`, avec une **empreinte du panier** (ID, sous-total, prix à l'ajout et prix actuel). Panier ou prix modifié → nouvelle revue. C'est explicitement un **garde-fou UX, pas un contrôle de sécurité**.

---

## 5. Vérifier avant de publier

Les tests ne sont qu'une couche parmi d'autres : JUnit, Vitest, typecheck, lint, Playwright, analyse statique, SonarCloud, GitHub Actions, inspection manuelle, résumé des risques.

Si une modification touche le checkout agentique, il faut aussi vérifier la cohérence entre code, surface MCP, protocole ACP, `llms.txt`, transcripts d'exemple et preuves d'achat.

**Preuves pour #39 (volontairement orientées frontend) :** 465 tests frontend OK, lint + TypeScript propres, build de prod OK, tests backend OK (même sans code backend touché, car la feature est juste devant le checkout), Playwright 17 OK / 1 skip existant, `git diff --check` propre.

---

## 6. Relire selon le risque, pas selon la taille

- Avec un agent, la taille du diff est un **mauvais indicateur** : il peut produire un gros changement anodin très vite, ou deux lignes qui contournent une validation.
- La génération de code est devenue bon marché, **pas la compréhension**.
- Question à se poser : *que se passe-t-il si ces lignes sont fausses ?*

**Recette pratique :**
- **Petit changement près de l'argent ou de l'auth** → risque élevé : diff minimal, lecture ligne à ligne, tests qui prouvent la frontière.
- **Gros refactoring CSS ou client API généré** → risque faible : un gros diff est acceptable si le résultat est facile à vérifier et à annuler.
- **Doute** → confiner : feature flag, sandbox ou mode lecture seule.

**Ordre de lecture :** lire **les tests modifiés avant l'implémentation**. Un test supprimé, un seuil de couverture abaissé ou une assertion réécrite pour coller au nouveau comportement, c'est là que se trouve le problème. (Les anciennes générations de modèles avaient tendance à se contenter de 80 % de tests verts ou à réécrire les tests pour les faire passer.)

**Les tests montrent ce qui s'est passé, pas pourquoi** : la spec et le résumé des risques donnent au relecteur un référentiel pour juger les preuves.

**Second modèle relecteur :** l'auteur fait relire chaque changement de Claude Code par Codex (via MCP), et inversement — chaque modèle a ses angles morts. Processus ensuite encapsulé dans un skill. On peut aussi spécialiser les relectures (sécurité, tests, protocole) ; l'humain choisit l'angle que mérite la PR.

---

## 7. La CI comme mémoire versionnée du projet

- Un workflow GitHub Actions est un simple fichier YAML dans le repo. La syntaxe est pénible (filtres d'événements, matrices, permissions, caches, secrets) : c'est exactement le genre de travail à confier à l'agent.
- Bon prompt : partir des **commandes qui passent en local**, déclencher sur PR et push sur `main`, **permissions minimales**, cache seulement s'il y a un lockfile, expliquer chaque job et ce qu'il faut configurer côté GitHub.
- Une fois commité, le workflow devient **mémoire du projet** : les futures sessions y lisent comment le projet se prouve, les relecteurs y comparent les commandes de la PR.
- Leçon : un **runner propre** connaît des choses sur le projet que votre machine ignore (anecdote de l'auteur cassant le build Groovy faute d'avoir lancé les tests d'intégration complets).

---

## 8. Claude Code en mode headless dans le workflow

- Un skill `mockhub-pr-readiness` (`.claude/skills/.../SKILL.md`) formalise la checklist de pré-PR :
  - `disable-model-invocation: true` et **outils limités à la lecture et aux tests** (git status/diff, gradlew test, npm test…) ;
  - vérifie : périmètre clair, frontières de packages, pas d'accès direct repository depuis les controllers, DTO en records, couverture de tests, aucune vraie credential, pas de permissions agent élargies, docs à jour, commandes CI documentées ;
  - produit un rapport : fichiers changés, commandes lancées, résultats des tests, risques, verdict (prêt / presque prêt / pas prêt), décisions humaines restantes ;
  - **interdit** : push, déploiement, modification de secrets, merge.
- Exécution sans humain : `claude -p "$(cat prompt.md)" --output-format stream-json …` → sortie **auditable**.
- La boucle : inspecter la branche → lancer les checks → relecteur indépendant → rapporter les preuves → **s'arrêter avant la décision humaine**.
- Sur #39, le verdict a été **« pas prêt »** (docs manquantes, quelques tests, un sélecteur Playwright fragile) alors que l'implémentation était correcte.
- Leçon durable : dès que Claude Code est appelé depuis des scripts, de la CI ou d'autres agents, **c'est de l'infrastructure** → visibilité des coûts, authentification claire, permissions limitées, formats de sortie, comportement en cas d'échec.

---

## 9. Adopter l'agent en équipe « à la manière open source »

La question de gouvernance (« comment contrôler ce que font les modèles sur les postes des devs ? ») est déjà résolue par l'open source : règles publiques, CI neutre, jugement humain concentré sur la PR.

| Open source | Équivalent agentique |
|---|---|
| `CONTRIBUTING.md` | `CLAUDE.md` — modifié **par PR avec revue**, pas par celui qui s'est énervé en dernier |
| Règles du projet | `.claude/settings.json` = politique partagée (règles deny), versionnée et relue |
| Config perso du contributeur | `settings.local.json` = confort personnel, l'affaire de chacun |
| Revue d'une PR externe | On relit ce que porte la PR (spec, tests, preuves, risques), pas l'outil qui a écrit le code |

Seule norme vraiment nouvelle : la **transparence sur l'usage de l'IA**. À décider et écrire **dans le repo**, pas dans le couloir.

---

## 10. Commit et pull request

- Le commit clôt une étape : `feat(checkout): add order review gate before payment`.
- La PR est le **passage de relais** ; elle doit permettre de remonter de l'issue au contrat et aux preuves sans rejouer la session. Structure utilisée :
  - **What changed** — la route, la revue détaillée, l'empreinte de session ;
  - **Boundary** — garde-fou UX et non sécurité, serveur autoritaire, rien de changé côté DTO / OrderService / MCP / ACP ;
  - **Verification** — chiffres exacts des tests et checks ;
  - **Review focus** — redirection directe vers `/checkout`, conservation de l'état, invalidation sur changement, frais de 10 % inchangés.
- Claude Code peut rédiger la description, mais **chaque affirmation doit être vérifiée** : un nombre de tests périmé rend la PR plus crédible qu'elle ne l'est.
- Les **décisions humaines** (routes distinctes, qualification « UX et non sécurité ») doivent figurer dans la PR : elles montrent où le jugement est intervenu.

---

## À retenir

1. **Une tranche, pas un backlog** : réduire l'issue à la plus petite unité vérifiable.
2. **Spec postconditions d'abord** (DbC) : postconditions → préconditions → invariants → critères négatifs. Spec vivante, pas contrat figé.
3. **Le plan est le moment d'intervenir** : c'est là que l'humain corrige la frontière.
4. **Les preuves avant la publication** : chaque étape automatisée doit produire quelque chose d'inspectable.
5. **Relire selon le risque**, tests modifiés en premier.
6. **La CI et les skills sont de la mémoire de projet** ; Claude Code headless est de l'infrastructure.
7. **Gouvernance d'équipe = modèle open source** : CLAUDE.md et settings partagés versionnés et relus par PR.
8. La confiance se gagne quand l'agent produit des preuves ; elle se perd quand tout le monde accepte trop vite son « c'est fini ».

*Chapitre suivant (10) : combien de revue mérite un changement, que faire quand tests ou agents se contredisent, comment récupérer quand ce que l'agent a construit casse.*
