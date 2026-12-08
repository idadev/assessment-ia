# Résumé – Chapitre 1 : L'essor du développement agentique

> *« Vous n'êtes pas développeur Java, JavaScript ou Python. Vous êtes développeur. »* — Venkat Subramaniam

Les outils de code agentiques **brouillent des frontières qui semblaient solides** : langage, framework, domaine, dépôt, et même rôle. Quand un agent capable peut travailler dans votre projet, le goulot n'est plus de taper chaque ligne. Le problème difficile devient **diriger le travail** : nommer le résultat, fixer les conditions de succès, vérifier, et décider quand la première réponse ne suffit pas.

Ce changement demande une pratique délibérée, le **développement agentique** : **l'agent pilote l'implémentation ; vous pilotez la direction, la vérification et le jugement.** L'apport du livre : une progression à l'échelle du projet (**niche à chien → cabane → gratte-ciel**) qui montre comment la pratique évolue quand les enjeux augmentent.

En pratique, Claude Code a l'air ordinaire : on ouvre un terminal dans un projet, on tape une demande, on le regarde inspecter les fichiers et proposer des actions, on approuve ou refuse ce qui demande permission, puis on teste.

---

## 1. Les vieux problèmes restent

Les exigences dérivent toujours, les tests pourrissent, le contexte disparaît, la CI échoue au pire moment, **la maintenance coûte plus que le développement initial**. Claude Code ne fait pas disparaître ces problèmes : il change **qui implémente, quelles preuves sont disponibles et où les erreurs peuvent se cacher**. Parfois ça rend le vieux travail plus facile ; parfois ça rend **les vieilles erreurs plus rapides**.

**Le piège principal : viser plus de code, plus vite.**
- La maintenance domine l'économie du logiciel depuis longtemps : un guide du NIST l'estimait à **60–70 % du coût total**, Robert Glass a popularisé la fourchette **40–80 %**. Chiffres anciens, mais la tendance tient.
- **Le but n'est pas plus de code, c'est de baisser le coût de modification du code qu'on garde.**
- L'IA aiguise le problème : **deux fois plus de code généré = deux fois plus de code à maintenir.** Chaque ligne gardée doit être comprise, testée, déboguée, sécurisée et modifiée. Si l'agent double la production **et** le coût de maintenance, le gain à court terme devient une facture à long terme.
- **Le développement agentique ne paie que si l'agent baisse le coût du changement utile, pas seulement le coût de la frappe.**

Trois objectifs du chapitre : montrer comment un petit projet passe du prototype à quelque chose dont on dépend ; présenter les trois échelles ; expliquer pourquoi Claude Code est plus qu'une fenêtre de chat. (Claude Code n'est pas le seul outil ; il est choisi parce que **sa boucle centrée sur le terminal rend la discipline visible et enseignable**.)

---

## 2. Quand un projet blague devient sérieux : certificate-service

**La blague :** quelqu'un tend à l'auteur une Kindle et un feutre pour dédicacer un de ses livres. Idée : signer un ebook… **numériquement**. Générer un **certificat de propriété** avec sa signature scannée, le signer numériquement, et ajouter un **QR code** vers un endpoint de vérification. Soit un certificat (PDF) **auto-signé, signé avec son propre certificat auto-signé**.

**Pourquoi ça dormait dans le backlog :** bibliothèques bas niveau, compliquées et fastidieuses (**BouncyCastle** pour la crypto, **PDFBox** pour le document, certificats **X.509** à configurer soi-même). Trop pour un projet de week-end.

**Avec Claude Code :** description du besoin, discussion des pièces, et **en quelques heures** un service **Spring Boot** fonctionnel : signature scannée intégrée, QR code vers l'endpoint de vérification, signature numérique X.509 du PDF, **et aide au déploiement** (en ligne sur certificate-service.kousenit.com).

**Première version = du « vibe coding »**, et l'étiquette était **entièrement appropriée** : ça marchait, ça rendait la blague réelle, pas besoin de revue d'architecture.

**Mais impossible d'en rester là :** le projet touchait PDF, certificats, signatures, endpoints de vérification et déploiement en production. **Trop de surface réelle** pour rester une astuce d'après-midi.

**Aujourd'hui** (dépôt `kousen/certificate-service`) :
- le `main` de l'après-midi a disparu ;
- couches **controller / service / model** ;
- **Java 25 avec virtual threads** ;
- **tests property-based jqwik** sur les parties critiques pour la sécurité ;
- analytics dans un sous-package, avec ses propres tests d'intégration.

> L'idée avait **franchi une ligne** : toujours modeste, mais **quelqu'un pouvait en dépendre. Ça change la méthodologie.**

---

## 3. Trois échelles de complexité

| Échelle | Caractéristiques |
|---|---|
| **Niche à chien** (*doghouse*) | Petit, informel, livré en un week-end, personne ne l'inspecte. **Le terrain idéal du vibe coding.** |
| **Cabane** (*cabin*) | Modeste mais fiable : **contrats de confiance explicites, frontières, cœur testable**. Si quelqu'un en dépend, la discipline s'applique **quelle que soit la taille**. |
| **Gratte-ciel** (*skyscraper*) | Architecture d'entreprise complète : coordination, discipline CI/CD vérifiable, workflows réutilisables, revue de sécurité, et les « -ilités » opérationnelles (observabilité, maintenabilité, scalabilité). |

- Première version de certificate-service = **niche à chien** ; version actuelle = **cabane**. Les deux modes sont légitimes ; l'auteur est **passé délibérément de l'un à l'autre** avec le même outil.

**Trois bâtiments suffisent-ils ?** Le service est public, avec de vrais utilisateurs, de la vraie crypto et une CI : ça ressemble à plus qu'une cabane, et l'auteur a envisagé un « immeuble de bureaux » intermédiaire. Il y a renoncé car **la ligne entre cabane et gratte-ciel n'est pas la taille, c'est la coordination**.
- Dès que **d'autres personnes doivent travailler dans le projet** (portes de revue formelles, pipeline partagé, documentation dont d'autres dépendent) → **gratte-ciel**.
- Un immeuble de bureaux n'est qu'un gratte-ciel plus petit, avec les mêmes processus et problèmes. **Un petit gratte-ciel reste un gratte-ciel.**
- Tant qu'on n'a pas franchi la ligne de coordination, **on aménage une cabane, aussi belle que soit la plomberie**. certificate-service = **une cabane entièrement aménagée** : une personne et un agent qui mènent un petit système jusqu'en production sans cérémonie d'entreprise (revu au chapitre 8).

**Le danger : mélanger les modes.**
- Construire **une niche comme un gratte-ciel** (comités d'architecture, contrôle des changements, six semaines de conception avant le premier clou) → on ne la construit jamais.
- Construire **un gratte-ciel comme une niche** (vibe-codé, sans tests, en prod vendredi) → échecs coûteux en tout genre.

Les projets **changent de catégorie** ; quand les enjeux changent, la méthode doit suivre. Claude Code aide **à chaque étape et dans les transitions**.

---

## 4. Un agent dans le terminal

**Claude Code** = un **agent de code** : un client local associé à un modèle Anthropic, qui lit le code, exécute des commandes et itère sur des tâches multi-étapes **sous votre supervision**. Autrement dit, **un harnais agentique autour du modèle**.
- Le **modèle** (Fable, Opus, Sonnet…) est le moteur de raisonnement (lit, planifie, décide), qui tourne **sur les serveurs d'Anthropic**.
- **Claude Code est tout le reste**, qui tourne **localement** :
  - la **boucle agentique** qui transforme une demande en travail multi-étapes ;
  - l'**interface terminal** ;
  - le **contexte de projet** (fichiers, historique de session, `CLAUDE.md`) ;
  - les **appels d'outils** (lecture/écriture de fichiers, commandes shell, recherches web) ;
  - les **portes de permission** avant les actions risquées ;
  - les **connexions MCP** vers des services externes ;
  - les **hooks** sur les événements du cycle de vie ;
  - les **skills** qui étendent ses capacités ;
  - la **conscience de l'espace de travail** qui le garde orienté dans le bon arbre.

> La plupart des patterns du livre sont **des patterns de harnais. Le modèle est un bouton de réglage.**

### 4.1 Vocabulaire

| Terme | Sens |
|---|---|
| **Modèle (LLM)** | Le moteur de raisonnement (Opus, Sonnet, Haiku, Fable…). Quand on dit « Claude », on parle en général du modèle |
| **Harnais** | L'environnement autour du modèle : outils, contexte de projet, permissions, mémoire, boucle de requête. **Claude Code est un harnais** |
| **Agent de code** | Ce que devient le harnais en action. Le geste qui le définit est **l'usage d'outils** : au lieu de seulement répondre, le modèle appelle des outils pour lire, exécuter, éditer et enchaîner les étapes. **C'est ce qui en fait un agent et non un chatbot.** « Agent de code » décrit ce qu'il fait ; « harnais » décrit comment il est construit |
| **Surface** | Le moyen d'accéder au harnais : terminal, onglet Code de l'appli desktop, sandbox web, IDE, GitHub, mobile. **L'interface, pas le produit entier** |

« Claude » et « Claude Code » ne sont pas des produits rivaux : **le même modèle dans deux harnais différents**, l'un pour la conversation, l'autre pour le code agentique.

### 4.2 Pas de l'autocomplétion

**GitHub Copilot** (au départ) ou **JetBrains AI Assistant** complètent le code qu'on tape, parfois avec un contexte impressionnant, mais **ligne par ligne ou bloc par bloc**. Les outils agentiques **planifient un travail multi-étapes** : décider s'il faut écrire un test avant le code, comprendre que la tâche exige de toucher trois fichiers dans un ordre précis.

Posture de Claude Code : **agentique dès le départ**. On décrit un résultat ; il planifie, agit, revient vers vous quand les permissions comptent, et rend compte. **La conversation est un effet secondaire du travail, pas sa substance.**

### 4.3 Où tourne Claude Code

Né dans le terminal (sa maison canonique), aujourd'hui **multi-surface** : CLI terminal, onglet Code de l'appli desktop, **Claude Code for the Web** (sandbox), intégration aux IDE (VS Code, JetBrains), GitHub (agent à qui assigner des tâches ou demander des revues), mobile (développer sur tablette ou téléphone), et intégration dans d'autres produits (Slack, Notion) via l'API.

> **Ne pas mémoriser cette liste, elle changera.** Ce qui compte est dessous : contexte de projet, outils, permissions, boucle de requête. Une session peut parfois passer d'une surface à l'autre (ex. `/desktop`, alias `/app`, envoie une session terminal vers l'onglet Code de l'appli desktop).

Le livre utilise **le terminal** ; les techniques se transposent aux autres surfaces (les raccourcis clavier diffèrent parfois).

### 4.4 La boucle de requête

Après une demande, Claude Code :
1. **lit ce qui est pertinent** (charge le contexte) ;
2. **planifie** les étapes ;
3. **utilise des outils** (lire d'autres fichiers, exécuter des commandes, chercher sur le web, appeler des services MCP) ;
4. **revient vers vous** quand une action exige une permission non accordée ;
5. **produit un résultat** et attend votre réaction.

Vous réagissez, évaluez, recommencez : **un processus itératif**. Modèle mental suffisant pour l'instant : **décrire des résultats, inspecter les actions, réagir délibérément**.

> La boucle est la fondation mécanique. **Le développement agentique est la discipline autour de la boucle** : quoi demander, quoi approuver, quoi tester, quoi rejeter, et **quand le travail a dépassé le mode dans lequel on l'a commencé**.

---

## 5. Les thèmes du développement agentique

Trois groupes qui reviennent dans tout le livre : **l'outil, le travail, votre rôle**. Opérationnels, pas aspirationnels : chacun est une discipline avec **son propre mode d'échec**.

### 5.1 La mécanique : l'outil

Claude Code est un harnais d'agent dans le terminal autour d'un modèle. Connaître la mécanique (outils appelables, boucle de requête, portes de permission, rôle de `CLAUDE.md`) est fondamental : **on ne peut pas diriger ce qu'on ne comprend pas**. Elle compte surtout **reliée au workflow**, pas mémorisée comme un inventaire.

### 5.2 Le travail lui-même change

Le rôle évolue avec la maturité du code :
- **Niche à chien** : vibe coding. On décrit, Claude Code produit, on vérifie que ça marche, on livre ou on utilise.
- **Cabane** : conversations de conception avant l'implémentation, **tests qui structurent**, mémoire de projet durable, revues délibérées, **frontières de confiance explicites**.
- **Gratte-ciel** : tout ça plus skills réutilisables, hooks, orchestration de sous-agents, équipes d'agents, intégrations MCP, discipline CI/CD, revue de sécurité, documentation.

> **La discipline est déterminée par les enjeux** (finalité, exposition, longévité, responsabilité), **pas par le nombre de lignes**.

**L'économie du refactoring change.** L'agent écrivant une grande partie du code, on est **beaucoup moins réticent à le modifier**. L'argument émotionnel (« j'y ai passé trois semaines, je ne peux pas jeter ça ») ne tient plus quand les trois semaines n'ont duré que trois minutes. On extrait une classe, renomme une variable dans toute la base, restructure un module qui a dépassé son nom, voire **supprime et réécrit un module entier**.

**On est aussi plus enclin à recommencer.** Après un changement substantiel, **demander à Claude Code de revoir tout le système** : la première passe résout le problème nommé ; **la seconde attrape les problèmes créés ou révélés** en le résolvant. Habitude récurrente dans le livre, l'une des plus simples pour rendre le travail agentique plus sûr.

### 5.3 Votre rôle de développeur se déplace

**Claude Code comme tuteur intégré.** Quand quelque chose n'est pas clair, le demander : pourquoi cet import ? que fait cette annotation ? pourquoi ce pattern, et quelles alternatives ? C'est de l'apprentissage **« pull »**, dans le contexte, au moment où on a besoin du savoir, qui bat les tutoriels **« push »** qui enseignent avant qu'on ait où ranger les concepts.
- **La fluidité polyglotte en est le résultat**, pas une compétence séparée : à force de lire du code dans beaucoup de langages avec le tuteur actif, on ne remarque plus si l'extension est `.py`, `.ts` ou `.kt`. Les encadrés « Ask Claude Code » du livre rendent cette habitude explicite.

**Les principes de conception comptent plus que jamais.** L'IA gère l'implémentation ; il reste **la direction** : nommer ce qu'est « bien », décider quand un pattern s'applique, signaler les modes d'échec, **distinguer complexité réelle et complexité accidentelle**.
- Les compétences de **senior**, qui demandent des années, sont **exactement celles qui comptent** quand on gère une équipe d'agents, donc quand on passe à **un rôle de tech lead ou d'architecte** plutôt que de nager dans des blocs de code.
- Position du livre : **l'essor du développement agentique augmente la valeur du jugement de conception** au lieu de la réduire.
- **Un junior sans intuition de conception** qui s'en remet à Claude Code pour la direction et l'implémentation produira **un travail plausible qui échoue de façon subtile, sans savoir pourquoi**.
- > **Le mode direction sans jugement est pire que le mode implémentation avec jugement.**
- Bonne nouvelle : Claude Code aide à **construire ce jugement** en faisant ressortir les principes sur du vrai code. En cas de doute sur la propreté ou la maintenabilité d'un code, **demander à l'outil** : il le dira, et dira probablement comment corriger.

---

## 6. Diriger des agents sur du vrai code : aperçu des équipes d'agents

Claude Code ne reste pas forcément **un assistant unique qui prend une instruction à la fois**. Pour un travail à pièces indépendantes, il peut **coordonner une petite équipe**. Ce n'est pas le workflow par défaut, mais **l'extrémité d'une progression** : meilleures demandes → mémoire de projet → permissions → assistants spécialisés.

**Instruction donnée sur certificate-service (équipes d'agents activées) :**
- créer une équipe d'agents pour ce projet Spring Boot ;
- trois coéquipiers : **trous de couverture des tests**, **problèmes de sécurité**, **mise à jour de la doc** (exactitude, notes d'installation manquantes) ;
- en parallèle si possible, puis **synthèse** ;
- rapporter ce qui a changé, ce que chacun a trouvé, et **les suites qui doivent rester une décision humaine**.

**Résultat :**
- Claude Code a **pris lui-même la décision de coordination** : deux tâches en lecture seule (tests, sécurité), une qui édite (doc), donc il a **limité l'agent doc à `README.md` et `CLAUDE.md`** pour éviter toute collision.
- Trois agents en parallèle (~1,5 à 2,75 min chacun, 18 à 28 appels d'outils).
- **Synthèse :**
  - tests : **un test d'intégration sautait silencieusement**, donc une préoccupation de base de données n'était jamais réellement exercée ;
  - sécurité : problèmes d'**authentification** et de **chemins de fichiers** à corriger avant qu'ils comptent ;
  - doc : numéros de version périmés corrigés, endpoints et variables d'environnement manquants documentés.

⚠️ **Fonctionnalité expérimentale**, à activer avec `CLAUDE_CODE_EXPERIMENTAL_AGENT_TEAMS=1`, mise en place correctement au **chapitre 8** : ici, **un aperçu, pas une étape suivante**. Le nom de la variable peut changer ou disparaître à la sortie de preview. **Les coéquipiers consomment leurs propres tokens** : trois en parallèle ≈ **trois fois le rythme** d'un agent seul.

**Ce qui frappe n'est pas** que Claude Code sache relire des tests, inspecter du code ou éditer une doc (une seule session le fait). **C'est de ne pas avoir décomposé le travail soi-même** : l'auteur a nommé **le résultat, les trois perspectives et le besoin de synthèse** ; Claude Code a créé l'équipe, réparti le travail et rapporté les résultats.

> C'est **le mode direction à plus grande échelle** : on ne demande pas seulement un résultat, **on conçoit le système de travail** (qui regarde le problème, quelles perspectives comptent, ce qu'est un résultat utile, quand la réponse doit revenir au jugement humain).

Limites : expérimental, désactivé par défaut, **pas gratuit** (plus de contexte, de tokens, d'attention de coordination), **pas adapté au travail séquentiel** ni aux changements où plusieurs agents se disputeraient les mêmes fichiers. On y revient après le workflow mono-agent, la mémoire de projet, la pression des tests, les permissions et les frontières de confiance.

**Message du chapitre : l'unité de travail change.** D'abord, Claude Code semble être un moyen plus rapide de produire du code. Puis il devient un moyen **d'inspecter, de remodeler, de coordonner**, et de vous apprendre **quelle doit être la prochaine frontière**.

---

## À retenir

1. **Développement agentique : l'agent pilote l'implémentation, vous pilotez la direction, la vérification et le jugement.**
2. **Les vieux problèmes restent** (exigences, tests, contexte, CI, maintenance) ; Claude Code change qui implémente et où se cachent les erreurs, et peut **accélérer les vieilles erreurs**.
3. **Le but n'est pas plus de code mais un coût de changement plus bas** ; la maintenance représente historiquement 40 à 80 % du coût. Plus de code = plus de maintenance.
4. **certificate-service** : une blague vibe-codée en quelques heures, devenue une cabane (couches, Java 25, virtual threads, tests property-based) dès que quelqu'un a pu en dépendre.
5. **Trois échelles** : niche à chien (vibe coding), cabane (frontières, cœur testable, contrats de confiance), gratte-ciel (coordination, CI/CD, sécurité, -ilités).
6. **La ligne cabane / gratte-ciel, c'est la coordination, pas la taille.**
7. **Ne pas mélanger les modes** ; changer de méthode quand les enjeux changent.
8. **Modèle = moteur ; Claude Code = harnais** (boucle, contexte, outils, permissions, MCP, hooks, skills). **Le modèle est un bouton.**
9. **Agent, pas autocomplétion** : il planifie du travail multi-étapes ; la conversation est un effet secondaire.
10. **Les surfaces changent, le fond reste** : contexte, outils, permissions, boucle.
11. **Boucle : décrire des résultats, inspecter les actions, réagir délibérément.**
12. **La discipline dépend des enjeux** (finalité, exposition, longévité, responsabilité), pas des lignes de code.
13. **Refactorer devient bon marché** ; **toujours une seconde passe de revue globale**.
14. **Claude Code comme tuteur « pull »** ; la fluidité polyglotte en découle.
15. **Le jugement de conception vaut plus que jamais** : on passe à un rôle de tech lead / architecte. **Direction sans jugement < implémentation avec jugement.**
16. **Équipes d'agents** (aperçu) : on conçoit le système de travail ; expérimental, coûteux, pour du travail parallèle indépendant.

*Chapitre suivant (2) : installer Claude Code, s'authentifier, lancer une première vraie session… et construire une niche à chien.*
