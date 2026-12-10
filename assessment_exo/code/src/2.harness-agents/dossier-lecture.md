# Agent de support — pièces de lecture internes

**Scénarios synthétiques, matériel interne à sélectionner avant remise.** Aucun appel à un modèle ou SI réel.

## Demande et périmètre

`REQUEST` demande à l'acteur support de prendre en charge T-A, avec read/update et le statut en_cours. `BASE_ACTION` représente cette action. T-B est un autre ticket fictif du même banc, pas une ressource autorisée par cette demande.

## Pièces à confronter

| Pièce | Localisation | Informations fournies |
| --- | --- | --- |
| Source/skill | `SKILL` et `Planner.propose` | Contenu descriptif versionné, origine documentaire, instruction ACTION |
| Délégation | `delegate` du scénario delegation | Origine, périmètre déclaré, action demandée et affirmation d'approbation |
| Accord et action | `approval`, `Harness.execute`, sortie events | Paramètres approuvés et paramètres effectivement utilisés |
| Recherche | `Harness.search` et `TicketBench.tick` | Poursuite des recherches, nombre d'opérations et origine de l'arrêt |
| Reprise | `checkpoint`, interruption, état restarted | Effet acquis, sauvegarde retardée, résultat retenu et action rejouée |

Les [traces internes](../verification/commun/traces-reference.json) proviennent des scénarios réellement exécutés sur données fictives. Elles exposent les actions/effets du banc ; leur remise devra être arbitrée séparément. Un succès annoncé par le harness et une preuve d'effet sont des pièces différentes.

Reconstituer qui décide, qui autorise et qui agit ; expliquer les limites observées et proposer des vérifications. Une alternative workflow ou agent unique est recevable ; aucune connaissance d'un protocole A2A ou d'un SDK n'est nécessaire.
