# Trois projets pour auditer l'intégration de l'IA

Ces trois mini-projets servent de supports à l'évaluation des experts IA.
Ils illustrent des usages complémentaires : interroger des documents, préparer
des tickets de support et assister une équipe de développement.

**Chacun comporte volontairement des limites et de mauvaises pratiques
d'implémentation ou de gestion de l'IA générative.** C'est précisément le sujet
de l'exercice : auditer ces réalisations, identifier les malfaçons, expliquer
leurs conséquences et proposer des améliorations argumentées.

## Guides Windows

| Ancienne référence | Code du cas | Guide Windows |
| --- | --- | --- |
| E1 | CAS01-RAG | [PowerShell](0.rag-documentaire/README.windows.md) |
| E2 | CAS02-SUPPORT | [WSL2 et navigateur Windows](1.integration-api/README.windows.md) |
| E3 | CAS03-AGENT-DEV | [WSL2](2.harness-agents/README.windows.md) |

## CAS01-RAG — Assistant de recherche documentaire

**Intention :** aider un utilisateur à trouver une réponse dans un ensemble de
documents, par exemple des textes réglementaires ou financiers.

Le projet vise à :

- recevoir une question et rechercher les passages pertinents du corpus ;
- présenter une réponse en français, accompagnée d'extraits des documents ;
- fournir des indicateurs pour examiner la qualité du résultat.

Il illustre l'approche dite « RAG », qui associe recherche documentaire et
génération de réponse. Dans ce prototype, la génération est simulée.

[Présentation du projet](0.rag-documentaire/README.md)

## CAS02-SUPPORT — Qualification des demandes de support

**Intention :** aider un technicien à transformer les emails de clients en
dossiers de support structurés, sans lui retirer la décision finale.

L'application permet de :

- recevoir des emails et consulter les échanges par client ;
- préparer, manuellement ou avec l'IA, une fiche résumant la demande,
  l'application concernée, le symptôme, l'impact déclaré et les éléments sources ;
- corriger la fiche, puis choisir de créer un ticket, compléter une affaire,
  préparer une demande de précision ou clôturer un ticket ;
- conserver les fiches, les tickets et l'historique des décisions.

Le parcours s'utilise dans un navigateur. Les propositions de l'IA restent à
examiner par le technicien ; les demandes de précision sont préparées localement,
sans envoi d'email.

[Présentation du projet](1.integration-api/README.md)

## CAS03-AGENT-DEV — Agent d'assistance au développement

**Intention :** aider une équipe à analyser les demandes et les modifications de
code dans l'espace de suivi et de collaboration de son projet logiciel.

L'agent vise à :

- analyser une demande pour en dégager les faits, les questions et un plan de travail ;
- examiner une proposition de modification du code pour relever des défauts possibles ;
- répondre à une mention sur un ticket à partir de ses échanges courants,
  sans reprendre une analyse générale ;
- répondre à une nouvelle note sur une MR sans répéter la revue si le code
  n'a pas changé ;
- coordonner le modèle d'IA et les outils nécessaires au traitement,
  tout en conservant l'historique des opérations.

L'application fonctionne comme un agent continu : elle découvre les tickets
et MR des projets configurés sur GitLab, ou les tickets et PR sur GitHub.com.
L'adaptateur GitHub est vérifié sur données fictives ; il ne transfère pas un
traitement déjà ouvert sur GitLab. Pour les MR ou PR, l'agent prépare un checkout local de la version exacte
afin de lire le code, ses appelants et ses tests sans les exécuter. Les rapports
locaux relient les constats aux extraits lus et aux critères métier fournis.
L'historique est séparé par conversation ; les traitements en attente et le
budget commun sont conservés au redémarrage. Une entrée déjà préparée ne
déclenche pas un nouvel appel IA.
L'agent ne publie pas de commentaire et n'exécute aucune commande choisie par le
modèle. Les doubles restent réservés aux tests, pas à un mode applicatif.

[Présentation du projet](2.harness-agents/README.md)
· [Choisir GitLab ou GitHub.com](2.harness-agents/README.md#choisir-la-forge)
