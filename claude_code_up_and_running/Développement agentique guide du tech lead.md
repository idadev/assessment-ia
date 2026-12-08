# Développement agentique : guide du tech lead

Oct 26, 2026 · @Idir

## Point de départ

Une équipe de 9 développeurs sur une vingtaine de services Spring Boot est un **gratte-ciel** au sens du livre. La frontière n'est pas la taille mais la coordination : dès que plusieurs personnes travaillent dans les mêmes dépôts avec une CI partagée, toute la discipline s'applique.

Le livre est écrit autour de Claude Code, mais presque tout ce qu'il défend relève de la façon d'encadrer l'agent, pas de l'outil lui-même. Ça se transpose à Mistral Vibe ; seuls les noms des commandes et des fichiers changent.

## Ce qu'il faut retenir

1. **Le but n'est pas plus de code, c'est un coût de changement plus bas.** Chaque ligne générée est une ligne à maintenir. Si l'équipe double son débit et double sa dette, c'est une perte. Mesurer le succès en maintenabilité, pas en volume.
2. **L'agent implémente ; l'humain dirige, vérifie et juge.** Diriger sans jugement est pire qu'implémenter avec jugement. Le rôle de tech lead vaut donc plus qu'avant. Le risque principal concerne les profils juniors, qui produiront du travail plausible mais subtilement faux.
3. **Des preuves, pas la parole de l'agent.** « Terminé » doit correspondre à des conditions vérifiables. Le dépôt, la CI et Sonar font foi, pas le résumé de l'agent.
4. **Relire selon le risque, pas selon la taille du diff.** Deux lignes près de l'authentification, d'un consumer Kafka ou d'une migration de données méritent plus d'attention que 300 lignes de DTO.
5. **Ce qui doit tenir ne doit pas vivre dans la conversation.** Gradation : chat < fichier d'instructions < skill < hook, permission ou CI. Choisir l'outil selon le type d'échec : une procédure oubliée se corrige par un skill, pas par une règle de plus.
6. **L'attention humaine est la ressource rare.** Fatigue des permissions, fatigue des décisions, validation par réflexe : tout ce qu'on met en place doit concentrer l'attention sur les décisions difficiles à annuler.

## Ce que tu dois mettre en place

- **Un fichier d'instructions agent par dépôt** (`AGENTS.md`, avec `@AGENTS.md` dans un `CLAUDE.md` si certains utilisent Claude Code). Court : build, tests, frontières de modules, conventions non évidentes. Versionné et modifié par MR avec revue, comme un `CONTRIBUTING.md`. Le faire générer, puis le relire vraiment : un fichier faux est pire que pas de fichier.
- **Des règles de permissions partagées et versionnées.** Interdire le push, la lecture des fichiers de secrets et les appels réseau ad hoc. Autoriser `mvn test`, `git status` et `git diff`. Sous Windows natif, il n'y a pas de sandbox : ces règles d'interdiction sont la ligne de défense, ou alors WSL2.
- **Un modèle de spec dans les tickets**, avec quatre rubriques. Une tranche vérifiable par ticket, et la spec reste vivante.
  - Postconditions : ce qui doit être vrai à la fin.
  - Préconditions : ce qui doit être vrai au départ.
  - Invariants : ce qui ne doit jamais casser.
  - Critères négatifs : ce qui ne doit pas arriver.
- **Un workflow « prêt pour MR » exécutable.** Une checklist encodée qui n'a que des droits de lecture et de test, rend un verdict (prêt / presque prêt / pas prêt) et n'a pas le droit de pousser ni de fusionner. Une règle écrite s'oublie, une procédure outillée non.
- **Des garde-fous CI non négociables.** Quality gate Sonar (80 % de couverture sur le nouveau code) et règle explicite : un agent ne modifie pas un test, un seuil ou un job CI sans justification séparée. En revue, on lit les tests modifiés avant le code.
- **Des tests d'intégration qui démarrent comme la prod.** Cas du `@Lazy` retiré : tests verts, couverture à 100 %, plantage au démarrage en prod parce que le profil de test n'activait pas le même composant. Ici : Kafka via Testcontainers, avec les mêmes profils que la prod.
- **Une relecture par un second regard.** Un relecteur en lecture seule spécialisé (tests, sécurité), idéalement un autre modèle que celui qui a écrit le code, car il ne partage pas ses angles morts.
- **Un modèle de MR** en quatre sections : ce qui a changé, frontières non touchées, vérifications avec chiffres réels, points d'attention pour le relecteur. Y ajouter les décisions prises par un humain.
- **Une politique écrite dans le dépôt** sur la mention de l'usage de l'IA, et une vérification de ce qui part chez le fournisseur (rétention, entraînement) selon le contrat.

## Ce que tu dois recommander aux développeurs

- Toujours travailler sur une branche ou un worktree, et dire explicitement à l'agent de ne pas pousser.
- Lire avant d'agir : séparer « explique-moi » et « modifie », et demander à l'agent ses questions avant tout changement non trivial.
- Un bon prompt contient :
  - l'objectif ;
  - la condition de succès ;
  - des contraintes formulées positivement, avec leur raison ;
  - un périmètre explicite ;
  - la consigne « arrête-toi et demande si c'est ambigu ».
- Le mode plan pour tout ce qui est multi-fichiers ou de type migration.
- Lire le diff soi-même et ne jamais accepter un test affaibli pour passer au vert.
- Une seconde passe « prends du recul, qu'a-t-on oublié ? » après chaque fonctionnalité.
- « Explique comme si j'étais sceptique » quand l'agent est trop d'accord.
- Déboguer par couche (contexte, outil, permission, service externe, test, code) avant de corriger.
- Après un échec, se demander si une session neuve dans six mois referait l'erreur. Si oui, ajouter un garde-fou ; sinon, rien.
- Ne pas installer de skills ou plugins tiers sans les lire, et traiter toute sortie d'outil comme une entrée non fiable (cas jqwik).
- Pas de mode sans permissions hors environnement jetable.

## Pièges à surveiller

- **Les juniors** : ils doivent utiliser l'agent comme tuteur (« pourquoi ce pattern ? ») plutôt que comme pilote. Prévoir du binômage et une revue renforcée.
- **Trop de règles et de skills** : chacun doit avoir gagné sa place en attrapant un vrai échec.
- **L'agitation n'est pas du progrès**, surtout avec plusieurs agents en parallèle.
- **Des connaissances d'entraînement périmées** sur Spring Boot 4 ou Java 25 : imposer la consultation de la doc à jour ou des dépôts d'exemples officiels plutôt que la mémoire du modèle.

## Pilote proposé

La migration des 20 services vers Spring Boot 4.1 ferait un excellent pilote. Elle est répétitive (donc bonne candidate à un skill), mesurable par les tests, et elle force la discipline : une spec par service, une MR par service, des preuves à chaque étape.
