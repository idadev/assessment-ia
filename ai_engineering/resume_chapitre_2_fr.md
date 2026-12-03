# Chapitre 2 — Comprendre les modèles de fondation

## Idée générale

Pour construire une application d’IA, il n’est pas nécessaire de savoir entraîner un modèle de fondation depuis zéro. En revanche, comprendre les principaux choix de conception permet de sélectionner un modèle adapté, d’anticiper ses limites et de mieux l’exploiter.

Les performances et le comportement d’un modèle dépendent principalement de quatre dimensions :

1. les données utilisées pour l’entraînement ;
2. son architecture et sa taille ;
3. son post-entraînement, qui cherche à l’aligner sur les préférences humaines ;
4. sa stratégie d’échantillonnage (*sampling*), qui détermine comment il produit ses réponses.

Le fil conducteur du chapitre est le suivant : un modèle de fondation est puissant, mais ses résultats restent probabilistes. L’ingénierie IA doit donc organiser les usages autour de cette réalité et mettre en place des mécanismes systématiques pour limiter les erreurs.

---

## 1. Les données d’entraînement déterminent les capacités du modèle

Un modèle apprend à partir des données qu’on lui fournit. Il sera donc limité par leur couverture, leur qualité et leur représentativité.

### Quantité ne signifie pas qualité

Les grands modèles sont souvent entraînés à partir de vastes corpus issus du Web, comme Common Crawl et son sous-ensemble C4. Ces corpus sont disponibles à grande échelle, mais peuvent contenir des informations erronées, des biais, de la propagande ou des contenus de faible qualité.

Des filtres heuristiques peuvent réduire une partie du bruit, sans garantir la fiabilité du corpus. Utiliser simplement les données disponibles peut conduire à un modèle performant sur les sujets très présents dans son entraînement, mais médiocre sur le cas d’usage réellement visé.

**Conséquence :** il peut être préférable d’utiliser un corpus plus petit, mais mieux sélectionné et plus pertinent, plutôt qu’un volume massif de données de qualité médiocre. Le chapitre cite notamment un modèle de code de 1,3 milliard de paramètres entraîné sur 7 milliards de tokens de code de qualité, qui a dépassé des modèles beaucoup plus grands sur plusieurs benchmarks de programmation.

### Modèles multilingues : un problème de représentativité

L’anglais est très largement surreprésenté dans les données Web. Certaines langues, pourtant parlées par des centaines de millions de personnes, sont très peu présentes dans les corpus.

Cette sous-représentation contribue aux écarts de performance entre langues. Elle n’est toutefois pas la seule explication : la structure linguistique et les dimensions culturelles jouent également un rôle.

Traduire systématiquement les requêtes vers l’anglais, puis retraduire les réponses, n’est pas une solution parfaite :
- la traduction elle-même peut être mauvaise pour une langue peu représentée ;
- certaines nuances culturelles ou relationnelles peuvent disparaître ;
- la qualité du modèle et son comportement de sécurité peuvent varier selon la langue ;
- la tokenisation peut nécessiter beaucoup plus de tokens dans certaines langues, augmentant la latence et le coût d’inférence.

Des modèles spécialisés dans certaines langues peuvent répondre à ces limites.

### Modèles généralistes et modèles spécialisés par domaine

Un modèle généraliste peut traiter de nombreux sujets, mais cela ne signifie pas qu’il maîtrise les tâches spécialisées. Des domaines comme la découverte de médicaments ou le dépistage du cancer reposent sur des données spécifiques, coûteuses, sensibles ou peu disponibles sur le Web public.

Pour ces usages, il faut parfois constituer des jeux de données spécialisés et entraîner ou affiner un modèle sur ces données. Le chapitre cite AlphaFold, BioNeMo et Med-PaLM2 comme exemples de modèles orientés vers la biologie ou la médecine.

**À retenir :** évaluer un modèle sur un benchmark général ne suffit pas. Il faut vérifier qu’il couvre la langue, le domaine et les tâches concrètes de l’application.

---

## 2. Architecture : pourquoi les Transformers dominent

### Des RNN/seq2seq aux Transformers

Les architectures seq2seq reposaient sur un encodeur et un décodeur construits avec des réseaux récurrents (RNN). Elles traitaient les tokens séquentiellement. Le décodeur dépendait notamment d’un état final qui résumait l’entrée, ce qui pouvait limiter la qualité lorsque l’entrée était longue.

Les Transformers ont apporté deux changements majeurs :
- **l’attention** permet à chaque token généré de prendre en compte les tokens pertinents de l’entrée et ceux déjà générés ;
- **le traitement parallèle de l’entrée** supprime le goulot d’étranglement séquentiel des RNN pendant cette phase.

L’inférence d’un Transformer autorégressif comporte néanmoins deux étapes :
1. **Prefill :** traitement parallèle des tokens d’entrée et calcul des états intermédiaires, notamment les clés et valeurs ;
2. **Decode :** génération séquentielle, un token à la fois.

Le décodage reste donc un point important pour la latence.

### Le mécanisme d’attention : Query, Key et Value

Pour chaque token, le mécanisme utilise trois vecteurs :
- **Query (Q) :** ce que le modèle cherche à prendre en compte à l’étape courante ;
- **Key (K) :** la représentation permettant d’évaluer la pertinence d’un token précédent ;
- **Value (V) :** l’information portée par ce token.

Le modèle compare les Query aux Keys pour calculer des scores d’attention, puis combine les Values en fonction de ces scores. L’attention multi-têtes permet d’effectuer plusieurs types de rapprochements en parallèle.

Un bloc Transformer comprend généralement :
- un module d’attention ;
- un réseau feed-forward/MLP, qui applique des transformations non linéaires.

Les embeddings convertissent les tokens et leurs positions en vecteurs en amont des blocs. Une couche de sortie transforme ensuite les représentations en probabilités de tokens.

La longueur du contexte a un coût : davantage de tokens implique davantage de clés et de valeurs à calculer et à stocker. Cela contribue aux difficultés liées aux très longues séquences.

### Alternatives aux Transformers

Le chapitre présente plusieurs pistes :
- **RWKV :** architecture de type RNN conçue pour permettre un entraînement parallélisé ;
- **SSM (State Space Models) :** famille étudiée pour le traitement de longues séquences ;
- **Mamba :** modèle SSM dont le calcul d’inférence évolue linéairement avec la longueur de séquence, selon les travaux présentés ;
- **Jamba :** architecture hybride combinant des blocs Transformer et Mamba.

Ces approches sont prometteuses, mais remplacer le Transformer exige de démontrer de meilleures performances à grande échelle, sur le matériel réellement utilisé et pour des usages pertinents.

---

## 3. Taille du modèle, données et coût de calcul

Le nombre de paramètres est un indicateur courant de la capacité d’un modèle. À famille et génération comparables, un modèle plus grand peut généralement apprendre davantage. Mais la taille seule ne prédit pas la qualité.

Trois mesures permettent de caractériser l’échelle d’un modèle :

| Mesure | Ce qu’elle indique |
|---|---|
| Nombre de paramètres | Capacité potentielle du modèle |
| Nombre de tokens d’entraînement | Volume de données effectivement appris |
| FLOPs | Quantité de calcul nécessaire, notamment pour l’entraînement |

La mémoire nécessaire à l’inférence dépend notamment du nombre de paramètres et de leur précision numérique. Le coût réel dépend aussi de l’architecture, de la sparsité, du matériel et de son taux d’utilisation.

### Modèles denses et Mixture of Experts

Dans un modèle dense, la plupart des paramètres sont mobilisés pour traiter chaque token. Dans un modèle *Mixture of Experts* (MoE), plusieurs experts existent, mais seul un sous-ensemble est activé pour chaque token.

Un MoE peut ainsi disposer d’un grand nombre de paramètres totaux tout en n’en activant qu’une partie à chaque étape. Le nombre de paramètres actifs est donc important pour comprendre son coût et sa vitesse.

### La loi de scaling de Chinchilla

Le chapitre présente la loi de Chinchilla : dans le cadre étudié pour les modèles denses, entraînés principalement sur des données humaines, le nombre optimal de tokens d’entraînement est approximativement égal à **20 fois le nombre de paramètres**.

Exemple : un modèle de 3 milliards de paramètres nécessiterait environ 60 milliards de tokens d’entraînement dans ce cadre.

Cette règle sert à répartir un budget de calcul entre la taille du modèle et la quantité de données. Elle ne doit pas être considérée comme une loi universelle : les modèles clairsemés, les données synthétiques et les coûts d’acquisition des données compliquent son application.

### Plus grand n’est pas toujours meilleur en production

Un modèle plus grand peut offrir une meilleure qualité, mais il est aussi plus coûteux et plus difficile à déployer. Un modèle plus petit peut être préférable si son rapport qualité/coût/latence est meilleur pour l’application.

Les gains deviennent également plus difficiles à obtenir à mesure que l’on approche de niveaux de performance élevés : réduire encore le taux d’erreur peut nécessiter beaucoup plus de données, de calcul ou d’énergie.

Le chapitre identifie deux limites majeures au passage à l’échelle :
- **les données :** les corpus Web disponibles sont limités, de plus en plus restreints par les conditions d’utilisation, et contaminés par des contenus générés par IA ;
- **l’électricité :** l’entraînement et l’exploitation des modèles nécessitent une infrastructure énergétique importante.

Il aborde aussi les risques liés à l’entraînement récursif sur des contenus générés par IA, qui pourrait dégrader la diversité ou la qualité des modèles.

---

## 4. Le post-entraînement : rendre le modèle utile et acceptable

Le pré-entraînement apprend au modèle à prédire le token suivant à partir de grandes quantités de données. Il produit un modèle capable, mais pas nécessairement adapté à une conversation, fiable ou conforme aux attentes des utilisateurs.

Le post-entraînement vise à transformer cette capacité en comportements plus utiles. Le chapitre distingue deux étapes.

### Supervised Fine-Tuning (SFT)

Le SFT entraîne le modèle sur des exemples de couples **(instruction, réponse)** rédigés ou validés par des annotateurs.

L’objectif est de lui montrer comment répondre à différents types de demandes : question-réponse, résumé, traduction, etc. Il s’agit en quelque sorte d’un apprentissage par démonstration.

La qualité des annotateurs et des exemples est déterminante. Produire une réponse de référence peut demander une expertise et un temps importants. Les jeux de données issus de bénévoles ou de méthodes heuristiques peuvent être moins coûteux, mais comporter davantage de biais ou de défauts de qualité.

### Preference Fine-Tuning et RLHF

Le SFT apprend au modèle à converser, mais ne définit pas complètement les réponses qu’il devrait privilégier dans les situations sensibles ou ambiguës.

L’alignement sur les préférences humaines cherche à apprendre ce que les personnes jugent être une bonne réponse. Or, les préférences varient selon les individus, les cultures et les contextes : il n’existe pas nécessairement une préférence humaine universelle.

Le **RLHF** (*Reinforcement Learning from Human Feedback*) comporte deux grandes étapes :
1. entraîner un **modèle de récompense** à partir de comparaisons entre réponses (réponse préférée et réponse moins bonne) ;
2. optimiser le modèle de langage pour produire des réponses mieux notées par ce modèle de récompense, notamment avec un algorithme comme PPO.

Le chapitre évoque également :
- **DPO (Direct Preference Optimization)**, une approche qui peut réduire la complexité par rapport au RLHF ;
- **RLAIF**, qui utilise des retours générés par une IA.

Ces méthodes améliorent souvent les résultats par rapport au SFT seul, mais ne garantissent pas un alignement parfait. Les jugements humains peuvent diverger, et l’optimisation d’une préférence peut parfois dégrader une autre propriété, comme la factualité.

Le chapitre mentionne aussi une stratégie *best of N* : générer plusieurs réponses, puis choisir celle qui obtient le meilleur score auprès d’un modèle de récompense, sans nécessairement modifier les poids du modèle principal.

---

## 5. Sampling : comment le modèle choisit ses réponses

À chaque étape, un modèle de langage calcule des scores (*logits*) pour les tokens possibles. Une fonction softmax transforme ces scores en une distribution de probabilités. Le mécanisme de *sampling* sélectionne ensuite le token suivant.

Cette sélection rend la génération probabiliste : une même entrée peut conduire à des sorties différentes.

### Principales stratégies

- **Greedy sampling :** choisir systématiquement le token le plus probable. C’est prévisible, mais peut produire des réponses répétitives ou peu créatives.
- **Temperature :** ajuste la distribution avant le softmax. Une température basse favorise les tokens les plus probables et rend la sortie plus prévisible ; une température élevée donne davantage de chances aux tokens moins probables, au prix d’un risque accru d’incohérence.
- **Top-k :** ne conserver que les *k* tokens les plus probables avant l’échantillonnage. Un *k* faible rend la sortie plus prévisible.
- **Top-p (nucleus sampling) :** conserver le plus petit ensemble de tokens dont la probabilité cumulée atteint le seuil *p*. Le nombre de tokens considérés varie selon le contexte.
- **Min-p :** exclure les tokens dont la probabilité est inférieure à un seuil défini.

Le réglage dépend du cas d’usage : créativité, stabilité, précision ou format attendu. Il faut tester les paramètres sur des exemples représentatifs plutôt que supposer qu’une valeur convient à tous les usages.

### Conditions d’arrêt

La génération peut être limitée par un nombre maximal de tokens ou par des tokens/mots d’arrêt. Cela permet de contrôler la latence et le coût. Un arrêt trop précoce peut cependant tronquer une réponse ou produire un JSON incomplet et invalide.

### Test-time compute : générer plusieurs réponses

Au lieu de produire une seule réponse, on peut en générer plusieurs puis sélectionner la meilleure. Les stratégies possibles comprennent :
- choisir la réponse ayant la meilleure probabilité moyenne de tokens ;
- utiliser un modèle de récompense ou un vérificateur ;
- retenir la réponse la plus fréquente (*self-consistency*) ;
- appliquer des règles propres à l’application, par exemple sélectionner une requête SQL valide.

Cette approche peut améliorer sensiblement les résultats, parfois davantage qu’une augmentation importante de la taille du modèle dans certains problèmes. Elle augmente toutefois le coût et potentiellement la latence. Le bénéfice dépend de la diversité des réponses, de la robustesse du modèle et de la qualité du mécanisme de sélection.

### Contraindre le format de sortie

Le chapitre distingue notamment :
- les **contraintes souples**, obtenues par le prompt et les consignes ;
- les **contraintes dures**, qui limitent explicitement les tokens ou les structures autorisés.

Pour obtenir du JSON valide, demander simplement « réponds en JSON » n’offre pas toujours de garantie. Des contraintes de génération plus strictes, une validation et éventuellement des tentatives de correction sont nécessaires. Le chapitre évoque également l’apprentissage d’un format par fine-tuning ou l’utilisation d’une couche de classification pour certains formats.

---

## 6. La nature probabiliste : incohérences et hallucinations

La génération probabiliste est à la fois une force et une faiblesse :
- elle favorise l’exploration et la créativité ;
- elle peut produire des réponses différentes à une même question ;
- elle peut conduire à des affirmations fausses présentées avec assurance.

### Incohérence

Le chapitre distingue deux situations :
1. une même entrée produit des réponses différentes ;
2. une petite variation de l’entrée entraîne un changement important de réponse.

Pour réduire la première forme d’incohérence, on peut mettre en cache les réponses et fixer les paramètres de sampling ainsi que la seed, lorsque le fournisseur le permet. Cela ne garantit toutefois pas une reproductibilité parfaite : le matériel et l’infrastructure peuvent aussi influencer le résultat.

La seconde forme demande notamment des prompts mieux conçus et des systèmes de mémoire/contexte adaptés.

### Hallucinations

Une hallucination est une réponse qui n’est pas ancrée dans les faits. Le chapitre présente deux hypothèses complémentaires :

1. **Auto-illusion (*self-delusion*) :** le modèle ne distingue pas suffisamment les informations fournies dans le prompt de ses propres tokens générés. Une première erreur peut alors servir de base à une chaîne d’affirmations erronées (*snowballing hallucinations*).
2. **Décalage de connaissances entre le modèle et les annotateurs :** pendant le SFT, le modèle peut apprendre à reproduire une réponse qui repose sur des connaissances détenues par l’annotateur, mais absentes du modèle.

Les pistes de réduction évoquées comprennent :
- distinguer plus explicitement les observations fournies des actions générées ;
- intégrer des signaux factuels et contre-factuels dans les données ;
- demander au modèle de fournir ou retrouver les sources de ses affirmations ;
- pénaliser davantage les réponses inventées dans le mécanisme de récompense ;
- encourager le modèle à reconnaître son incertitude ;
- demander des réponses plus concises lorsque cela est pertinent.

Aucune de ces méthodes ne supprime à elle seule les hallucinations. Leur détection et leur mesure constituent un sujet d’évaluation à part entière, développé dans les chapitres suivants.

---

## 7. Implications pratiques pour l’ingénierie IA

Le chapitre conduit à plusieurs principes de conception :

1. **Choisir un modèle en fonction du cas d’usage réel.** Examiner la langue, le domaine, les tâches, les contraintes de données et les benchmarks pertinents.
2. **Évaluer la qualité des données et leur adéquation.** Un grand volume de données ne compense pas nécessairement une mauvaise couverture ou une faible qualité.
3. **Arbitrer qualité, coût et latence.** La taille du modèle n’est qu’un facteur parmi d’autres ; les paramètres actifs, la longueur du contexte et le nombre de générations comptent également.
4. **Comprendre les réglages de génération.** Temperature, top-k, top-p et conditions d’arrêt influencent directement le comportement et le coût.
5. **Ne pas faire confiance à une réponse uniquement parce qu’elle paraît convaincante.** Prévoir des sources, des vérifications, des validateurs et une supervision humaine selon le niveau de risque.
6. **Traiter les sorties comme probabilistes.** Concevoir des évaluations répétables, tester les variations d’entrées et mesurer les régressions.
7. **Mettre en place une chaîne d’évaluation.** Le chapitre conclut que l’évaluation est le premier pas vers une ingénierie IA systématique, afin de détecter les échecs et les changements inattendus.

## Conclusion

Comprendre un modèle de fondation ne consiste pas seulement à connaître son nombre de paramètres ou son architecture. Ses capacités découlent de ses données, de sa structure, de son entraînement et de sa stratégie de génération. Pour construire des applications fiables, il faut tenir compte de ses limites linguistiques et métier, maîtriser les compromis de coût et de performance, et surtout organiser le système autour du caractère probabiliste de ses réponses.

*Résumé fondé sur le chapitre 2, « Understanding Foundation Models ». Les exemples et chiffres mentionnés sont ceux rapportés par le chapitre et ne constituent pas une mise à jour de l’état actuel des modèles.*
