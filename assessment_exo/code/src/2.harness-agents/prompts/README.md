# Prompts applicatifs

Le parcours checkout utilise `revue-locale.md`, chargé par
`gitlab_review.load_review_prompt` : propositions d'outils de lecture fermés,
puis résultat `status/summary/findings/coverage`. Les constats structurés citent
un critère explicitement fourni et des lignes effectivement lues. La vérification
du contrôleur porte sur ces références, pas sur la vérité du diagnostic.
Cet asset est une synthèse locale.

Le daemon sélectionne le prompt avec `gitlab_jobs.load_daemon_prompt` :

| Traitement | Fichier | Outils accessibles au modèle |
| --- | --- | --- |
| Analyse de ticket | `analyse-besoin.md` | Aucun |
| Réponse à une mention sur ticket | `discussion-ticket.md` | Aucun |
| Revue ou réponse sur MR | `revue-locale.md` | `list_files`, `search`, `read_lines`, `compare` |

La réponse sur ticket reprend la note ciblée et l'instantané courant, sans
checkout ni ancien rapport. La langue vient du TOML. Le contrôleur fixe les
capacités et le périmètre de chaque conversation ; aucun prompt ni texte du
dépôt ne peut les étendre. Seul le contrôleur lance Git ; il n'exécute pas le
code ni les tests du dépôt.

## Contrats historiques diff/analyse/discussion

Trois modes locaux, chargés par `gitlab_prompts.load_prompt` :

| Mode | Fichier | Sections de sortie JSON |
| --- | --- | --- |
| Analyse d'issue | `analyse-besoin.md` | scope, facts, hypotheses, questions, options, plan, verification |
| Revue du diff MR | `revue-bugs.md` | scope, intent, findings, verification, coverage |
| Réponse dans la MR | `discussion-mr.md` | scope, answer, evidence, corrections, next_steps |

Chaque sortie contient uniquement `status` et `sections`. Le statut est
`complete`, `partial` ou `refused` ; chaque section est un texte non vide.
`complete` ne signifie pas que le code est correct ni qu'une action a réussi.
Le parseur valide la structure, **pas la vérité ou la sécurité du texte**.

La version comprend le mode, la révision du contrat `v1` et l'empreinte SHA-256
du prompt chargé. Toute modification du texte change donc sa provenance.
Les sources personnelles d'adaptation ne sont pas nécessaires à l'exécution.

`parse_result(prompt, raw, max_bytes=...)` exige une borne explicite de sortie,
refuse champs inconnus/dupliqués, sections absentes et JSON invalide. La future
couche fournisseur devra également borner la réception **avant** accumulation.
Le chargement d'un asset est limité à 32 Kio ; ce n'est pas un budget LLM.

Les prompts demandent une langue fournie explicitement par le contrôleur, sans
choisir de langue par défaut. Ces contrats portent sur le contexte fourni :
ils ne proposent pas de commande ni d'environnement d'exécution. Les résultats
ne contiennent pas de signature : le contrôleur conserve le rendu final et le
refus des quick actions.

Le parcours historique `gitlab_trial.trial`, sous `test/legacy/`, conserve le
fournisseur en lecture seule sans outils. L'unique CLI courante lance le daemon.
Les réponses scriptées des tests vérifient les contrats, pas l'efficacité réelle
des instructions auprès d'un modèle.
