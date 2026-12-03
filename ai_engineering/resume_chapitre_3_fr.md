# Chapitre 3 — Méthodologie d’évaluation

## Idée centrale

Plus les systèmes d’IA sont utilisés, plus les conséquences d’une défaillance peuvent être graves. L’évaluation n’est donc pas une étape accessoire : elle permet d’identifier les risques, de mesurer la qualité réelle d’un système et de guider son amélioration. Pour les modèles de fondation, cette tâche est particulièrement difficile parce que leurs réponses sont ouvertes, variées et parfois difficiles à vérifier.

Le chapitre présente plusieurs méthodes d’évaluation automatique : les métriques de modélisation du langage, l’évaluation fonctionnelle, les mesures de similarité, les juges IA et l’évaluation comparative des modèles. Aucune méthode ne suffit à elle seule : il faut les combiner selon le cas d’usage, et conserver une place à l’évaluation humaine.

## 1. Pourquoi les modèles de fondation sont difficiles à évaluer

L’évaluation des modèles de fondation est plus complexe que celle des modèles de machine learning traditionnels pour plusieurs raisons :

- **Des réponses ouvertes :** pour une même question, plusieurs réponses peuvent être correctes. Il est donc difficile de constituer une liste exhaustive de réponses de référence.
- **Une qualité difficile à juger :** une réponse peut être fluide et cohérente tout en étant fausse. L’évaluateur doit parfois vérifier les faits, raisonner ou mobiliser une expertise métier.
- **Des modèles souvent opaques :** les détails sur l’architecture, les données d’entraînement et le processus d’apprentissage ne sont pas toujours accessibles. L’évaluation repose alors principalement sur les sorties observables.
- **Des benchmarks rapidement saturés :** lorsqu’un modèle atteint un score maximal, le benchmark ne permet plus de distinguer les progrès. GLUE a été suivi de SuperGLUE, NaturalInstructions de Super-NaturalInstructions et MMLU de MMLU-Pro.
- **Un périmètre plus large :** pour un modèle généraliste, il faut mesurer ses performances sur les tâches connues, mais aussi découvrir ses nouvelles capacités et ses limites.

Le chapitre souligne que les investissements et les outils consacrés à l’évaluation restent en retrait par rapport à ceux dédiés aux modèles, à l’entraînement et à l’orchestration. Se contenter de quelques prompts et d’une inspection visuelle (« vibe check ») peut aider au démarrage, mais ne permet pas une amélioration fiable et continue.

L’évaluation doit être pensée à l’échelle du système complet. Il faut d’abord identifier les modes de défaillance possibles, puis concevoir les évaluations qui les révèlent. Cela peut nécessiter de modifier le système afin de rendre ses erreurs observables.

## 2. Les métriques de modélisation du langage

Ces métriques mesurent la capacité d’un modèle de langage à prédire le prochain token. Elles donnent une indication sur la qualité du modèle de langage sous-jacent et peuvent servir de proxy pour certaines performances aval, sans les expliquer complètement.

### Entropie

L’**entropie** mesure la quantité moyenne d’information portée par un token. Plus elle est élevée, moins le prochain token est prévisible et plus il faut de bits pour le représenter.

### Cross-entropy

La **cross-entropy** mesure la difficulté qu’a un modèle à prédire les tokens d’un jeu de données. Elle dépend :
- de l’entropie intrinsèque des données ;
- de l’écart entre la distribution réelle des données \(P\) et la distribution apprise par le modèle \(Q\).

Cet écart peut être exprimé par la divergence de Kullback–Leibler (KL). Si le modèle apprend parfaitement la distribution des données, la divergence KL est nulle et la cross-entropy rejoint l’entropie des données. L’objectif de l’entraînement est de minimiser cette cross-entropy.

### BPC et BPB

Les bits-per-character (**BPC**) et bits-per-byte (**BPB**) expriment la quantité d’information nécessaire pour représenter un caractère ou un octet. Ils permettent notamment de comparer des modèles dont les tokenizers sont différents, contrairement aux bits par token qui ne sont pas directement comparables. Le BPB tient compte des différences d’encodage des caractères.

La cross-entropy peut ainsi être interprétée comme une mesure de l’efficacité avec laquelle un modèle représente ou compresse un texte.

### Perplexité

La **perplexité (PPL)** est l’exponentielle de la cross-entropy. Elle représente l’incertitude du modèle lorsqu’il prédit le prochain token : plus elle est faible, plus le modèle prédit facilement les données évaluées.

Sa valeur dépend fortement du jeu de données et du protocole :
- les données structurées, comme le HTML, sont généralement plus prévisibles et donnent une perplexité plus faible ;
- un vocabulaire plus large tend à augmenter la perplexité ;
- un contexte plus long tend à la diminuer, car le modèle dispose de davantage d’informations.

**Usages de la perplexité :**
- suivre et comparer la capacité prédictive d’un modèle sur un même jeu de données ;
- détecter une possible contamination d’un benchmark par les données d’entraînement : une perplexité anormalement faible peut indiquer que le modèle a déjà vu ces données ;
- contribuer à la déduplication des données ;
- repérer des textes atypiques ou difficilement prévisibles.

**Limites importantes :** la perplexité n’est pas toujours un bon indicateur des performances après post-entraînement (SFT, RLHF), car un modèle peut mieux suivre des instructions tout en prédisant moins bien les prochains tokens. La quantification peut également modifier cette métrique de façon inattendue. Les comparaisons ne sont pertinentes que si les données et les conditions de calcul sont comparables. Son calcul exige en outre l’accès aux probabilités ou log-probabilités des tokens, que certains fournisseurs ne rendent pas disponibles.

## 3. Évaluation exacte

Une évaluation est dite **exacte** lorsque le jugement ne laisse pas de place à l’ambiguïté. Le chapitre distingue deux approches : la correction fonctionnelle et la comparaison à des références au moyen de mesures de similarité.

### 3.1 Correction fonctionnelle

La correction fonctionnelle vérifie si le système réalise effectivement la fonction attendue. C’est la mesure la plus directement liée à l’objectif de l’application.

Exemples :
- vérifier qu’un code généré compile et produit les résultats attendus ;
- vérifier qu’un agent réussit réellement à effectuer une réservation ;
- mesurer le score obtenu par un bot dans un jeu ;
- mesurer une quantité objective, comme l’énergie économisée par une planification.

Pour la génération de code, les tests automatisés constituent un moyen naturel de vérifier la correction. Des benchmarks comme **HumanEval** et **MBPP** utilisent des jeux de tests. Dans la métrique **pass@k**, le modèle génère \(k\) solutions pour chaque problème ; un problème est considéré comme résolu si au moins une solution passe tous les tests. Augmenter \(k\) augmente généralement les chances de réussite, ce qui doit être pris en compte lors des comparaisons.

Cette méthode est particulièrement pertinente lorsque le résultat attendu peut être vérifié par exécution ou par une mesure objective. Elle est cependant difficile à automatiser pour de nombreuses tâches réelles.

### 3.2 Similarité avec des réponses de référence

Lorsque la correction fonctionnelle n’est pas directement mesurable, on peut comparer la réponse générée à une ou plusieurs réponses de référence (*ground truths* ou *canonical responses*).

Les références sont souvent produites par des humains, ce qui peut être coûteux et lent. L’IA peut aider à les générer, avec une éventuelle revue humaine.

Quatre approches sont présentées :

1. **Jugement humain ou IA :** un évaluateur décide si les réponses sont équivalentes ou de qualité comparable.
2. **Exact match :** la sortie doit correspondre exactement à l’une des références. Adapté aux réponses courtes et univoques, mais trop strict pour les tâches ouvertes. Une réponse correcte formulée autrement peut être rejetée.
3. **Similarité lexicale :** mesure le chevauchement de mots ou de séquences de mots (*n-grams*), ou la distance d’édition. Exemples de métriques : BLEU, ROUGE, METEOR++, TER et CIDEr. Cette méthode mesure surtout la ressemblance de surface, pas la justesse du sens.
4. **Similarité sémantique :** compare le sens représenté par des vecteurs (*embeddings*), par exemple avec la similarité cosinus. BERTScore et MoverScore sont des exemples de métriques associées.

**Limites des méthodes fondées sur des références :**
- une référence incomplète peut pénaliser une réponse pourtant correcte ;
- les références peuvent elles-mêmes contenir des erreurs ;
- une forte similarité lexicale ne garantit pas la correction ;
- la similarité sémantique dépend de la qualité du modèle d’embedding et peut nécessiter des ressources de calcul.

### 3.3 Embeddings et similarité sémantique

Un **embedding** est un vecteur numérique destiné à représenter le sens ou les caractéristiques d’une donnée. Des données proches sémantiquement devraient avoir des vecteurs proches, mesurables notamment par la similarité cosinus.

Les embeddings sont utiles au-delà de l’évaluation : recherche, classement, clustering, recommandation, détection d’anomalies, déduplication et systèmes RAG. Leur qualité peut être évaluée selon la proximité sémantique qu’ils préservent ou leur utilité sur des tâches concrètes. Le benchmark **MTEB** évalue des modèles d’embedding sur plusieurs tâches.

Le chapitre aborde aussi les embeddings multimodaux. **CLIP**, par exemple, apprend un espace commun dans lequel les représentations d’une image et de son texte associé sont proches. Cela rend possible la recherche d’images à partir d’une requête textuelle. D’autres travaux visent des espaces communs couvrant plusieurs modalités, comme le texte, l’image, l’audio ou les données 3D.

## 4. L’IA comme juge (*AI as a Judge / LLM as a Judge*)

Un **juge IA** est un modèle utilisé pour évaluer la réponse produite par un autre modèle. Il peut juger une réponse seule, la comparer à une référence ou comparer deux réponses entre elles.

### Pourquoi utiliser un juge IA ?

- Il est plus rapide et généralement moins coûteux qu’une annotation humaine.
- Il peut fonctionner sans référence, notamment en production.
- Il peut évaluer des critères variés : pertinence, exactitude, cohérence, toxicité, fidélité au contexte ou hallucinations.
- Il peut fournir une justification, ce qui facilite l’audit des décisions.

Certaines études rapportées dans le chapitre montrent une forte corrélation entre certains juges IA et les évaluateurs humains. Cela ne signifie toutefois pas que tous les juges sont fiables ni que leurs scores sont interchangeables.

### Concevoir le prompt du juge

Le prompt doit préciser :
- **la tâche** à réaliser ;
- **les critères** à appliquer, définis sans ambiguïté ;
- **le système de notation** : classes (bon/mauvais), échelle discrète (par exemple 1 à 5) ou score continu.

Le chapitre indique que les modèles sont généralement plus à l’aise avec une classification qu’avec des valeurs numériques. Les échelles discrètes courtes, souvent de 1 à 5, semblent préférables aux scores continus. Ajouter des exemples illustrant chaque niveau de notation peut améliorer les résultats.

Un juge IA n’est pas seulement un modèle : c’est un ensemble constitué du modèle, du prompt et des paramètres d’échantillonnage. Changer l’un de ces éléments change le juge.

### Limites des juges IA

- **Incohérence :** un même juge peut donner des notes différentes selon le prompt ou d’une exécution à l’autre. Des exemples dans le prompt peuvent améliorer la cohérence, mais ne garantissent pas l’exactitude et augmentent les coûts.
- **Critères non standardisés :** des outils différents peuvent implémenter un même critère, comme la *faithfulness*, avec des consignes et des échelles différentes. Leurs scores ne sont donc pas directement comparables.
- **Dérive du juge :** si le modèle ou le prompt du juge change, une variation du score ne signifie pas nécessairement que l’application évaluée s’est améliorée. Il faut versionner et contrôler le juge.
- **Coût et latence :** évaluer chaque réponse avec un modèle puissant ajoute des appels API, des coûts et éventuellement du délai avant affichage à l’utilisateur. Le *spot-checking* (évaluer un échantillon) réduit les coûts, au prix d’une couverture moindre.
- **Biais :** biais en faveur de ses propres réponses (*self-bias*), préférence pour la première réponse (*position bias*) et préférence pour les réponses longues (*verbosity bias*).
- **Confidentialité et propriété intellectuelle :** l’usage d’un juge propriétaire peut impliquer l’envoi de données à un fournisseur externe, avec des questions sur leur traitement et la sécurité commerciale.

Le chapitre recommande de ne pas faire confiance à un juge dont le modèle et le prompt ne sont pas connus. Les juges IA doivent être complétés par des évaluations exactes et/ou humaines.

### Quel modèle choisir comme juge ?

Le juge peut être plus puissant, moins puissant ou équivalent au modèle évalué :
- un **juge plus puissant** peut mieux évaluer, mais il coûte davantage et peut être lent ;
- un **juge moins puissant** peut être économique et rapide, mais sa capacité à évaluer des modèles plus forts doit être vérifiée ;
- l’**auto-évaluation** peut servir de contrôle de cohérence ou inciter le modèle à corriger sa réponse, mais elle est exposée au biais d’auto-préférence.

Le chapitre met en avant les juges spécialisés :
- **Reward model :** attribue un score à un couple (prompt, réponse) ;
- **Reference-based judge :** évalue une réponse par rapport à une ou plusieurs références ;
- **Preference model :** prédit laquelle de deux réponses sera préférée par les utilisateurs.

Des juges spécialisés, plus petits et entraînés sur des critères précis, peuvent être plus fiables qu’un juge généraliste pour certaines tâches.

## 5. Classement des modèles par évaluation comparative

Deux stratégies permettent de classer des modèles :

- **Évaluation pointwise :** chaque modèle est évalué indépendamment, puis classé selon son score.
- **Évaluation comparative :** deux modèles répondent à la même requête et un évaluateur choisit la meilleure réponse, avec éventuellement la possibilité d’un match nul.

Pour les qualités subjectives, comparer deux réponses est souvent plus facile que leur attribuer chacune une note absolue. Cette approche est utilisée notamment par **Chatbot Arena**.

Il faut toutefois distinguer **préférence** et **correction**. Un vote de préférence est pertinent si l’évaluateur connaît suffisamment le sujet. Il ne faut pas demander à un utilisateur de choisir entre deux réponses factuelles s’il ne sait pas laquelle est vraie : cela peut produire un signal erroné et entraîner un mauvais alignement du modèle. L’évaluation comparative n’est pas non plus un A/B test : en A/B testing, l’utilisateur voit une variante à la fois ; en comparaison, il voit plusieurs réponses simultanément.

### Calcul du classement

Chaque duel est un *match*. Le taux de victoire d’un modèle contre un autre correspond à la proportion de duels qu’il remporte. Des algorithmes de classement comme **Elo**, **Bradley–Terry** et **TrueSkill** transforment ces résultats en scores et en classement.

Le classement doit être compris comme une prédiction des résultats de futurs duels, et non comme une vérité absolue. Il est jugé à sa capacité à prédire les préférences lors de nouvelles comparaisons.

### Difficultés de l’évaluation comparative

1. **Passage à l’échelle :** le nombre de paires à comparer augmente de manière quadratique avec le nombre de modèles. Des algorithmes de sélection plus efficaces peuvent privilégier les duels qui réduisent le plus l’incertitude.
2. **Transitivité incertaine :** les algorithmes supposent souvent que si A est préféré à B et B à C, alors A est préféré à C. Cette hypothèse peut ne pas tenir, notamment parce que les préférences humaines et les évaluateurs varient selon les prompts.
3. **Nouveaux modèles et modèles privés :** l’ajout d’un modèle impose de le comparer aux modèles existants et peut modifier tout le classement. Les modèles privés nécessitent souvent de collecter ses propres comparaisons.
4. **Manque de standardisation et contrôle qualité :** le crowdsourcing permet de recueillir beaucoup de préférences diverses, mais les prompts peuvent être peu représentatifs, les évaluateurs peuvent négliger les erreurs factuelles ou privilégier des réponses toxiques ou simplement plus agréables.
5. **Bruit dans les votes :** les utilisateurs peuvent ne pas lire les deux réponses ou ne pas être compétents pour les départager. Des évaluateurs entraînés améliorent le contrôle, mais coûtent plus cher.

### Performance relative et performance absolue

Savoir que B gagne contre A ne dit pas si B est suffisamment bon pour l’application : A peut être mauvais, les deux peuvent être mauvais ou les deux peuvent être bons. Un taux de victoire ne se convertit pas directement en taux de résolution métier.

Le choix d’un modèle doit donc intégrer d’autres mesures : réussite réelle sur les tâches, coûts, latence et contraintes de l’application. La comparaison est utile pour distinguer des modèles, mais elle ne remplace pas l’évaluation absolue.

### Intérêt futur

L’évaluation comparative devrait rester utile parce qu’il est souvent plus facile pour un humain de préférer une réponse à une autre que de noter précisément une réponse très avancée. Elle capture directement la préférence humaine, se sature moins facilement que les benchmarks fixes et peut être relativement difficile à manipuler. Elle complète les benchmarks en évaluation hors ligne et peut compléter l’A/B testing en production.

## 6. Synthèse et implications pratiques

Le chapitre défend une approche **systématique, multi-méthodes et adaptée aux risques** :

- Commencer par identifier les défaillances possibles du système et les critères qui comptent réellement pour l’application.
- Utiliser la correction fonctionnelle dès qu’un résultat peut être testé objectivement.
- Utiliser exact match et similarités lexicales ou sémantiques lorsque des références sont pertinentes, en connaissant leurs limites.
- Employer les juges IA pour les critères subjectifs ou les situations sans référence, mais documenter et versionner leur modèle, leur prompt et leurs paramètres.
- Compléter les évaluations automatiques par des revues humaines, notamment pour les domaines spécialisés et les cas à risque.
- Utiliser l’évaluation comparative pour mesurer des préférences et départager des modèles, sans la confondre avec la correction factuelle ou la performance métier absolue.
- Suivre conjointement la qualité, les coûts, la latence et les risques.

**Message clé :** une métrique isolée ou un classement public ne prouve pas qu’un modèle convient à un cas d’usage. Une évaluation fiable doit être liée aux objectifs et aux risques du système réel, reproductible dans le temps et suffisamment diversifiée pour détecter les différents types d’échec.

---
*Résumé fondé sur le chapitre 3, « Evaluation Methodology ». Les exemples et noms de métriques sont conservés selon le chapitre ; les résultats et recommandations ne sont pas complétés par des sources externes.*
