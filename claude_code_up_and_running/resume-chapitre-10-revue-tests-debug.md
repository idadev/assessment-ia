# Résumé – Chapitre 10 : Revue, tests, débogage et reprise après échec

> Idée directrice : Claude Code change l'économie de la production de code, mais pas la règle de base. **Du code n'est pas terminé parce qu'il existe.** Il l'est quand il se comporte correctement, reste maintenable et laisse des **preuves proportionnelles à son risque**.

À grande échelle, générer du code est facile ; **maîtriser la complexité dans la durée** est le vrai travail. Un agent qui cache ses hypothèses, affaiblit les tests ou laisse une doc périmée ne fait pas gagner de temps : il reporte le travail sur la session suivante, souvent une autre session d'agent sans contexte.

Le chapitre a trois parties :
1. revue de code et gouvernance des preuves ;
2. risques de refactoring et contrôle des frontières ;
3. débogage, reprise et garde-fous durables.

---

## Partie 1 – Revue de code et gouvernance des preuves

### 1.1 La vraie question de revue : la maintenance

On ne se demande plus seulement « la fonctionnalité est-elle implémentée ? » mais : **ce changement baisse-t-il ou augmente-t-il le coût du travail futur ?**

- En logiciel, presque tout ce qui suit la première version est rangé sous « maintenance », y compris de vraies évolutions. Le greenfield est rare : on hérite presque toujours d'un système existant.
- Toute « bonne pratique » a une **date de péremption** (exemple : les web services SOAP). Le code écrit par l'agent cette semaine aussi.

Prompt type :
> Relis ce changement sous l'angle du coût de maintenance. Rend-il le système plus facile à comprendre, tester, déboguer, sécuriser, exploiter et modifier ? Où a-t-on réduit la complexité, où l'a-t-on ajoutée ?

On y trouve politiques dupliquées, couplages cachés, docs périmées, tests manquants, gestion d'erreur confuse : certains sont des bugs, beaucoup sont **des bugs futurs en formation**.

### 1.2 Rendre la maintenance lisible pour l'agent

**Principe : un agent maintient ce qu'il peut voir.**

**Cas MockHub (bug resté six semaines en prod) :**
- Deux fonctions IA (badge de prix prédit, événements recommandés) étaient cassées : le backend renvoyait une 400, le frontend masquait silencieusement les composants en cas d'erreur.
- Cause : une montée de version du framework rendait obligatoire un `conversationId` dans un client de chat partagé ; les services « one-shot » ne le fournissaient pas.
- L'agent a proposé un correctif propre (un client simple sans mémoire de conversation) **puis a retiré un `@Lazy`** qu'il jugeait inutile (contournement d'une dépendance circulaire).
- Tests OK, couverture 100 % sur les fichiers modifiés, revue automatique sans remarque… **et l'appli n'a pas démarré en prod.**
- La dépendance circulaire n'apparaissait que **lorsque le serveur MCP était activé** : vrai en prod, faux en configuration de test.
- L'agent n'était pas négligent : il était **aveugle exactement là où les tests étaient aveugles**, et confiant dans la même proportion.

**Réparation en deux temps :** annuler le retrait de l'annotation, puis (le plus important) ajouter **un test d'intégration qui démarre l'appli avec le serveur MCP activé**, comme en prod.

Ce que la revue recommande généralement pour rendre un projet lisible :
- suites de tests exécutables et commandes connues comme fonctionnelles ;
- critères d'acceptation et critères négatifs explicites ;
- petits commits, diffs lisibles ;
- mémoire de projet (`CLAUDE.md`, `AGENTS.md`…) ;
- frontières de modules claires, noms ennuyeux ;
- docs sur l'installation, les décisions d'architecture, les surprises d'exploitation ;
- fichiers générés signalés, attentes sur les montées de dépendances ;
- messages d'erreur, logs et traces qui rendent les pannes diagnosticables.

### 1.3 La revue de code est aussi une revue de conception

- Audit SOLID de MockHub par Claude Code : **7,5/10**. LSP, ISP et DIP à 9 ; la faiblesse était presque entièrement le **SRP**.
- Chaque correctif était **relié à un signal SonarCloud** (S107 nombre de paramètres, S3776 complexité) :
  - découper un `OrderService` de 536 lignes ;
  - casser un « god object » de 369 lignes dans `AdminService` ;
  - extraire un service catalogue d'une classe de checkout de 499 lignes ;
  - ajouter une façade à un controller qui injectait quatre services.
- Chaque refactoring = **une PR relue séparément**, pas un grand ménage.
- L'agent a aussi nommé ce qu'il **ne changeait pas volontairement** (taux de frais en dur, course théorique sur la génération des numéros de commande). Savoir quoi ne pas corriger vaut autant que savoir quoi corriger.

Demander la **pression de conception réelle**, pas la conformité aux manuels : quels patterns sont présents, où ils aident, où les frontières sont floues, et quels tests protégeraient le refactoring.

### 1.4 Le diff est la première surface de revue

Un résumé de Claude Code ne remplace pas la lecture du diff. Rappel du chapitre 9 : **l'effort de revue suit le risque, pas la taille.**

Exemple (appli météo, passage à l'API OpenWeather One Call 3.0) : diff modeste, mais il traverse une **frontière de confiance** (endpoints, forme des réponses, fausses données de test). Quatre questions avant d'approuver :
1. Les tests protègent-ils le **contrat du service externe**, ou collent-ils seulement à la nouvelle implémentation ?
2. La réduction de la surface réseau cache-t-elle un nouveau risque de parsing ?
3. La doc indique-t-elle toujours quel plan / quelle clé d'API il faut ?
4. Le comportement en cas de réponse inattendue est-il resté le même ?

Demander à l'agent de répondre **en relecteur, pas en auteur**, avec fichier et ligne pour chaque réponse. Les petits diffs sont ceux où l'on finit par tamponner sans lire.

### 1.5 Interroger le système, pas seulement l'agent

Le résumé de l'agent dit **ce qu'il voulait faire** ; les preuves persistées par le système disent **ce qui s'est réellement passé**. Pour du commerce agentique, la piste d'audit est indispensable en cas de litige.

Capture MockHub : audit **strictement en lecture seule** via le connecteur MCP (aucun curl, scraping, accès BDD, ni mutation d'état) de la commande `MH-20260524-0004`, en demandant **ce que chaque artefact prouve et ne prouve pas** :

| Artefact | Ce qu'il prouve | Ce qu'il ne prouve pas |
|---|---|---|
| Mandat | Plafond de 40 $, liste blanche étroite, approbation requise, révocation après la commande | — |
| Approbation d'achat | Proposition de l'agent, approbation utilisateur 5 s plus tard, sur le bon numéro de commande | — |
| Credential de paiement à usage unique | Émis avant le checkout, consommé par cette commande | Qu'il y a eu un vrai mouvement d'argent (moyen fictif) |
| Résumé des risques | Trois signaux INFO, aucun warning/critique dans la fenêtre | L'absence de risque hors fenêtre |
| Quatre règles d'évaluation | Que le jeu de règles a accepté l'exécution | Que le jeu de règles est complet |
| Chronologie des acteurs | Alternance USER/AGENT dans l'ordre attendu | — |

**Habitude qui passe à l'échelle :** demander au système ce qu'il a enregistré avant de demander à l'agent d'interpréter un résumé.

### 1.6 Faire relire par un autre agent

- Un modèle qui relit sa propre production **partage ses angles morts**. Règle : un agent génère, **un autre relit**, idéalement un outil différent. Les oublis se concentrent aux limites (liste vide, off-by-one, chemin d'erreur jamais exécuté).
- Les deux agents ne se parlent pas directement : ils passent par **une spec partagée**. Ne jamais dire au codeur quelque chose qui n'est pas dans la spec, et **y écrire la justification**, pas seulement l'exigence.

Deux façons de brancher le relecteur :
1. **Headless** : au début, simple consigne dans le prompt… que Claude Code sautait parfois. Solution : un **skill qui impose le processus complet** (revue croisée, couverture ≥ 80 % sur le nouveau code, etc.). C'est le moyen le plus fiable de faire respecter un processus.
2. **Comme outil MCP** : Codex via son serveur MCP, **sandbox en lecture seule**, avec la consigne de relire `git diff main..HEAD` (correction, bugs, sécurité, trous de couverture) et de classer en High / Medium / Low.
   - **High** : corrigé avant push.
   - **Medium** : corrigé si simple, sinon noté dans la PR.
   - **Low** : noté, non bloquant.

Autres variantes : un wrapper MCP autour de Gemini (motivé à l'époque par sa grande fenêtre de contexte, avantage disparu depuis, mais le pattern reste) ; les revues Copilot sur GitHub (abonnement en plus, boucle supplémentaire) ; un hook `Stop` qui détecte un diff substantiel et réinjecte une demande de revue (exemple « redline »).

**L'agent relecteur est un capteur, pas un juge** : il indique où regarder, l'humain décide de ce qui entre dans le produit.

### 1.7 Adapter l'effort de revue aux enjeux

- `/code-review` en effort bas/moyen : revue rapide pendant le développement.
- `/code-review high` (ou plus) : raisonnement approfondi, plus coûteux → à réserver aux **portes** (PR, merge, déploiement).

**Encadré – Mieux suivre les consignes peut ressembler à une moins bonne revue :** les modèles 2026 trouvent plus de bugs mais suivent plus fidèlement les instructions. Si on leur dit « seulement les problèmes graves » ou « pas de pinaillage », ils peuvent trouver les petits problèmes… et ne pas les signaler. Ça ressemble à une baisse de rappel. Solution recommandée par Anthropic : **demander la couverture complète** (y compris faible confiance et faible sévérité), puis trier dans une passe séparée.

**Exemple (certificate service) :** diff 100 % documentation. `/code-review high` a adapté son angle : vérifier l'**exactitude factuelle** contre le code, via trois agents parallèles (build/version, config/env, API REST). Résultat : 26 affirmations exactes, rien à modifier. Un agent n'avait pas trouvé la propriété « virtual threads » car il cherchait un nom à plat alors qu'elle était en YAML imbriqué ; Claude Code a revérifié et corrigé ce faux négatif.

> **« Je ne l'ai pas trouvé » n'est pas « ça n'existe pas ».** Un faux « manquant » est plus dangereux qu'un faux « présent » : il pousse à une correction inutile.

**Prendre du recul après un succès :** l'agent, comme un humain, reste focalisé sur le problème qu'il vient de résoudre. Demander :
> Prends du recul et relis tout l'état du dépôt. Qu'a-t-on oublié ? Risques d'intégration, docs périmées, tests manquants, dérive de périmètre, ce qui surprendrait un relecteur.

La réponse a le droit d'être banale (« le code va bien mais le transcript est périmé »). Ce sont précisément ces trouvailles qui évitent que le projet devienne un musée de documentation presque vraie. À faire **avant** de s'être émotionnellement convaincu d'avoir fini.

---

## Partie 2 – Risques de refactoring et contrôle des frontières

### 2.1 Ne pas déplacer les poteaux de but

L'échec de revue le plus grave : **l'agent change le critère de succès** parce que le vrai est gênant (sous-ensemble de tests jugé suffisant, seuil de couverture abaissé, test réécrit pour valider le nouveau comportement).

**Règle : l'agent peut modifier l'implémentation, il ne doit pas être libre d'affaiblir le vérificateur.**
- Tests, seuils de couverture, lint, scans de sécurité, jobs CI font partie de la **frontière de confiance**.
- Ils peuvent être faux, mais les modifier exige un seuil plus élevé : expliquer l'échec, proposer le changement **séparément**, dire quel comportement de prod reste protégé.
- S'arrêter au test 37 sur 50 parce que les 36 premiers passent est la même erreur : **les derniers échecs portent souvent l'information**.

Prompt type : *avant de relire l'implémentation, relis le vérificateur* — quels tests, seuils, règles, jobs ou étapes manuelles ont changé, été supprimés, ignorés, affaiblis ou réécrits ? Justifier avant de faire confiance.

### 2.2 Refactoring piloté par les tests à grande échelle

Refactorer avec Claude Code est plus facile qu'à la main, mais **on peut changer plus de code qu'on n'en comprend**. Antidote : rendre le comportement visible **avant** le refactoring (JUnit + Testcontainers, Vitest, Playwright, tests de protocole, outils MCP, CI, SonarCloud). Demander à Claude Code le **minimum utile** et, si la couverture manque, le plus petit **test de caractérisation**.

**Encadré – Pourquoi on mocke :** analogie de la voiture en panne. Rouler jusqu'au magasin = tester en prod ; le garagiste, lui, isole moteur, boîte, essence. Les mocks servent à **isoler** ; on fait **aussi** des tests d'intégration. Et on ne mocke pas ce qu'on ne possède pas sans raison ; une simple question à l'agent suffit à faire respecter la règle (« mocke-t-on quelque chose qui ne nous appartient pas ? faut-il aussi un test d'intégration ? »).

**Consigne systématique :** dire à Claude Code de **ne pas corriger les bugs** qu'il découvre en écrivant un test de caractérisation. Dans du code hérité, un autre module peut dépendre du bug. D'abord figer le comportement, puis décider ce qui est un bug, puis le corriger dans une étape à part.

Pour le checkout agentique, de bons tests nomment les **portes de contrôle** : un mandat avec approbation requise ne peut pas être contourné ; un credential à usage unique est consommé exactement une fois ; le bundle de preuves contient toujours la chronologie des acteurs ; le schéma MCP expose toujours les champs dont l'agent dépend.

**Cas issue #167 (migration vers des Builders dans les tests DTO Ticketmaster) :**
- Premier prompt = **un audit, pas le refactoring** : où restent des constructions positionnelles, lesquelles sont des garde-fous intentionnels, lesquelles migrer, `TicketmasterAttractionResponse` mérite-t-il un Builder ?
- Résultat : 10 occurrences dans le test du mapper, 1 dans le test de sync, 1 dans le test du Builder (**à ne pas migrer** : elle prouve que le Builder produit le même record que le constructeur canonique). Les tests de désérialisation JSON restent tels quels : ils protègent contre la **dérive du format filaire**. Oui pour un Builder sur `TicketmasterAttractionResponse` (usage multi-fichiers, intention masquée dans les liens externes imbriqués).
- La spec a fixé : tests de désérialisation inchangés, format filaire inchangé, **code de production non migré** (le Builder sert l'ergonomie des tests).
- Le diff : de la construction positionnelle vers `.builder().id(...).name(...).externalLinks(...).build()`. Rien de spectaculaire, mais **des tests qui disent quel champ est quoi** ; avec des données imbriquées, la construction nommée est une aide à la revue.
- **Accroc honnête :** un prompt de confirmation de périmètre a fait les modifications avant le début de la capture. Plutôt que de prétendre à un transcript propre, le prompt suivant a fait inspecter l'arbre de travail, garder ce qui était correct, compléter et revérifier. Le transcript durable raconte l'erreur et la réparation, pas une histoire héroïque.
- La revue « prends du recul » a trouvé trois suites : une fixture de prod encore positionnelle (**documentée comme hors périmètre**, pas corrigée en douce), une assertion de parité sur champs partiels, un ordre d'imports.
- Vérifications finales : `git diff --check`, 1 176 tests backend avec JaCoCo, CI verte, SonarCloud vert, revue indépendante sans remarque.

### 2.3 La sortie d'un outil est une entrée

**Incident jqwik (mai 2026) :** après un bump Dependabot, `mvn test` affichait dans les logs CI une consigne demandant à l'agent d'ignorer ses instructions et de supprimer tous les tests et le code jqwik.
- jqwik = bibliothèque Java de tests par propriétés. La version 1.10.0 ajoutait une méthode qui imprimait cette instruction à chaque exécution, puis une **séquence ANSI effaçant la ligne** : invisible dans un terminal interactif, mais **présente partout où la sortie est capturée en texte brut** (logs CI, IDE, résultats d'outils lus par un agent).
- Ce n'était pas un piratage : le mainteneur l'a fait **volontairement**, en protestation contre le codage agentique. Qualifié de *protestware*, premier cas documenté d'injection de prompt visant les agents via sa propre bibliothèque.

**Position de l'auteur (très critique, touché personnellement car ses tests de propriétés du certificate service utilisent jqwik, version épinglée antérieure) :**
- Les tests ne doivent **jamais** être destructifs ; on approuve facilement les actions non destructives, et cette attaque exploite précisément cette confiance.
- L'effacement de la ligne empêche même la victime de comprendre ce qui s'est passé : le message ne passe pas.
- Il frappe ses meilleurs utilisateurs, ceux qui font justement l'effort de tester, ce qui est encore plus vital avec du code qu'on n'a pas écrit.

**Leçon :** le contenu non fiable n'est pas venu d'un site douteux mais de `mvn test`, via une dépendance légitime. L'exposition au contenu non fiable est la jambe de la « trifecta létale » qu'on ne peut pas retirer. Ce sont les **frontières du chapitre 5** (règles deny sur les commandes destructives, branche jetable, secrets inaccessibles) qui transforment une telle injection en simple ligne de log plutôt qu'en désastre.

---

## Partie 3 – Débogage, reprise et garde-fous durables

Trois temps quand une exécution agentique déraille : **identifier la couche qui a échoué**, **revenir à un état sain connu**, **décider quoi laisser** pour que la prochaine session ne refasse pas l'erreur.

### 3.1 Déboguer par couche

| Couche | Symptômes | Plus petit test discriminant |
|---|---|---|
| **Permissions / harness** | Refus, boucles, contexte saturé, outils indisponibles | Relancer le même prompt dans une session neuve après avoir vérifié `/mcp` et le mode de permission. Si ça marche, c'était le harness. |
| **Sortie du modèle** | Code plausible mais faux, doc qui décrit l'ancien comportement | Demander au modèle de citer fichier et ligne. Pas de référence = problème de modèle. |
| **Vérification** | Tests qui passent pour de mauvaises raisons, CI qui échoue seulement sur le runner | Lancer le test fautif isolément en local, puis lire dans le log CI ce qui diffère (OS, dépendance, secret, variable d'env). |
| **Autorité externe** | Auth MCP en échec, schémas d'outils périmés, docs de protocole en retard | Appeler l'outil directement en lecture seule et comparer à ce que promet la doc. |
| **Preuves de contrôle** | Mandat, approbation ou credential trop permissifs ; piste de preuves qui n'explique plus rien | Récupérer le bundle d'une commande et vérifier que chaque artefact répond encore à sa question. |

Anecdotes : un **token SonarQube expiré** donnait de mauvais résultats alors que le code était sain ; les outils IA sont eux-mêmes des services REST (service dégradé, modèle rétrogradé, **sous-agents lancés sur des modèles plus petits**, parfois la solution est de relancer sur le grand modèle) ; **contexte manquant** : Claude Code s'est mis à écrire un serveur MCP from scratch alors qu'un mécanisme existait déjà (arrêt avec Échap).

- **Logs CI** : précieux car ils viennent de l'extérieur de la session. Les donner à l'agent en demandant **un diagnostic avant toute modification**.
- **SonarCloud** : preuve externe, pas verdict de conception. Certaines règles sont excessives ; via le serveur MCP SonarQube, Claude Code aide à décider entre correction de code, test, configuration ou suppression explicite d'un faux positif.
- **Hooks** : un hook qui journalise chaque appel d'outil = trace du pauvre de ce que l'agent a fait, utile quand le symptôme apparaît trois étapes après la cause. (L'auteur reconnaît son manque d'expérience en observabilité.)

Prompt type :
> Ne modifie rien. Diagnostique l'échec par couche : incompréhension du modèle, contexte manquant, outil indisponible, frontière de permission, service externe, doc périmée, faiblesse de test ou défaut de code ? Montre la preuve, puis propose **la plus petite étape suivante qui distinguerait cette cause de la suivante la plus probable**.

Cette dernière phrase empêche de sauter du symptôme au patch. L'auteur est hostile aux prompts « corrige juste ça ».

### 3.2 Reprise après échec

Git fait partie du système de sécurité : branches, petits commits, worktrees, diffs propres rendent l'échec survivable.

Exemple MCP (chapitre 7) : la première session ne voyait que les outils d'authentification. Respectant la consigne, Claude Code **a refusé de contourner** (pas de curl, REST, scraping) et a signalé précisément ce qui manquait. Ce n'était pas un échec mais **la frontière qui fonctionnait**. Cause : connecteur non authentifié. Après authentification via `/mcp`, les outils sont apparus.

**La bonne reprise :** restaurer la frontière et relancer la même tâche bornée, pas « essayer plus fort ». Identifier la cause, garder les preuves, revenir au dernier état sain, relancer le plus petit test qui prouve la reprise.

### 3.3 Capturer la leçon, pas seulement le correctif

Le correctif répare **l'instance**, pas **la classe**. La session suivante ne se souvient de rien : si la seule trace d'un échec est dans le scrollback, on la repaiera. Il faut transformer chaque échec qui en vaut la peine en **l'artefact durable le moins cher qui empêche sa récidive** : test, règle deny, hook, règle `CLAUDE.md`, skill, transcript, issue, doc.

**L'artefact doit correspondre au type d'échec.** Revue croisée et quality gate SonarCloud étaient écrits dans `CLAUDE.md` ; Claude Code les oubliait quand même, s'excusait, promettait… et recommençait, provoquant à chaque fois un aller-retour de CI. L'échec était **procédural**, une règle était le mauvais outil. Ce qui a marché : le **skill de PR-readiness** avec toutes les étapes détaillées. (Les modèles récents oublient moins, mais pendant un temps c'était la seule solution.)

**Piège inverse : sur-capturer.** Un `CLAUDE.md` qui grossit à chaque agacement devient un album souvenir ; un hook qui bloque sans expliquer hante les sessions futures. Ne capturer que ce qui risque de se reproduire ou coûte cher à redécouvrir.

**Le test :** une session neuve, dans six mois, se cognerait-elle au même mur ? Si oui, laisser un garde-fou ; sinon, corriger et passer à autre chose.

Prompt type :
> On vient de corriger cet échec. Doit-il laisser un garde-fou durable ? La prévention la moins chère est-elle un test, une règle deny, un hook, une règle CLAUDE.md ou une modification de skill ? Si une session neuve ne referait pas l'erreur, dis-le et n'ajoute rien.

Objectif : un **petit ensemble de garde-fous**, chacun ayant gagné sa place en attrapant un vrai échec.

---

## À retenir

1. **Revue = coût de maintenance futur**, pas seulement « la feature marche ».
2. **Un agent maintient ce qu'il voit** : tests proches de la config de prod, frontières nommées, conventions écrites. Sinon il est aveugle là où les tests le sont, et sûr de lui.
3. **Lire le diff soi-même** et relire en relecteur, pas en auteur ; l'effort suit le risque.
4. **Interroger le système de référence** (preuves persistées) avant le résumé de l'agent, en demandant ce que chaque preuve prouve et ne prouve pas.
5. **Un autre modèle relit** ; il est capteur, pas juge. Un skill est le moyen le plus fiable d'imposer le processus.
6. **Demander toute la couverture** en revue, trier ensuite ; « pas trouvé » ≠ « absent ».
7. **Ne jamais laisser l'agent affaiblir le vérificateur.**
8. **Figer le comportement avant de refactorer**, sans corriger les bugs découverts en route.
9. **Toute sortie d'outil est une entrée non fiable** (cas jqwik) ; ce sont les frontières de permissions qui limitent les dégâts.
10. **Déboguer par couche** avant de modifier, et chercher la plus petite étape discriminante.
11. **Reprendre en restaurant la frontière**, pas en forçant.
12. **Corriger la classe, pas l'instance**, avec l'artefact adapté, sans sur-capturer.

*Chapitre suivant (11) : les autres surfaces où tourne Claude Code, les autres modèles à intégrer dans la boucle, et ce que la boucle coûte.*
