# Chapitre 7 — Le Finetuning

*Résumé didactique*

---

## 🧭 Avant de commencer : de quoi parle ce chapitre ?

Les chapitres 5 et 6 adaptaient un modèle **par son entrée** : instructions, contexte, outils.

Le finetuning adapte le modèle **de l'intérieur**, en **modifiant ses poids**.

> 📖 **Définition**
> Le finetuning consiste à adapter un modèle à une tâche précise en **poursuivant l'entraînement** de tout ou partie du modèle.

**À quoi sert-il ?**
- améliorer des **compétences métier** (code, questions médicales…) ;
- renforcer la **sécurité** ;
- et surtout, le plus souvent, améliorer le **respect des instructions**, en particulier des **styles et formats de sortie**.

**Le problème principal**

> ⚠️ Le finetuning demande **beaucoup de mémoire**. Pour les modèles actuels, un finetuning naïf dépasse souvent la mémoire **d'un seul GPU**.
> 👉 La plupart des techniques présentées ici cherchent à **réduire cette mémoire**.

**Plan du chapitre**

| Partie | Question |
|---|---|
| 1. Vue d'ensemble | Qu'est-ce que le finetuning ? |
| 2. Quand finetuner ? | Faut-il le faire ? Finetuning ou RAG ? |
| 3. Le goulot mémoire | Pourquoi est-ce si gourmand ? |
| 4. Les techniques | PEFT, LoRA, QLoRA |
| 5. La fusion de modèles | Combiner plusieurs modèles en un seul |
| 6. Les tactiques | Choix pratiques et hyperparamètres |

> 💬 L'auteure prévient : c'est le chapitre le plus technique du livre. **N'hésitez pas à sauter** les passages trop détaillés pour votre usage.

---

# Partie 1 — Vue d'ensemble

## 1.1 Le finetuning, une forme d'apprentissage par transfert

On part d'un **modèle de base** qui a **une partie** des capacités voulues, et on l'amène au niveau requis pour **votre tâche**.

C'est de l'**apprentissage par transfert** (*transfer learning*), une idée de 1976 : réutiliser ce qu'on a appris sur une tâche pour apprendre plus vite une tâche voisine.

> 🎹 **Analogie** : savoir jouer du piano aide à apprendre un autre instrument.

> 🌍 **Un premier grand succès** : le système de traduction de Google (2016) traduisait directement du **portugais vers l'espagnol**… sans un seul exemple portugais-espagnol dans ses données. Il avait transféré ce qu'il savait du portugais-anglais et de l'anglais-espagnol.

### Pourquoi c'est si utile pour les LLM

```
 Pré-entraînement                     Finetuning
 (compléter du texte)      ──▶       (tâche spécialisée)
 données ABONDANTES                   données RARES
                                      ex. questions juridiques, text-to-SQL
```

Le transfert améliore l'**efficacité en échantillons** (*sample efficiency*) : le modèle apprend avec **moins d'exemples**.

> 🧮 Entraîner un modèle juridique de zéro : **des millions** d'exemples.
> Finetuner un bon modèle de base : parfois **quelques centaines**.

> 💡 **Une façon de voir les choses** (InstructGPT, OpenAI, 2022) : le finetuning **débloque** des capacités que le modèle a déjà, mais que le prompting seul ne permet pas d'atteindre.

> 📝 Le finetuning n'est pas la seule forme de transfert. Il existe aussi le **transfert par features** : un modèle extrait des embeddings qu'un autre modèle utilise. C'est très courant en vision par ordinateur (features ImageNet).

---

## 1.2 Les différentes formes de finetuning

> 💡 Tout entraînement qui vient **après le pré-entraînement** est du finetuning. Il prend donc de nombreuses formes.

| Type | Données | Exemple |
|---|---|---|
| **Pré-entraînement continu** (auto-supervisé) | Texte brut, **bon marché**, lié à la tâche | Documents juridiques bruts avant les paires question/réponse |
| **Finetuning supervisé (SFT)** | Paires (instruction, réponse), **coûteuses** | Résumés de livres, classification |
| **Finetuning par préférence** | (instruction, réponse gagnante, réponse perdante) | Aligner sur les préférences humaines (RL) |
| **Finetuning par remplissage** (*infilling*) | Textes à trous | Édition de texte, débogage de code |
| **Finetuning de contexte long** | Longues séquences | Code Llama : de 4 096 à 16 384 tokens |

> ⚠️ Le finetuning de contexte long est **plus difficile** : il faut modifier l'architecture (embeddings positionnels), et le modèle peut **se dégrader sur les textes courts**.

**Qui finetune ?**
- **Les créateurs de modèles** : ils post-entraînent avant la sortie, parfois en plusieurs versions.
- **Les développeurs d'applications** : ils partent le plus souvent d'un modèle **déjà post-entraîné**.

> ✅ Plus le modèle de départ est **affiné** et **proche de votre tâche**, moins vous aurez de travail.

---

# Partie 2 — Quand finetuner ?

> 🎯 **Le message central**
> Le finetuning demande bien plus de ressources que le prompting : **données**, **matériel** et **compétences en ML**. On le tente donc **après** avoir sérieusement exploré le prompting.
> Mais les deux ne s'excluent pas : en pratique, on combine souvent les deux.

## 2.1 ✅ Les bonnes raisons de finetuner

**① Améliorer la qualité**, en général ou sur une tâche précise.
Cas typique : les **sorties structurées** (JSON, YAML).

**② Votre tâche est mal couverte par le modèle.**
> 🗄️ Un modèle bon en SQL standard peut échouer sur un **dialecte SQL rare**, ou sur des requêtes **propres à un client**. Le finetuner sur ces données aide.

**③ Réduire les biais.**
> 👩‍💼 Un modèle qui donne toujours des noms masculins aux PDG peut être corrigé avec un jeu de données comportant beaucoup de PDG femmes.
> Finetuner sur des textes écrits par des femmes réduit les biais de genre, et sur des textes d'auteurs africains, les biais raciaux (Garimella et al., 2022).

**④ Rendre un petit modèle aussi bon qu'un gros.**
On finetune bien plus souvent de **petits modèles** : moins de mémoire, moins chers et plus rapides en production.

> 🏆 **Grammarly** : des modèles Flan-T5 finetunés ont battu une variante de GPT-3 spécialisée en édition de texte, en étant **60 fois plus petits**, avec seulement **82 000** paires d'entraînement.

> 📝 La **distillation** consiste à entraîner un petit modèle à imiter un gros, à partir de données générées par le gros (voir chapitre 8).

**⑤ L'open source rend la chose viable.** Aujourd'hui, on trouve des modèles open source de qualité, de toutes tailles et dans tous les domaines.

---

## 2.2 ❌ Les bonnes raisons de NE PAS finetuner

> 💡 Beaucoup des gains du finetuning s'obtiennent **aussi** avec de bons prompts, un bon contexte et des techniques de sortie structurée.

**① On gagne sur une tâche, on perd sur les autres.**

> 🛒 Un modèle gère trois types de requêtes : recommandations ✅, avis clients ✅, modification de commande ❌.
> On le finetune sur la modification de commande, qui s'améliore… mais les deux autres **se dégradent**.
>
> **Solutions** : finetuner sur **toutes** les tâches, utiliser **un modèle par tâche**, ou **fusionner** les modèles (voir partie 5).

**② L'investissement initial est lourd.**
- **Des données** : annoter coûte cher et prend du temps, surtout quand il faut des experts métier.
- **Des compétences** : choix du modèle de base, optimiseur, taux d'apprentissage, sur- et sous-apprentissage, suivi de l'entraînement…
- **Le déploiement** : héberger soi-même ou passer par une API ? L'optimisation de l'inférence n'a rien de trivial (chapitre 9).

**③ La maintenance ne s'arrête jamais.**
De nouveaux modèles de base sortent **plus vite** que vous n'améliorez le vôtre.

> 🤔 Si un nouveau modèle fait mieux que votre modèle finetuné, à partir de quel écart changez-vous ? Et s'il ne fait pas encore mieux, mais pourrait après finetuning ?

### 🧪 L'histoire que l'auteure entend souvent

> Quelqu'un affirme que le prompting **ne marche pas** et exige un finetuning.
> En regardant de plus près : des expériences de prompt **minimales et peu méthodiques**, des instructions floues, des exemples non représentatifs, des métriques mal définies.
> Une fois le processus de prompting corrigé… **le prompting suffisait**.

> ✅ **Règle** : commencez **toujours** par le prompting (chapitre 5). N'allez plus loin que s'il s'avère **réellement** insuffisant.

### 🏦 Le cas BloombergGPT

> **Mars 2023** : Bloomberg lance **BloombergGPT**, un modèle financier de 50 milliards de paramètres. Coût de calcul estimé : **1,3 à 2,6 millions de dollars**, sans compter les données.
>
> **Le même mois**, OpenAI sort GPT-4, qui le **dépasse nettement** sur les benchmarks financiers, en zero-shot :
>
> | Modèle | FiQA (F1) | ConvFinQA (précision) |
> |---|---|---|
> | GPT-4 (zero-shot) | **87,15** | **76,48** |
> | BloombergGPT | 75,07 | 43,41 |

> ⚠️ **Leçon** : méfiez-vous de l'argument « les modèles généralistes sont mauvais sur mon domaine ». En progressant, ils deviennent **aussi** meilleurs sur les domaines spécialisés.
> (Nuance : BloombergGPT fonctionne peut-être très bien pour les usages internes de Bloomberg, et l'équipe y a acquis une expérience précieuse.)

### 💰 Un avantage du finetuning qui a perdu de son intérêt

Avant le **cache de prompt**, le finetuning permettait de raccourcir les prompts : au lieu de répéter les exemples à chaque requête, on les « apprenait » au modèle.

Avec le cache de prompt (chapitre 9), l'argument pèse moins. Mais le nombre d'exemples dans un prompt reste **limité par la taille du contexte**, alors que le finetuning n'a **pas de limite**.

---

## 2.3 🥊 Finetuning ou RAG ?

C'est **la** question que l'auteure entend le plus souvent. Pour y répondre, il faut regarder **pourquoi le modèle échoue**.

### Le diagnostic

| Type d'échec | Symptômes | Remède |
|---|---|---|
| 📚 **Lié à l'information** | Réponses fausses ou **obsolètes** ; le modèle n'a pas l'info (données privées) ou elle est trop ancienne | **RAG** |
| 🎭 **Lié au comportement** | Réponses exactes mais **hors sujet**, **mauvais format**, code qui ne compile pas | **Finetuning** |

> 🎤 **Exemple d'échec lié à l'information** : *« Combien d'albums studio a sorti Taylor Swift ? »* Le modèle répond 10 au lieu de 11, parce que sa date de coupure est antérieure au dernier album.

> 📋 **Exemple d'échec lié au comportement** : des spécifications techniques justes, mais **sans le niveau de détail** dont vos équipes ont besoin.

> 🧩 **Le parsing sémantique** (langage naturel → format structuré) relève souvent du finetuning, surtout pour des syntaxes **rares** (le DSL d'un outil peu connu, une syntaxe complexe).

### 🔑 La formule à retenir

> ## **Le finetuning, c'est pour la FORME. Le RAG, c'est pour les FAITS.**

- **Le RAG** apporte des connaissances externes et **réduit les hallucinations**.
- **Le finetuning** apprend au modèle des **syntaxes et des styles**. Avec des données de mauvaise qualité, il peut même **aggraver** les hallucinations.

### Ce que disent les chiffres (Ovadia et al., 2024)

Sur des questions d'actualité :

| | Base | Base + RAG | Finetuné | Finetuné + RAG |
|---|---|---|---|---|
| Mistral-7B | 0,481 | **0,875** | 0,504–0,588 | 0,810–0,830 |
| Orca 2-7B | 0,456 | **0,876** | 0,511–0,566 | 0,820–0,826 |

> 📊 **Constats** :
> - le RAG bat le finetuning ;
> - **RAG + modèle de base** bat même **RAG + modèle finetuné** : le finetuning a dégradé d'autres capacités ;
> - sur MMLU, ajouter du RAG à un modèle finetuné n'aide que **43 % du temps**.

### Et si le modèle a les deux types de problèmes ?

> ✅ **Commencez par le RAG** : c'est plus simple (pas de données d'entraînement à préparer, pas de modèle à héberger).
> Et commencez par un RAG **simple** (BM25) avant de passer aux bases vectorielles.

---

## 2.4 🗺️ Le parcours type

> ⚠️ **Avant toute chose** : définissez vos critères et votre pipeline d'évaluation (chapitre 4). Ils vous servent **à chaque étape**.

```
 ① Prompting seul (bonnes pratiques, prompts versionnés)
          │
          ▼
 ② Ajouter des exemples au prompt (1 à 50 selon les cas)
          │
          ▼
 ③ Le modèle manque d'information ? → RAG simple (BM25)
          │
          ▼
 ④ Selon les échecs restants :
     ├── encore des problèmes d'INFORMATION → RAG avancé (embeddings, hybride)
     └── problèmes de COMPORTEMENT          → FINETUNING
          │
          ▼
 ⑤ Combiner RAG + finetuning pour aller plus loin
```

> 💡 **Où se situe la complexité ?**
> - Un RAG avancé complexifie l'**inférence** (plus de composants dans le pipeline).
> - Le finetuning complexifie le **développement du modèle**, mais l'inférence ne change pas.

---

# Partie 3 — Le goulot d'étranglement de la mémoire

> 💬 Partie technique. Si vous la sautez, voici l'essentiel :

> 🎯 **Ce qu'il faut retenir**
> 1. La mémoire est un **goulot** pour l'inférence et plus encore pour l'**entraînement**.
> 2. Trois facteurs déterminent la mémoire du finetuning : le **nombre de paramètres**, le **nombre de paramètres entraînables** et le **format numérique**.
> 3. Moins de paramètres entraînables = moins de mémoire. C'est la motivation du **PEFT**.
> 4. La **quantification** (moins de bits par valeur) réduit la mémoire simplement et efficacement.
> 5. L'**inférence** se fait avec le moins de bits possible (16, 8, voire 4).
> 6. L'**entraînement** est plus sensible à la précision, d'où l'usage de la **précision mixte**.

---

## 3.1 Rétropropagation et paramètres entraînables

| Phase | Paramètres mis à jour |
|---|---|
| Pré-entraînement | **Tous** |
| Inférence | **Aucun** |
| Finetuning | **Certains ou tous** (les autres sont « gelés ») |

### Comment un réseau apprend : la rétropropagation

Chaque étape d'entraînement comporte **deux passes** :

```
  ➡️ PASSE AVANT     : entrée ──▶ calcul ──▶ sortie
  ⬅️ PASSE ARRIÈRE   : mise à jour des poids à partir de l'erreur
```

**La passe arrière en 3 temps :**
1. **Comparer** la sortie au résultat attendu. L'écart s'appelle la **perte** (*loss*).
2. **Calculer** la contribution de chaque paramètre à l'erreur : c'est le **gradient** (un par paramètre entraînable).
3. **Ajuster** chaque paramètre selon son gradient. C'est le rôle de l'**optimiseur** (SGD, **Adam** : de loin le plus utilisé pour les transformers).

> 💡 **Pourquoi l'entraînement coûte plus de mémoire** : chaque paramètre entraînable traîne avec lui son **gradient** et ses **états d'optimiseur**. Plus il y a de paramètres entraînables, plus il faut de mémoire.

> 📝 L'inférence n'exécute que la passe avant. L'entraînement exécute les deux.

---

## 3.2 Le calcul de la mémoire (règles de calcul rapide)

### 🔍 Pour l'inférence

Notons **N** le nombre de paramètres et **M** la mémoire par paramètre.

```
Poids du modèle        = N × M
+ activations et cache clé-valeur ≈ 20 % des poids
───────────────────────────────────
Mémoire d'inférence    ≈ N × M × 1,2
```

> 🧮 **Exemple** : modèle de 13 milliards de paramètres, 2 octets par paramètre
> - poids : 13 Md × 2 = **26 Go**
> - total : 26 × 1,2 = **31,2 Go**

> 😱 Un modèle de **70 Md** en 2 octets demande **140 Go** rien que pour ses poids.

### 🏋️ Pour l'entraînement

```
Mémoire d'entraînement = poids + activations + gradients + états de l'optimiseur
```

**Par paramètre entraînable**, il faut 1 gradient plus des états d'optimiseur :

| Optimiseur | États par paramètre | Valeurs au total |
|---|---|---|
| SGD simple | 0 | 1 |
| Momentum | 1 | 2 |
| **Adam** | 2 | **3** |

> 🧮 **Exemple avec Adam, 2 octets par valeur** :
> - **13 Md** de paramètres entraînables : 13 Md × 3 × 2 = **78 Go**
> - **1 Md** de paramètres entraînables : 1 Md × 3 × 2 = **6 Go**
>
> 👉 D'où l'intérêt de **réduire le nombre de paramètres entraînables**.

> ⚠️ **Attention aux activations** : stockées pour le calcul des gradients, elles peuvent peser **bien plus** que les poids eux-mêmes.
> 💡 **Solution** : le *gradient checkpointing* (recalcul des activations). On ne les stocke pas, on les **recalcule** quand il le faut. Moins de mémoire, mais un entraînement **plus lent**.

---

## 3.3 Les représentations numériques

Chaque valeur occupe un certain nombre de bits. **Diviser ce nombre par deux, c'est diviser la mémoire des poids par deux.**

### Les formats courants

| Format | Bits | Octets | Remarque |
|---|---|---|---|
| FP64 | 64 | 8 | Double précision, rare en réseaux de neurones |
| **FP32** | 32 | 4 | Simple précision, le standard historique |
| **FP16** | 16 | 2 | Demi-précision |
| **BF16** | 16 | 2 | Conçu par Google (TPU) |
| TF32 | 19 (!) | — | Conçu par NVIDIA (GPU) |
| INT8 / INT4 | 8 / 4 | 1 / 0,5 | Entiers, de plus en plus utilisés |

### Plage ou précision : le compromis

Dans un format flottant, les bits se répartissent en :
- 1 bit de **signe** ;
- des bits de **plage** (*range*) : quelles valeurs on peut représenter ;
- des bits de **précision** : avec quelle finesse.

> 🔬 **FP16 vs BF16** : même nombre de bits, répartition différente.
>
> | Valeur FP32 | FP16 | BF16 |
> |---|---|---|
> | 1234,56789 | 1235,0 (écart 0,035 %) | 1232,0 (écart 0,208 %) |
> | 123456,789 | **INF** ❌ (hors plage) | 123392,0 ✅ |
>
> 👉 **BF16** a **plus de plage** mais **moins de précision** que FP16.

> ⚠️ **Piège réel** : Llama 2 était publié en **BF16**. Beaucoup d'équipes l'ont chargé en **FP16**… et ont trouvé le modèle bien moins bon qu'annoncé.
> ✅ **Chargez toujours un modèle dans le format prévu.**

---

## 3.4 La quantification

> 📖 **Définition**
> **Quantifier**, c'est réduire la précision : passer à un format avec **moins de bits**.
> Un modèle de 10 Md de paramètres passe de **40 Go** (32 bits) à **20 Go** (16 bits).

✅ Simple, peu coûteux, très efficace, et ça marche quelles que soient la tâche et l'architecture.

> 📝 Au sens strict, la quantification désigne le passage vers des **entiers**. En pratique, le mot désigne toute réduction de précision.

**Deux questions à se poser :**
- **Quoi quantifier ?** Surtout les **poids** (impact plus stable que pour les activations).
- **Quand ?** Pendant l'entraînement, ou **après** (PTQ, *Post-Training Quantization*, de loin la plus courante).

### 🔍 Quantification pour l'inférence

C'est **devenu la norme** : on entraîne en haute précision, puis on réduit pour servir le modèle.

- **LLM.int8()** (8 bits) et **QLoRA** (4 bits) : travaux de Dettmers et al.
- **Apple** : un mélange de 2 et 4 bits, soit **3,5 bits par poids** en moyenne, pour faire tourner des modèles sur l'appareil.
- **NVIDIA Blackwell** : inférence en flottants 4 bits.
- Sous 8 bits : minifloats (FP8, FP4) ou, plus souvent, entiers (INT8, INT4).

> 🤯 **Jusqu'où peut-on aller ?** **BitNet b1.58** (Microsoft, 2024) utilise **1,58 bit par paramètre** et rivalise avec Llama 2 en 16 bits jusqu'à 3,9 Md de paramètres.

**Les bénéfices** :
- moins de mémoire ;
- des **lots plus grands** (plus d'entrées traitées en parallèle) ;
- des calculs **plus rapides** (additionner 16 bits va plus vite que 32 bits), sauf si la conversion de format coûte trop cher.

**Le risque** : chaque conversion modifie légèrement les valeurs. Beaucoup de petits écarts peuvent finir par **dégrader** le modèle, et une valeur hors plage devient **infinie**.

> 💡 PyTorch, TensorFlow et Hugging Face proposent la PTQ **en quelques lignes**. Certains appareils (TF Lite, PyTorch Mobile) n'acceptent que des modèles quantifiés.

### 🏋️ Quantification pendant l'entraînement

Deux objectifs :
1. obtenir un modèle qui **reste bon en basse précision** ;
2. **réduire le coût et la durée** de l'entraînement.

| Technique | Principe | Objectif 1 | Objectif 2 |
|---|---|---|---|
| **QAT** (*Quantization-Aware Training*) | **Simuler** la basse précision pendant l'entraînement | ✅ | ❌ (peut même rallonger l'entraînement) |
| **Entraînement en basse précision** | Calculer **réellement** en basse précision | ✅ | ✅ |

> 🏆 **Character.AI** entraîne ses modèles **entièrement en INT8**.
> ⚠️ C'est difficile : la rétropropagation est **sensible** aux petites erreurs d'arrondi, qui s'accumulent.

**La précision mixte** (le plus courant) :
- une copie des poids est gardée en **haute précision** ;
- gradients et activations sont en **basse précision** ;
- on peut aussi laisser les parties sensibles en haute précision (ex. LLM-QAT : poids en 4 bits, embeddings en 16 bits) ;
- l'**AMP** (*Automatic Mixed Precision*) automatise le choix.

> 💡 **Scénario courant** : le pré-entraînement est fait en haute précision par une organisation bien dotée, puis le finetuning en basse précision par des développeurs aux moyens plus modestes.

---

# Partie 4 — Les techniques de finetuning

## 4.1 Du finetuning complet au PEFT

### Le finetuning complet (*full finetuning*)

On met à jour **tous** les paramètres. C'est comme un entraînement, sauf qu'on part de **poids déjà entraînés** au lieu de poids aléatoires.

> 🧮 **Modèle de 7 Md en FP16, avec Adam :**
> - poids : 7 Md × 2 = **14 Go**
> - gradients et états d'optimiseur : 7 Md × 3 × 2 = **42 Go**
> - total : **56 Go**, **sans compter les activations** !
>
> 💻 Un GPU grand public, c'est **12 à 24 Go** (48 Go pour le haut de gamme). **Ça ne passe pas.**

> 📝 Autre piste : mieux utiliser la mémoire disponible, par exemple en déchargeant une partie vers le CPU (**DeepSpeed**).

### Le finetuning partiel

On **gèle** une partie des couches et on n'entraîne que les autres (souvent les dernières, plus spécifiques à la tâche).

> ❌ **Problème** : c'est **peu efficace en paramètres**. Avec BERT, il faut mettre à jour environ **25 %** des paramètres pour égaler le finetuning complet.

### 💡 Le PEFT (*Parameter-Efficient FineTuning*)

> 🎯 **L'objectif** : atteindre des performances **proches du finetuning complet** avec **plusieurs ordres de grandeur** de paramètres entraînables en moins.

**L'idée fondatrice** (Houlsby et al., 2019) : **insérer de petits modules** (des *adapters*) dans le modèle, et n'entraîner **que** ces modules.

> 🏆 **Résultat** : à **0,4 %** des performances du finetuning complet avec seulement **3 %** des paramètres entraînables.

| ✅ Avantages | ❌ Inconvénient (des premiers adapters) |
|---|---|
| Peu de mémoire, donc du matériel abordable | Des couches en plus, donc une **inférence plus lente** |
| **Efficace en données** : quelques milliers d'exemples peuvent suffire | |

---

## 4.2 Les deux familles de PEFT

### 🔌 Famille 1 — Les méthodes à adapters (« additives »)

On **ajoute des paramètres** au modèle.

- **LoRA** : de loin la plus populaire (voir plus bas)
- **BitFit**, **IA3** (efficace en multi-tâches, bat parfois LoRA), **LongLoRA** (étend le contexte)

### 🎛️ Famille 2 — Les *soft prompts*

On ajoute des **tokens spéciaux entraînables** à l'entrée.

| Prompt « dur » (classique) | Soft prompt |
|---|---|
| Lisible par un humain (« écris », « un »…) | Vecteurs continus, **illisibles** |
| Statique, non entraînable | **Optimisé** par rétropropagation |

> 💡 C'est un **intermédiaire entre le prompt engineering et le finetuning**.
> Variantes : **prefix-tuning**, **P-Tuning**, **prompt tuning**. Elles diffèrent surtout par **l'endroit où l'on insère** les soft prompts.
> 😅 L'auteure avoue n'avoir jamais rencontré personne capable d'expliquer de tête leurs différences !

### 📊 Qui gagne ?

L'auteure a analysé plus de 1 000 issues du dépôt GitHub `huggingface/peft` : **LoRA domine très largement**. Les soft prompts suscitent un intérêt croissant chez ceux qui veulent plus que le prompting sans investir dans un vrai finetuning.

---

## 4.3 🌟 LoRA (*Low-Rank Adaptation*)

### Le principe

> 🎯 **La différence avec les premiers adapters** : LoRA n'ajoute **aucune latence à l'inférence**, car ses modules peuvent être **fusionnés** dans les couches d'origine.

**Comment ça marche, pour une matrice de poids W (dimension n × m) :**

```
  1. Choisir un rang r (petit)
  2. Créer deux petites matrices :  A (n × r)  et  B (r × m)
  3. Leur produit A×B a la même taille que W
  4. Nouvelle matrice :  W' = W + (α/r) × A×B
  5. Pendant le finetuning : on n'entraîne QUE A et B. W reste gelée.
```

### 💡 La factorisation de rang faible, en clair

> 🧮 Une matrice **9 × 9** contient **81** paramètres.
> On peut l'approcher par le produit d'une matrice **9 × 1** et d'une matrice **1 × 9** : **18** paramètres seulement.
>
> - C'est une **approximation** : on perd un peu d'information.
> - Plus le **rang** est élevé, plus on conserve d'information.

> 🏆 **Sur GPT-3**, LoRA égale ou dépasse le finetuning complet sur plusieurs tâches avec **environ 4,7 millions** de paramètres entraînables, soit **0,0027 %** du total !

### 🤔 Pourquoi est-ce que ça marche ?

C'est une question légitime : s'il faut **beaucoup** de paramètres et de données pour apprendre un comportement, pourquoi en faut-il **si peu** pour le modifier ?

> 💡 **Explication** : les LLM ont beaucoup de paramètres mais une **dimension intrinsèque très faible**.
> Le pré-entraînement **compresse** en quelque sorte le modèle, et **plus un modèle est gros et bien entraîné, plus sa dimension intrinsèque est faible**.
> 👉 **Mieux un modèle est pré-entraîné, plus il est facile à finetuner** avec peu de paramètres et peu de données.

**Alors pourquoi ne pas pré-entraîner directement en rang faible ?**
- Ça marche à petite échelle (SqueezeNet atteint le niveau d'AlexNet avec 50 fois moins de paramètres).
- Des essais récents existent : **ReLoRA** (jusqu'à 1,3 Md), **GaLore** (bons résultats à 1 Md, prometteurs à 7 Md).
- Mais si le pré-entraînement en rang complet est **justement ce qui réduit** la dimension intrinsèque, il reste nécessaire avant de pouvoir passer au rang faible.

### ⚙️ Configurer LoRA

**Question 1 : sur quelles matrices appliquer LoRA ?**

LoRA s'applique surtout aux transformers, sur les **4 matrices d'attention** : requête (**Wq**), clé (**Wk**), valeur (**Wv**) et projection de sortie (**Wo**).

> 🧪 **Expérience sur GPT-3** (budget de 18 M de paramètres entraînables) :
>
> | Matrices | Wq | Wv | Wq + Wv | **Les 4** |
> |---|---|---|---|---|
> | Rang | 8 | 8 | 4 | **2** |
> | WikiSQL | 70,4 | 73,0 | 73,7 | **73,7** |
> | MultiNLI | 91,0 | 91,0 | 91,3 | **91,7** |
>
> 👉 Mieux vaut **plusieurs matrices avec un petit rang** qu'**une seule avec un grand rang**.
> 👉 Si vous ne pouvez en choisir que deux : **requête et valeur**.

> 💡 En pratique, appliquer LoRA aussi aux couches **feedforward** donne souvent de meilleurs résultats (Databricks).

**Question 2 : quel rang choisir ?**

> ✅ Un **petit rang (4 à 64)** suffit généralement.
> 😮 Surprise : **augmenter r n'améliore pas** forcément les résultats, et peut même provoquer du **sur-apprentissage**.
> (Contre-exemple : Raschka a obtenu ses meilleurs résultats avec r = 256.)

**Question 3 : quelle valeur pour α ?**
α règle le **poids** de A×B dans la fusion. Le rapport α/r se situe souvent **entre 1:8 et 8:1**. Il faut expérimenter.

### 🚀 Servir des modèles LoRA

**Deux options :**

| | Option 1 : fusionner avant de servir | Option 2 : garder A, B et W séparés |
|---|---|---|
| Latence | ✅ Aucune latence ajoutée | ❌ Un peu de latence (fusion à la volée) |
| Idéal pour | **Un seul** modèle | **Plusieurs** modèles sur la même base |

> 🧮 **100 clients, 100 modèles LoRA** (matrice 4096 × 4096, rang 8) :
> - **Option 1** : 100 matrices complètes, soit **1,68 milliard** de paramètres.
> - **Option 2** : 1 matrice complète + 100 paires (A, B), soit **23,3 millions** de paramètres.
>
> 👉 **Environ 70 fois moins de stockage**, et on passe d'un client à l'autre en chargeant seulement le petit adapter.

> 📱 **Apple** utilise plusieurs adapters LoRA sur **un même modèle de 3 Md**, un par fonctionnalité de l'iPhone, le tout quantifié et exécuté **sur l'appareil**.

> 🔄 Les adapters LoRA sont **modulaires, partageables et réutilisables** (Hugging Face, AdapterHub).

**Les inconvénients de LoRA :**
- performances un peu **inférieures** au finetuning complet ;
- plus délicat à mettre en œuvre sur les modèles **peu populaires** (il faut connaître l'architecture). Pour les modèles courants, les frameworks (PEFT, Axolotl, unsloth, LitGPT) le gèrent d'emblée.

---

## 4.4 QLoRA : LoRA quantifié

> 💡 **Constat** : un adapter LoRA pèse **très peu** comparé aux poids du modèle.
>
> | Modèle | Poids (16 bits) | Adapter LoRA |
> |---|---|---|
> | Llama 2 (13 Md) | 26 Go | **6,55 Mo** |
> | GPT-3 (175 Md) | 350 Go | **37,7 Mo** |
>
> 👉 Réduire encore LoRA ne sert presque à rien. Il vaut mieux **quantifier le modèle de base**.

**QLoRA** (Dettmers et al., 2023) :
- stocke les poids en **4 bits** (format **NF4**, adapté à la distribution normale des poids pré-entraînés) ;
- les reconvertit en **BF16** pour les calculs ;
- utilise des **optimiseurs paginés** qui basculent vers le CPU quand le GPU sature.

> 🏆 **Résultat** : finetuner un modèle de **65 Md** sur **un seul GPU de 48 Go** !
> Les modèles **Guanaco** (Llama finetuné via QLoRA) : Guanaco 65B était souvent **préféré à ChatGPT** (Elo de 1022 contre 966, mai 2023).

> ⚠️ **Limite** : la quantification NF4 est coûteuse, et l'entraînement peut être **plus lent**.
> Autres variantes : QA-LoRA, ModuLoRA, IR-QLoRA.

---

# Partie 5 — La fusion de modèles (*model merging*)

## 5.1 L'idée

> 📖 Le **finetuning** crée un modèle sur mesure en **modifiant un** modèle.
> La **fusion** crée un modèle sur mesure en **combinant plusieurs** modèles.

> 💡 **Bonus** : sans finetuning supplémentaire, la fusion peut se faire **sans GPU**, ce qui la rend accessible aux développeurs indépendants.

**Ce qu'on y gagne :**
- **de meilleures performances** :
  > 🧩 un modèle répond bien aux premiers 60 % des questions, un autre aux derniers 60 %. Fusionnés, ils pourraient en réussir 80 %.
- **moins de mémoire** : deux modèles pour deux tâches deviennent un seul modèle plus léger (idéal avec des adapters sur une même base).

## 5.2 Les cas d'usage

### 🎯 Le finetuning multi-tâches

| Approche | Principe | Problème |
|---|---|---|
| **Simultanée** | Toutes les tâches dans un même jeu de données | Plus difficile, demande plus de données et d'entraînement |
| **Séquentielle** | Tâche A, puis B, puis C… | **Oubli catastrophique** : le modèle oublie A en apprenant B |
| **Fusion** ✅ | Finetuner **en parallèle** sur chaque tâche, puis **fusionner** | Moins d'oubli, chaque tâche est mieux apprise |

### 📱 Le déploiement sur appareil

Téléphones, voitures, montres, robots d'entrepôt… La mémoire y est limitée. Un modèle fusionné **multi-tâches** prend moins de place que plusieurs modèles.

> 💡 Utile quand les données **ne doivent pas quitter l'appareil**, quand **internet est peu fiable**, ou pour **réduire les coûts** de serveur.

### 🌐 L'apprentissage fédéré

Plusieurs copies d'un modèle apprennent sur des appareils différents, puis on les **fusionne** en un nouveau modèle de base.

### ⚖️ Fusion ou ensemble : quelle différence ?

| **Ensemble** (*ensembling*) | **Fusion** (*merging*) |
|---|---|
| On combine les **sorties** | On combine les **paramètres** |
| Chaque modèle reste intact | On obtient un seul nouveau modèle |
| Plusieurs appels d'inférence par requête, donc **plus cher** | Un seul appel |

> 📊 Beaucoup de modèles en tête de l'Open LLM Leaderboard de Hugging Face sont des **modèles fusionnés**.

---

## 5.3 Les trois approches de fusion

> ⚠️ Beaucoup de techniques sont **expérimentales**. L'auteure se concentre sur les grandes approches.

### ➕ Approche 1 — L'addition (*summing*)

**a) La combinaison linéaire**

Une moyenne, éventuellement pondérée, des poids :

```
Fusion = (wA × A + wB × B) / (wA + wB)
```

> 😮 C'est simple, et pourtant **étonnamment efficace**. Les **model soups** (Wortsman et al., 2022) moyennent des modèles finetunés et gagnent en précision **sans coût d'inférence supplémentaire**.

> 💡 **Les vecteurs de tâche** (*task vectors*)
> Vecteur de tâche = modèle finetuné **−** modèle de base. Il capture **l'essence de la tâche**.
> Cela permet une véritable **arithmétique des tâches** :
> - **additionner** deux vecteurs pour combiner deux compétences ;
> - **soustraire** un vecteur pour **supprimer** une capacité (reconnaissance faciale, biais…).

> ✅ C'est le plus efficace pour des modèles **finetunés à partir de la même base**.

**b) SLERP (*Spherical Linear Interpolation*)**

> 🌍 **Analogie** : chaque vecteur est une **ville sur un globe**. On trace le **plus court chemin** entre les deux à la surface de la sphère. Le modèle fusionné est **un point sur ce chemin**.
> - facteur 0,5 : pile au milieu ;
> - facteur < 0,5 : plus proche du premier modèle.

> ⚠️ SLERP ne fusionne que **deux vecteurs à la fois**. Pour trois modèles, on fusionne A et B, puis le résultat avec C.

**c) Élaguer les paramètres redondants**

> 💡 Pendant le finetuning, la plupart des ajustements sont **minimes et inutiles**. Garder seulement **20 %** du vecteur de tâche donne des performances comparables à 100 %.
> Ces paramètres redondants ne gênent pas un modèle seul, mais ils **interfèrent** lors d'une fusion.

**TIES** et **DARE** **élaguent** les paramètres redondants **avant** de fusionner, ce qui améliore nettement le résultat. C'est d'autant plus important qu'on fusionne beaucoup de modèles.

---

### 🧱 Approche 2 — L'empilement de couches (*layer stacking*)

On prend des **couches de différents modèles** et on les **empile**. On parle aussi de *passthrough* ou de *frankenmerging*.

> ⚠️ Le modèle obtenu nécessite généralement un **finetuning supplémentaire**.

**Exemples :**

> 🐉 **Goliath-120B** : fusion de deux Llama 2-70B finetunés, en prenant 72 des 80 couches de chacun.

> 🧠 **Créer un MoE (*mixture of experts*)** : on duplique certaines couches d'un modèle pré-entraîné, on ajoute un **routeur**, puis on entraîne. Cela peut **battre un MoE entraîné de zéro**.
> Together AI a ainsi combiné **six modèles open source** plus faibles en un *Mixture-of-Agents* comparable à GPT-4o sur certains benchmarks.

> 📈 **Agrandir un modèle** (*model upscaling*) : obtenir un modèle plus gros sans repartir de zéro.
> **SOLAR 10.7B**, à partir d'un modèle de 7 Md à 32 couches :
> 1. copier le modèle ;
> 2. additionner 16 couches et empiler les autres, soit 32 × 2 − 16 = **48 couches** ;
> 3. entraîner le résultat.

---

### 🔗 Approche 3 — La concaténation

On **met bout à bout** les paramètres. Deux adapters LoRA de rangs r1 et r2 donnent un adapter de rang **r1 + r2**.

> ❌ **Peu recommandée** : elle ne réduit **pas** la mémoire par rapport à des modèles séparés, et le gain de performance justifie rarement les paramètres en plus.

> 💡 On peut **mélanger** les approches : additionner certaines couches, en empiler d'autres.

---

# Partie 6 — Les tactiques de finetuning

> 💡 Le contexte du finetuning est complexe (faut-il le faire, les données, la maintenance), mais **l'opération elle-même est assez simple**. Trois choix à faire : **le modèle de base**, **la méthode** et **le framework**.

## 6.1 Choisir son modèle de base

> ✅ **Au début d'un projet** : partez du **modèle le plus puissant** que vous pouvez vous offrir. S'il échoue, les plus faibles feront pire. S'il réussit, il servira de **référence** pour tester des modèles moins chers.

**Deux parcours types (guide d'OpenAI) :**

**🪜 Le parcours de progression**
1. Tester son **code** avec le modèle le moins cher et le plus rapide.
2. Tester ses **données** avec un modèle moyen (si la perte ne baisse pas avec plus de données, quelque chose cloche).
3. Pousser les performances avec le **meilleur** modèle.
4. Entraîner **tous** les modèles pour cartographier le rapport qualité/prix, puis choisir.

**⚗️ Le parcours de distillation**
1. Petit jeu de données + **modèle le plus fort** : entraîner le meilleur modèle possible.
2. Utiliser ce modèle pour **générer plus de données**.
3. Entraîner un **modèle moins cher** sur ces données.

## 6.2 Choisir sa méthode

| Critère | Recommandation |
|---|---|
| Vous débutez | Commencez par **LoRA**, passez au finetuning complet plus tard |
| Peu de données (quelques centaines) | **LoRA** : le finetuning complet risque de ne pas faire mieux |
| Beaucoup de données (des milliers et plus) | Le finetuning complet devient envisageable |
| Plusieurs modèles à servir | **LoRA** : un seul modèle de base, plusieurs adapters |

## 6.3 Choisir son framework

| Option | ✅ | ❌ |
|---|---|---|
| **API de finetuning** (on envoie les données, on récupère le modèle) | Rapide et simple | Modèles de base limités, peu de réglages |
| **Frameworks** : LLaMA-Factory, unsloth, PEFT, Axolotl, LitGPT | Flexibles, nombreuses méthodes | Il faut fournir la puissance de calcul |
| **Code d'entraînement officiel** du modèle (GitHub) | Finetuning complet possible | Plus technique |
| **Entraînement distribué** : DeepSpeed, PyTorch Distributed, ColossalAI | Plusieurs machines | Complexité |

> 💡 Pour des adapters seulement, un **GPU de milieu de gamme** suffit souvent.

---

## 6.4 Les hyperparamètres clés

### 📏 Le taux d'apprentissage (*learning rate*)

> 🚶 **Analogie** : c'est la **taille du pas** vers l'objectif.
> - trop petit : on met une éternité à arriver ;
> - trop grand : on **dépasse** l'objectif et le modèle ne converge jamais.

- Pas de valeur universelle : tester entre **1e-7 et 1e-3**.
- Astuce courante : prendre le taux de fin de pré-entraînement et le multiplier par **0,1 à 1**.

**Lire la courbe de perte :**

| Courbe | Diagnostic |
|---|---|
| 📈📉 Oscille beaucoup | Taux **trop élevé** |
| ➖ Stable mais descend très lentement | Taux **trop faible** |

> ✅ Augmentez le taux **tant que la courbe reste stable**.
> 💡 Les **plannings de taux d'apprentissage** (*learning rate schedules*) font varier le taux : grand au début, petit à la fin.

### 📦 La taille de lot (*batch size*)

Nombre d'exemples traités à chaque mise à jour des poids.

| Lot trop petit (< 8) | Lot plus grand |
|---|---|
| ❌ Entraînement **instable** | ✅ Mises à jour plus stables, entraînement plus rapide |
| | ❌ Plus de **mémoire** |

> 💡 **Mémoire insuffisante pour de gros lots ?** L'**accumulation de gradients** consiste à accumuler les gradients sur plusieurs petits lots, puis à mettre à jour une seule fois.

### 🔁 Le nombre d'époques (*epochs*)

Une époque, c'est un **passage complet** sur les données d'entraînement.

| Taille du jeu de données | Époques typiques |
|---|---|
| Des millions d'exemples | 1 à 2 |
| Des milliers d'exemples | 4 à 10 |

**Comparer la perte d'entraînement et la perte de validation :**

| Perte d'entraînement | Perte de validation | Diagnostic |
|---|---|---|
| ↘️ baisse | ↘️ baisse | Plus d'époques (et de données) aideraient |
| ↘️ baisse | ↗️ **monte** | ⚠️ **Sur-apprentissage** : réduire les époques |

### ⚖️ Le poids de la perte sur le prompt (*prompt loss weight*)

En finetuning d'instructions, chaque exemple contient un **prompt** et une **réponse**.

> 💡 À l'inférence, c'est l'utilisateur qui fournit le prompt. Le modèle n'a qu'à générer la réponse. Les tokens de **réponse** doivent donc compter **davantage** dans l'apprentissage.

- **100 %** : le modèle apprend autant du prompt que de la réponse.
- **0 %** : il n'apprend que de la réponse.
- **Par défaut : 10 %**, il apprend surtout des réponses.

---

# 🎓 À retenir

**Sur la décision**
- Le finetuning modifie les **poids** du modèle. Il sert surtout à la **forme** (formats, styles), pas aux **faits**.
- **Commencez toujours par le prompting**, puis le RAG. Le finetuning vient **ensuite**, pour les problèmes de **comportement**.
- Diagnostic : **information → RAG**, **comportement → finetuning**. Et on peut combiner les deux.
- Méfiez-vous du réflexe « mon domaine exige un modèle spécialisé » (cf. **BloombergGPT vs GPT-4**).
- Le finetuning a un coût **caché** : données, compétences, déploiement, **maintenance**.

**Sur la mémoire**
- Mémoire d'inférence ≈ **N × M × 1,2**.
- En entraînement, chaque paramètre entraînable ajoute **gradient + états d'optimiseur** (×3 avec Adam).
- La **quantification** est le levier le plus simple. Attention aux formats (**FP16 ≠ BF16**).

**Sur les techniques**
- **PEFT** : peu de paramètres entraînables pour des performances proches du finetuning complet.
- **LoRA** domine : factorisation de rang faible, **aucune latence ajoutée**, **modulaire** (multi-LoRA).
- **QLoRA** : un modèle de 65 Md finetunable sur un seul GPU de 48 Go.
- La **fusion de modèles** combine plusieurs modèles (addition, empilement, concaténation), notamment pour le multi-tâches et l'embarqué.

**Sur la pratique**
- Modèle de base : parcours de **progression** ou de **distillation**.
- Hyperparamètres clés : **taux d'apprentissage**, **taille de lot**, **époques**, **poids de la perte sur le prompt**. Lisez vos **courbes de perte**.

> ➡️ **La suite** : comme le disent beaucoup de praticiens, *« finetuner, c'est facile ; obtenir les données, c'est dur »*. Le chapitre 8 porte sur les **données**.
