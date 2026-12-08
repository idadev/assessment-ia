# Résumé – Chapitre 3 : Parler à Claude Code

> Le chapitre 2 a fait démarrer Claude Code ; celui-ci porte sur **comment en tirer un meilleur travail**. Claude Code n'est pas une boîte de recherche qui renvoie une réponse : il se comporte **comme un coéquipier installé dans votre projet**, capable de lire les fichiers, exécuter des commandes et modifier le code.

Au programme : utiliser les prompts pour diriger le travail, poser des questions de conception quand on cherche encore, formuler de bons prompts pour implémenter, préserver le contexte entre sessions, et **empêcher Claude Code de deviner quand il faut du jugement**.

---

## 1. Le prompt comme demande de travail

Les prompts courts et conversationnels ont leur place (« que fait ce projet ? », « où est le point d'entrée ? », « quelle stack ? »), surtout pour explorer, sans avoir à copier des fichiers dans une autre fenêtre.

Mais **interroger un système** n'est pas **confier une tâche**. Une demande vague (le fameux « corrige le bug ») laisse trop de place à l'imagination de l'agent. La réponse n'est pas d'arrêter de parler naturellement, mais **de devenir délibéré dès qu'on demande de changer quelque chose**. Rien que reformuler en « quelles options proposes-tu pour corriger ce bug ? » change beaucoup la qualité de la réponse.

**Traiter le prompt comme un message à un collègue qui va faire le travail :** assez de contexte pour bien décider, à quoi ressemble le succès, les contraintes, ce qu'on ignore, et une demande d'avis.

**Comparaison :**
- « fix the bug »
- vs : le formulaire `/signup` accepte un email vide et renvoie 200 au lieu de 400 ; les emails vides doivent être rejetés avec un message clair ; le handler est dans `@src/routes/auth.js`, le pattern de validation dans `@src/lib/validators.js` ; respecter le style existant ; ne pas toucher aux autres routes.

Le second marche mieux non parce qu'il est plus long mais parce qu'il nomme **le symptôme, le comportement voulu, l'emplacement probable, les conventions locales et les limites**. Et paradoxalement, **il coûte moins cher** : une demande vague envoie l'agent dans des tours de découverte supplémentaires, là où partent les tokens (chapitre 11). Les références `@` évitent de payer la recherche des fichiers.

### 1.1 La condition de succès

Claude Code doit savoir **ce que « terminé » veut dire** : une route renvoie 400, une page s'affiche sans texte qui se chevauche, une commande de test passe, un fichier reste intact, une migration a un chemin de retour arrière… Ces conditions **ne disent pas comment implémenter**, seulement à quoi doit ressembler le résultat.

### 1.2 Quand la demande est sous-spécifiée

Deux lignes très efficaces :
> S'il y a plusieurs approches raisonnables, arrête-toi et demande-moi de choisir.
> Si quelque chose dans le comportement actuel est ambigu, demande avant d'éditer.

On n'espère plus que l'agent devine juste : on lui donne **la permission de signaler l'ambiguïté** avant de vous engager sur une voie non voulue.

**Règle pratique :** un bon prompt est un prompt sur lequel un collègue attentif pourrait agir, ou auquel il répondrait par des questions de clarification. S'il poserait beaucoup de questions, ajouter du contexte. S'il n'aurait **aucun jugement à exercer**, vérifier qu'on ne sur-spécifie pas l'implémentation.

### 1.3 Éviter la sur-spécification

Imposer noms de variables, flux de contrôle et helper exacts peut produire du code **qui obéit au prompt tout en ratant l'objectif**. Être précis sur **les résultats et les contraintes**, pas sur la façon de faire.

> **Dites à Claude Code quels résultats vous voulez, pas comment les implémenter.**

Deux habitudes pour que les contraintes tiennent :
1. **Dire ce qu'on veut, pas ce qu'on interdit.** « Pas de logique métier dans le handler » dit où ne pas écrire, pas où écrire. « Garde le handler léger et mets la logique dans une fonction de service » **désigne la cible**. Une interdiction peut être respectée tout en ratant le but ; une instruction positive est plus difficile à satisfaire inutilement.
2. **Donner la raison.** « Garde le handler léger **pour que la logique soit testable sans démarrer la couche web** » est plus fort, car l'agent **généralise à partir de la raison** et fait des choix cohérents là où le prompt ne dit rien.

**Mise en garde sur les modèles récents :** ils prennent les instructions **au pied de la lettre** et ne transposent pas d'eux-mêmes un cas aux autres. Laisser de la latitude sur le *comment*, oui ; **laisser le périmètre implicite, non**. Pour appliquer un correctif partout : « **tous les handlers, pas seulement celui-ci** ». Le littéralisme réduit les surprises, à condition d'**énoncer le périmètre** plutôt que d'espérer qu'il soit déduit.

---

## 2. La passe de clarification

Deux verbes à distinguer :
- **Demander (ask)** quand le but est de **comprendre** : « Comment l'appli persiste-t-elle la ligne courante ? »
- **Requérir (request)** quand le but est d'**agir** : « Ajoute la validation à la route signup. »

Les débutants **requièrent trop tôt**. « Ajoute des contrôles admin à ces routes » est peut-être la bonne tâche, mais « où vit l'état d'authentification dans cette appli ? » est souvent le meilleur premier pas.

**Les garder dans des prompts séparés** : demander d'expliquer et de modifier d'un coup produit une modification sûre d'elle, **bâtie sur une explication qu'on n'a pas pu vérifier**. Si l'explication est fausse, la modification aussi.

**Avant toute modification non triviale**, laisser l'agent poser ses questions :
- « As-tu des questions pour moi ? » → lever ses incertitudes ;
- « Est-ce que j'oublie quelque chose ? » → récupérer le contexte oublié ;
- « Y a-t-il des options que j'ai négligées ? » → découvrir d'autres pistes.

S'il n'a pas de question et trouve le plan raisonnable, tant mieux, on avance. Le but n'est pas de vous inquiéter mais de **ne rien rater**. À doser : « formate ce fichier » n'en a pas besoin ; « migre de SQLite vers PostgreSQL », oui.

---

## 3. « Explique-moi comme si j'étais sceptique »

« Explain like I'm five » simplifie, utile pour apprendre un domaine. Mais en codage agentique, il faut souvent l'inverse : les outils IA sont **comme des tout-petits qui veulent que vous continuiez à leur parler et que vous soyez content**. S'il approuve trop facilement, il vous faut une explication **plus responsable**, pas plus douce.

Formulations :
- « Explique-moi ça comme si j'étais sceptique. »
- « … comme si je devais le justifier auprès d'un manager sceptique. »
- « Explique les compromis comme à un tech lead sceptique. »

À utiliser pour comprendre le raisonnement derrière un changement, évaluer un plan, décider de faire confiance ou non. Ça combat la tendance à paraître **trop sûr et trop conciliant**. S'il est trop souvent d'accord : **lui demander d'argumenter exactement l'inverse**. Il ne se vexera pas.

**Le coût de cette évaluation retombe sur vous.** Chaque évaluation (plan, recommandation, diff) est une décision, et elles s'accumulent, surtout avec plusieurs sessions ouvertes et des changements de contexte toute la journée. La fatigue est rarement émotionnelle : c'est **le volume de décisions**. Le vrai danger n'est pas de s'énerver mais de **se fatiguer au point d'arrêter d'évaluer et de tamponner** ce que propose Claude Code. C'est précisément le moment où **votre jugement, qui est votre travail, s'éteint**. Quand on s'en aperçoit : aller marcher, ou fermer quelques terminaux. Le travail attendra.

---

## 4. Nommer les fichiers pertinents

Claude Code peut explorer, mais **nommer directement les fichiers fait économiser beaucoup de tokens**. La syntaxe **`@`** ajoute les fichiers à la conversation et les marque comme importants : on dit sur quoi on va travailler au lieu d'attendre qu'il cherche.

- Pas besoin de connaître le chemin exact : taper `@` propose des chemins, chaque lettre affine la liste.
- Exemple : « Relis `@src/routes/auth.js` et `@src/lib/validators.js`. La route signup accepte un email vide. **Explique le plus petit correctif avant d'éditer.** »
- Une fois trouvé, le fichier est « retenu » pour la session : inutile de répéter `@`.

---

## 5. Les commandes slash, sans catalogue

Trop de commandes pour un catalogue imprimé ; seules les plus utiles et stables sont présentées. La plus utile est la moins glamour : **`/help`**. Taper simplement **`/`** affiche toutes les commandes et skills disponibles.

**Catégories :**
- **Intégrées** : `/clear`, `/compact`, `/context`, `/goal`, `/help`, `/login`, `/mcp`, `/plan`, `/resume`…
- **Basées sur des skills** : prompts ou workflows réutilisables définis par vous ou l'équipe (les anciennes « commandes personnalisées » dans `.claude/commands/` sont à migrer en skills, chapitre 6).
- **Fournies par des plugins** : un plugin regroupe skills, commandes, serveurs MCP et hooks (chapitre 8).
- **Fournies par MCP** : extension des appels d'outils par des systèmes externes (chapitre 7).

### 5.1 Trois commandes de contexte, utiles tout de suite

| Commande | Effet |
|---|---|
| `/clear` | Nouvelle conversation sans quitter le répertoire (**réinitialise** le contexte) |
| `/compact` | Résume une longue conversation pour continuer avec moins de pression (**compresse**) |
| `/context` | Montre où partent les tokens de la fenêtre de contexte (**mesure**) |

**Grands dépôts :** ne pas faire tout regarder en espérant un bon choix. Pointer les fichiers ou dossiers voulus, `/clear` en changeant de tâche sans rapport, `/compact` **avec des instructions** pour continuer (ex. préserver la sortie Vitest en échec, le nom de branche, la décision de garder le stockage derrière `storage.js`, la prochaine commande de test).

⚠️ **Piège : `/focus`** ne veut pas dire « ne lire que ces dossiers ». À ce jour, il bascule un affichage focalisé en plein écran. Pour restreindre le travail : nommer les chemins, utiliser des règles projet limitées à des chemins, ou changer les fichiers accessibles.

### 5.2 Autres commandes utiles

- **`/btw`** : question annexe courte **sans dérailler la tâche en cours** (« pourquoi cette bibliothèque ? », « est-ce une bonne pratique ? »). Si ça devient une vraie discussion, **`/branch`** crée une conversation séparée pour ne pas contaminer la session. L'auteur trouve `/btw` génial.
- **`/code-review`** : relit les derniers changements et signale les problèmes, bugs compris ; peut les appliquer avec `--fix` ; accepte un **niveau d'effort**.
- **`/simplify`** : plus étroit, améliorations de réutilisation et de nettoyage, sans chasse aux bugs.
→ Les deux servent **après que ça marche, avant d'accepter comme implémentation finale**.
- **`/copy`** : copie la dernière réponse dans le presse-papiers (évite les retours à la ligne parasites du terminal) ; avec un nombre, la Nᵉ réponse la plus récente.
- **`/goal`** : enregistre le résultat attendu de la session ; central pour le travail agentique de longue durée (développé plus loin).
- **`/statusline`** : personnalise la ligne de statut (modèle, branche, répertoire, tokens…).
- **`/usage`** : informations d'usage, avec un graphique de la fenêtre de contexte.

La liste évolue : à chaque nouvelle version, taper `/` pour découvrir les nouveautés, puis `/help` ou la doc en ligne.

---

## 6. Régler l'effort selon la tâche

Niveaux : **low, medium, high, xhigh, max, auto**, plus **ultracode** (raisonnement xhigh + orchestration automatique de workflows).

L'effort échange **intelligence contre vitesse et coût en tokens** :
- plus haut → raisonne plus longtemps, explore plus, utilise plus d'outils ;
- plus bas → plus rapide et moins cher.

Recommandation d'Anthropic pour le code et l'agentique : **high à xhigh** (le défaut exact a varié selon les modèles). Partir de **high**, monter à **xhigh** pour les tâches les plus exigeantes, **plancher à high** pour tout ce qui demande du vrai jugement, **medium ou low** pour les petites tâches bien délimitées ou sensibles à la latence.

**Les deux extrêmes échouent en sens inverse :**
- **trop peu sur un problème difficile** → l'agent sous-réfléchit : périmètre trop étroit, arrêt prématuré, résultat superficiel. Solution : monter l'effort ;
- **trop sur une tâche facile** → il sur-travaille : traite une ligne comme une revue d'architecture, dépense des tokens inutiles, sur-conçoit parfois.

Conseil : faire **quelques expériences** avec la même requête en low et en high ; les différences peuvent être spectaculaires. L'auteur reste souvent trop longtemps en xhigh et le paie en tokens et en délais.

**`/effort` sans argument** affiche **un curseur** (de « Plus rapide » à « Plus intelligent », ultracode à l'extrémité). Suite : chapitre 5 (cadence de revue selon ce qu'un changement peut casser), chapitre 11 (effort comme levier majeur de la facture de tokens).

---

## 7. Ce qui compte comme un outil

« Outil » ne veut pas dire ce qu'on croit. Historiquement, on est passé du « function calling » au « tool support » (les docs d'API emploient les deux). L'idée : le modèle appelle **une fonctionnalité qui ne fait pas partie de lui**.

Un développeur pense Git, npm, Docker, Playwright, SonarQube : Claude Code les utilise (via Bash ou MCP). Mais il compte aussi comme appels d'outils des opérations bien plus petites :
- lire, éditer ou écrire un fichier ;
- lister les fichiers du projet ;
- exécuter n'importe quelle commande shell ;
- appeler un outil MCP ;
- récupérer du contenu web ;
- les opérations Git.

En somme : **tout ce que Claude Code considère comme extérieur** à la génération de code. Il demande au harnais d'agir dans l'environnement, puis lit le résultat avant de décider de la suite.

Importance :
- **pour les permissions** (chapitre 5) ;
- **pendant le travail** : une longue tâche n'est pas un acte continu mais **une boucle** (raisonner → appeler un outil → lire le résultat → raisonner).

**Avantage pratique :** on peut **ajouter des instructions en cours de route**. Claude Code les prend en compte **juste avant le prochain appel d'outil**, sans attendre la fin du plan initial. On peut **piloter** (*steer*, terme de l'appli desktop) en cours d'exécution.

---

## 8. Le mode headless

Donner un prompt, laisser Claude Code faire le travail ou l'analyse, **imprimer le résultat et quitter** : `-p` / `--print`.

```
claude -p "explain this function"
git diff -- src | claude -p "review this diff for likely bugs"
```

Utile quand Claude Code **fait partie d'un autre workflow** : scripts shell, analyses rapides dont la sortie est parsée par un autre outil. L'auteur s'en sert surtout pour **les revues de code** : un autre outil (Codex, Antigravity) génère le code, et on lui donne la permission d'exécuter `claude -p` pour la revue.

Continuer une conversation précédente en headless : `-c` / `--continue`.
```
claude -c -p "Check whether the latest change fixed the type error"
```
→ reprend la conversation la plus récente du répertoire, envoie un prompt, imprime la réponse, quitte.

Claude Code est donc **à la fois interactif et scriptable** (utilisé plus sérieusement au chapitre 9).

---

## 9. Reprendre une conversation

Une session = **conversation sauvegardée, liée à un répertoire**, avec requêtes, réponses, appels et résultats d'outils.

| Commande | Effet |
|---|---|
| `claude -c` / `--continue` | Reprend la conversation la plus récente du répertoire |
| `claude -r` / `--resume` | Ouvre une session précise (ID ou nom) ; sans argument, un sélecteur interactif |
| `claude -n "auth-refactor"` | Démarre une session **nommée** |
| `/rename` | Renomme la session en cours |
| `/resume` (dans une session) | Bascule vers une autre conversation sauvegardée |

Les ID étant aléatoires, **nommer ses sessions** est la façon pratique de les retrouver quand on jongle entre branches ou tâches. Dans `claude --resume "auth-refactor"`, ce n'est pas un terme de recherche mais le nom donné à la session.

⚠️ `claude "un texte"` sans option **démarre une session interactive** avec ce texte comme premier prompt.

**Raccourci de secours :** **Échap deux fois** ouvre le sélecteur de **rewind / checkpoint** pour revenir délibérément à un point antérieur quand la conversation ou l'état de travail est parti dans la mauvaise direction, **plutôt que d'essayer de s'en sortir en discutant**.

---

## 10. Le Plan Mode

Les premiers outils agentiques se reconnaissaient à leur **empressement à éditer** ; il fallait vite apprendre la touche Échap pour les arrêter avant qu'ils réécrivent tout.

Le **Plan Mode** empêche une étape de réflexion de basculer en implémentation sans permission : on décrit le changement, Claude Code propose fichiers probables, étapes, commandes et risques. **Rien ne change sur le disque** avant qu'on accepte ou révise le plan.

Déclencheurs :
- **Shift+Tab deux fois** en session interactive ;
- **`/plan`**, avec ou sans description ;
- le demander en langage naturel : « Faisons un plan pour ajouter la persistance locale avant d'éditer » (si la bascule n'est pas automatique dans votre version, `/plan` est le chemin explicite).

Utile pour :
- changements multi-fichiers ;
- code inconnu ;
- migrations ou refactorings larges ;
- comportements subtils où une mauvaise interprétation produirait du code plausible.

Idéalement sur une branche git séparée, mais dans tous les cas : **relire et approuver le plan avant exécution**.

### 10.1 Demander les alternatives

Exemple : changer le type d'une colonne. Le plan propose `ALTER TABLE ... USING`. Avant d'accepter : « **Quelles autres approches existent, et quand chacune est-elle la bonne ?** »

Réponse type : toutes mènent au même schéma ; ce qui les distingue, c'est **la durée du verrou et la réversibilité en cours de route**.
- **`ALTER TABLE` en place** : verrou exclusif + réécriture de la table → bien pour une petite table ou une fenêtre de maintenance, coûteux sur une grosse table en production.
- **Expand-contract** : nouvelle colonne, backfill par lots, double écriture côté appli, bascule des lectures, suppression de l'ancienne → **défaut sûr sous trafic**, réversible à chaque étape, mais sur plusieurs déploiements.
- **Table fantôme** (créer, copier, renommer) → pour beaucoup de changements simultanés.

---

## 11. Les styles de sortie

Un **style de sortie** change **la façon dont Claude Code répond** ; c'est en fait un message système appliqué à la session (ton, rôle, format), sans changer ce qu'est le projet, ses commandes ou les décisions d'architecture.

Styles intégrés :
- **Default** : mode d'ingénierie normal ;
- **Proactive** : exécute immédiatement, minimise les interruptions, préfère l'action à la planification ;
- **Explanatory** : plus pédagogique, justifie l'implémentation ;
- **Learning** : plus collaboratif, peut vous demander d'écrire de petits morceaux.

Changement : l'ancienne commande dédiée a été remplacée par **`/config` → Output style** (Espace pour voir les options). Prend effet **à la nouvelle session** ; réglage stocké au niveau du projet local.

**Styles personnalisés** = fichiers Markdown dans `~/.claude/output-styles` (perso) ou `.claude/output-styles` (projet). Le nom du fichier devient le nom du style, sauf champ `name` dans le frontmatter.

⚠️ **`keep-coding-instructions: true`** est le réglage clé : un style personnalisé remplace le prompt système et **ne conserve pas automatiquement les instructions d'ingénierie logicielle** intégrées. Si on change seulement la façon de communiquer tout en continuant à coder, il faut les garder.

**Exemple : `skeptical-senior-engineer`.** Pas grincheux pour amuser la galerie, mais :
- contester les hypothèses risquées ;
- distinguer **« marche en local »** de **« prêt à être utilisé »** ;
- exiger des preuves quand une affirmation dépend de tests, docs, logs, benchmarks, migrations, permissions, sécurité ou comportement en prod ;
- nommer les modes d'échec probables et **la plus petite vérification** qui les révélerait ;
- préférer fichiers, diffs, commandes et tests aux impressions ;
- **ne pas être négatif par principe** : si le plan est bon, le dire brièvement et expliquer pourquoi.
En revue de code : identifier le rayon d'impact, la cohérence avec les patterns du projet, tests manquants, retours arrière, risques de migration, auth/permissions, secrets, couplages cachés ; séparer bloquants et améliorations ; **finir par ce qui rendrait confiant pour livrer**.

À utiliser quand **le scepticisme est le but** (revue de conception, migration risquée, montée de dépendance, juste après que Claude Code annonce que tout marche). Pour l'implémentation ordinaire, Default reste un bon… défaut.

---

## 12. Conversations et fenêtre de contexte

**Les requêtes à un LLM sont sans état.** Via l'API, « Je m'appelle Inigo Montoya » puis « Comment je m'appelle ? » → le modèle ne sait pas (démonstration en Python avec le SDK Anthropic : deux appels indépendants).

Dans Claude Code (comme l'appli desktop ou le site), ça marche car **toutes les requêtes et réponses précédentes sont renvoyées avec chaque nouvelle requête**. Chaque requête est donc **plus longue et plus chère** que la précédente, mais c'est le prix d'une conversation cohérente.

**Fenêtre de contexte** = nombre maximal de tokens que le modèle peut tenir. Anciens modèles : ~100–200 k (vite rempli) ; récents : jusqu'à **1 M ou plus**, avec un débat sur l'efficacité de la récupération au-delà de quelques centaines de milliers.

**RAG** (Retrieval-Augmented Generation) est né en partie de cette limite : n'ajouter au contexte que les passages pertinents de la doc. Inutile pour l'appli d'exemple, important sur de gros systèmes d'entreprise.

Claude Code affiche les tokens utilisés et **compacte automatiquement** à l'approche de la limite (résumé des anciens tours). Certains préfèrent plus de contrôle : `/clear` après une décision majeure, `/compact` à la fin d'une tâche. (Gestion active du budget : chapitre 4.) Personne n'aime ces limites ; elles cesseront peut-être un jour d'être un sujet, mais pas encore.

---

## 13. Mise en pratique : persistance locale du lyrics-trainer

Objectif : au rechargement, l'appli **se souvient de la ligne travaillée**. Première fonctionnalité qui l'a rendue réellement utile (sur téléphone, sans connexion fiable ; revenir à la ligne 1 à chaque rechargement allait contre le but de l'outil).

**Prompt :**
- sauvegarder l'index de ligne dans `localStorage` à chaque avance ; au chargement, reprendre la position sauvegardée ; si elle est hors bornes, revenir à la ligne 0 ;
- **condition de succès** : après quelques lignes et un rechargement, on reprend au même endroit ; valeurs corrompues ou hors bornes → première ligne ;
- **garder la structure mono-fichier**, sans extraire de modules ni ajouter d'étape de build ;
- **passe de clarification** : questions ? oublis ? options négligées ?

Le prompt fait quatre choses : **comportement voulu, cas limite, condition de succès, préservation explicite de la structure** (sinon Claude Code risque d'« améliorer » l'architecture trop tôt).

**Questions et remarques de Claude Code :**
- le bouton Suivant doit-il revenir au début en fin de texte ?
- une valeur lue peut être absente, non numérique, flottante, négative ou hors bornes → **tout ramener à la première ligne** ;
- la clé étant « indépendante du texte », un index sauvegardé paraîtrait encore valide si on changeait de poème ;
- proposition d'un nom de clé de stockage. L'auteur a accepté toutes ses suggestions.

**Résultat :**
- une clé `lyricsTrainer.lineIndex` ;
- une fonction `loadIndex()` exécutée au démarrage (conversion en nombre, vérification entier / ≥ 0 / < nombre de lignes, sinon 0), qui remplace `let currentIndex = 0` ;
- **une seule ligne** `localStorage.setItem(...)` dans le handler Suivant, juste après la mise à jour de l'index.

**Vérification manuelle :** cliquer plusieurs fois, noter « Line N of 14 », recharger. **Une reprise correcte ressemble à « rien ne s'est passé »** : seul le compteur le prouve. Dans la console : `localStorage.getItem(...)` montre la valeur ; `setItem(..., "99")` puis rechargement → retour à la ligne 1 ; idem pour `"abc"`.

### 13.1 Question de conception : pourquoi pas une fonction `saveState()` ?

Réponse de Claude Code (résumée) : une fonction **mérite d'exister** quand elle apporte **un deuxième point d'appel, une logique non triviale, ou un nom qui explique ce que le code ne dit pas**. La sauvegarde n'a rien de tout ça (un seul endroit, une seule instruction, lisible). Le chargement, lui, a une conversion, une garde en trois parties et un repli : **de la vraie logique qui mérite un nom**. **L'asymétrie est voulue : l'extraction doit suivre la complexité, pas la symétrie.** Dès qu'un deuxième endroit devra sauvegarder (bouton Précédent, réinitialisation), `saveState()` se justifiera.

→ **On ne refactore pas juste parce qu'un pattern existe.**

### 13.2 Revue globale après le changement

> Maintenant que c'est fait, prends du recul et relis toute l'appli. Cherche les problèmes que ce changement a pu introduire ou révéler (gestion d'état, cas limites, organisation du code). Ne modifie rien, rapporte.

Comme tout développeur, Claude Code se perd dans les détails en travaillant ; lui faire **regarder la vue d'ensemble ensuite** donne souvent de bons résultats. C'est plus large que `/code-review`, qui ne relit que le dernier changement.

---

## À retenir

1. **Claude Code est un coéquipier dans le projet**, pas une boîte de recherche.
2. **Explorer en conversation, mais devenir délibéré dès qu'on demande un changement** : symptôme, comportement voulu, emplacement, conventions, limites. Un prompt précis coûte souvent moins cher.
3. **Toujours une condition de succès** : ce que « terminé » veut dire, pas comment faire.
4. **Autoriser l'agent à signaler l'ambiguïté** et à demander de choisir.
5. **Résultats plutôt qu'implémentation** ; formuler les contraintes **positivement** et **avec leur raison**.
6. **Énoncer explicitement le périmètre** : les modèles récents sont littéraux.
7. **Séparer comprendre et agir** ; faire une passe de clarification avant les changements non triviaux.
8. **« Explique comme si j'étais sceptique »** ou demander l'argument inverse contre la complaisance ; attention à **la fatigue décisionnelle** qui mène au tamponnage.
9. **`@fichier`** pour cibler et économiser des tokens.
10. **Commandes clés** : `/help`, `/clear`, `/compact` (avec instructions), `/context`, `/btw`, `/branch`, `/code-review`, `/simplify`, `/copy`, `/goal`. `/focus` ne restreint pas le périmètre.
11. **Régler l'effort** : high par défaut, xhigh pour le difficile, low/medium pour le simple ; expérimenter.
12. **Tout est appel d'outil**, même lire un fichier ; le travail est une boucle, qu'on peut **piloter en cours de route**.
13. **Headless (`-p`)** pour les scripts et les revues croisées ; `-c` pour continuer.
14. **Nommer ses sessions** (`-n`, `/rename`) ; **Échap ×2** pour revenir à un checkpoint plutôt que discuter.
15. **Plan Mode** pour les changements larges, et demander les **alternatives** avant d'accepter.
16. **Styles de sortie** via `/config`, avec `keep-coding-instructions: true` pour les styles personnalisés.
17. **Les LLM sont sans état** : la conversation est renvoyée à chaque requête ; la fenêtre de contexte est finie.
18. **L'extraction suit la complexité, pas la symétrie** ; après chaque fonctionnalité, **revue globale**.

*Chapitre suivant (4) : l'appli marche, mais elle devient difficile à tester.*
