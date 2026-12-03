# Chapitre 9 — Optimisation de l'inférence

> **En une phrase :** un modèle n'est utile que s'il est assez **rapide** et assez **bon marché**. Ce chapitre explique comment mesurer ces deux dimensions, d'où viennent les lenteurs, et quelles techniques permettent de les réduire.

---

## 🎯 L'idée centrale

Un modèle trop lent fait fuir les utilisateurs. Un modèle trop cher n'est pas rentable.

On peut optimiser l'inférence à **trois niveaux** :

| Niveau | Ce qu'on modifie | Analogie (tir à l'arc) |
|---|---|---|
| **Modèle** | Taille, architecture, mécanisme d'attention | Fabriquer de meilleures flèches |
| **Matériel** | Puces plus puissantes | Entraîner un meilleur archer |
| **Service** | Façon dont les requêtes sont servies | Améliorer l'arc et les conditions de tir |

> 💡 L'optimisation au niveau **modèle** peut changer la qualité des réponses. Celle au niveau **service** ne touche pas au modèle, donc elle ne devrait pas changer la qualité.

---

## 1. Comprendre l'inférence

### Entraînement vs inférence

- **Entraînement** : construire le modèle.
- **Inférence** : utiliser le modèle pour produire une sortie à partir d'une entrée.

Si vous ne faites pas de fine-tuning, c'est surtout l'inférence qui vous concerne.

### Serveur et service d'inférence

- Le **serveur d'inférence** héberge les modèles, a accès au matériel et exécute les requêtes.
- Le **service d'inférence** l'englobe : il reçoit les requêtes, les route et les prétraite.

Les API d'OpenAI ou de Google **sont** des services d'inférence. Si vous hébergez vous-même un modèle, c'est à vous de construire et d'optimiser ce service.

---

### Les deux goulots d'étranglement

Optimiser, c'est trouver le goulot d'étranglement puis le supprimer.

| Type | Ce qui limite | Exemple | Remède |
|---|---|---|---|
| **Compute-bound** | La quantité de calcul | Casser un chiffrement | Plus de puces, ou des puces avec plus de FLOP/s |
| **Memory bandwidth-bound** (souvent appelé *memory-bound*) | La vitesse de transfert des données entre mémoire et processeur | Copier des données du CPU vers le GPU | Puces avec plus de bande passante |

> ⚠️ **Piège de vocabulaire :** certains utilisent *memory-bound* pour parler de **capacité** mémoire (l'erreur OOM, *out of memory*). Mais un manque de capacité se contourne souvent en découpant la tâche (ex. répartir le modèle entre GPU et CPU), et le vrai problème redevient alors… la bande passante.

On classe une opération grâce à son **intensité arithmétique** (nombre d'opérations par octet lu en mémoire). Des outils comme NVIDIA Nsight l'affichent sous forme de **roofline chart**, appelé ainsi parce que la courbe ressemble à un toit.

---

### Prefill et decode : deux phases, deux profils

Pour un modèle de langage autorégressif (type transformer), l'inférence se fait en deux temps :

```
Prompt ──► [ PREFILL ] ──► 1er token ──► [ DECODE ] ──► token 2 ──► token 3 ──► … ──► <eos>
           tokens d'entrée                 un token à la fois
           traités en parallèle
```

| Phase | Ce qui se passe | Goulot |
|---|---|---|
| **Prefill** | Le modèle traite tous les tokens d'entrée en parallèle | **Compute-bound** |
| **Decode** | Le modèle génère un token à la fois, en rechargeant à chaque fois les poids | **Memory bandwidth-bound** |

👉 Comme les deux phases n'ont pas les mêmes besoins, on les place souvent **sur des machines séparées** en production (voir §5).

> Autre exemple : la génération d'images (Stable Diffusion) est plutôt *compute-bound*, alors que les LLM autorégressifs sont plutôt *bandwidth-bound*.

---

### API online vs API batch

| | **Online** | **Batch** |
|---|---|---|
| Optimise | La latence | Le coût |
| Délai | Secondes | Heures |
| Prix | Plein tarif | Souvent **–50 %** (Gemini, OpenAI) |
| Cas d'usage | Chatbots, génération de code | Données synthétiques, rapports périodiques, onboarding de documents, migration vers un nouveau modèle, newsletters personnalisées, réindexation d'une base de connaissances |

**Le mode streaming** renvoie chaque token dès qu'il est généré : l'utilisateur attend moins avant de voir le premier mot. L'inconvénient est qu'on ne peut pas vérifier la réponse avant de l'afficher. On peut toutefois la retirer après coup si elle pose problème.

> ⚠️ Ne pas confondre avec le **batch du ML classique**, où l'on *précalcule* les prédictions avant l'arrivée des requêtes (ex. recommandations). Avec les modèles de fondation, les prompts sont ouverts et imprévisibles, donc ce précalcul est impossible.

---

## 2. Les métriques de performance

### ⏱️ Latence : TTFT et TPOT

| Métrique | Signification | Dépend de |
|---|---|---|
| **TTFT** (*Time To First Token*) | Délai avant le premier token | Phase de prefill, longueur de l'entrée |
| **TPOT** (*Time Per Output Token*) | Délai entre chaque token suivant | Phase de decode |
| **TBT / ITL** | Variantes du TPOT (temps entre tokens) | — |

**Formule clé :**

```
Latence totale = TTFT + TPOT × (nombre de tokens de sortie)
```

**Ordres de grandeur :**
- Un lecteur très rapide lit environ 120 ms/token. Un TPOT d'environ 120 ms (6 à 8 tokens/s) suffit donc dans la plupart des cas.
- Pour un chatbot, le TTFT doit paraître instantané. Pour résumer un long document, l'utilisateur acceptera d'attendre un peu.

**Deux subtilités :**

1. **TTFT vu par le modèle ≠ TTFT vu par l'utilisateur.** Avec un agent ou du chain-of-thought, le modèle génère d'abord un plan et des étapes intermédiaires invisibles. L'utilisateur ne voit que le premier token de la réponse finale. Certaines équipes parlent donc de *time to publish*.
2. **Raisonner en percentiles, pas en moyenne.** Exemple : neuf requêtes vers 100 ms et une à 3 000 ms donnent une moyenne de 390 ms, ce qui est trompeur. Regardez la **p50** (médiane), puis les **p90, p95 et p99** pour repérer les anomalies.

---

### 📈 Débit (throughput) et goodput

- **Débit** : nombre de **tokens de sortie par seconde**, tous utilisateurs confondus. On peut aussi l'exprimer en requêtes par seconde ou par minute (RPS, RPM).
- Il vaut mieux compter séparément les tokens d'entrée et de sortie, puisqu'ils ont des goulots différents.

**Le débit détermine directement le coût.** Exemple chiffré :

| Étape | Hypothèse | Coût pour 1 000 requêtes |
|---|---|---|
| Decode | Machine à 2 $/h, 100 tokens/s, 200 tokens par requête | ≈ 5,56 $ / 1M tokens → **1,11 $** |
| Prefill | Machine à 2 $/h, 100 requêtes/min | **0,33 $** |
| **Total** | | **1,44 $** |

> ⚖️ **Le compromis latence/débit :** le batching améliore le débit mais **augmente** la latence. LinkedIn rapporte qu'on peut doubler, voire tripler le débit si l'on accepte de dégrader le TTFT et le TPOT.

**Le goodput** corrige ce biais : il compte uniquement les requêtes par seconde qui **respectent le SLO** (*service-level objective*).

> Exemple : objectifs TTFT ≤ 200 ms et TPOT ≤ 100 ms. Le service traite 100 requêtes/min, mais seulement 30 respectent ces objectifs. Le **goodput est donc de 30 requêtes/min**.

💡 Comme chaque modèle a son propre tokenizer, comparer des débits en tokens/s reste approximatif. Le **coût par requête** est un meilleur point de comparaison.

---

### 🔋 Utilisation : MFU et MBU

**Le piège de `nvidia-smi` :** sa « GPU utilization » mesure le **pourcentage du temps** où le GPU est actif, pas l'efficacité de son travail. Un GPU capable de 100 opérations/s peut afficher 100 % en n'en faisant qu'une seule.

Deux métriques plus utiles :

| Métrique | Définition | Exemple |
|---|---|---|
| **MFU** (*Model FLOP/s Utilization*) | Débit observé ÷ débit théorique au pic de FLOP/s | 20 tokens/s sur 100 possibles → **20 %** |
| **MBU** (*Model Bandwidth Utilization*) | Bande passante utilisée ÷ bande passante théorique | 500 GB/s sur 1 TB/s → **50 %** |

**Calcul du MBU pour un LLM :**

```
Bande passante utilisée = nb de paramètres × octets/paramètre × tokens/s
MBU = bande passante utilisée / bande passante théorique
```

> Exemple : modèle 7B en FP16 (2 octets/param) à 100 tokens/s
> → 7·10⁹ × 2 × 100 = **1,4 TB/s**
> Sur un A100-80GB (2 TB/s théoriques) : MBU = **70 %**
>
> 👉 D'où l'intérêt de la **quantification** : moins d'octets par paramètre, donc moins de bande passante consommée.

**Repères :**
- Charge compute-bound : MFU élevé, MBU faible. Charge bandwidth-bound : l'inverse.
- Le MFU est plus élevé en entraînement qu'en inférence, et plus élevé en prefill qu'en decode.
- En entraînement, un MFU **supérieur à 50 %** est considéré comme bon. Le papier PaLM rapporte de 21 % (GPT-3) à 46 % (PaLM).

> 🎯 Une forte utilisation n'est pas un objectif en soi. Ce qui compte, c'est d'aller **plus vite et moins cher**.

---

## 3. Les accélérateurs IA

### Un peu d'histoire

- Le manque de puissance de calcul a contribué au **premier hiver de l'IA** (années 1970).
- **AlexNet (2012)** a relancé le deep learning, notamment parce qu'il entraînait le réseau sur **GPU**. Quelques GPU étaient bien plus accessibles que des milliers de CPU.

### CPU vs GPU

| CPU | GPU |
|---|---|
| Quelques cœurs puissants (jusqu'à environ 64) | Des milliers de petits cœurs |
| Usage général, tâches séquentielles (OS, entrées/sorties) | Calcul parallèle (graphisme, ML) |

Le cœur du ML est la **multiplication de matrices**, qui représente plus de 90 % des FLOP et se parallélise très bien.

**L'écosystème :** NVIDIA domine, mais il existe aussi AMD, Google TPU, Intel Gaudi, Graphcore IPU, Groq LPU, Cerebras… On voit également apparaître des **puces dédiées à l'inférence** (AWS Inferentia, Apple Neural Engine, Meta MTIA, Edge TPU). En effet, l'inférence peut représenter **jusqu'à 90 % des coûts ML** d'un système déployé.

---

### Les 3 caractéristiques à regarder

#### ① Puissance de calcul (FLOP/s)
Plus la précision est basse, plus la puce fait d'opérations. Exemple avec le H100 SXM (avec sparsité) : TF32 ≈ 989 TFLOP/s, BF16/FP16 ≈ 1 979, **FP8 ≈ 3 958**.

#### ② Mémoire : taille et bande passante
Un accélérateur s'appuie sur une **hiérarchie de mémoires** :

```
        ▲  plus rapide, plus petit
        │
   ┌────────────┐   SRAM on-chip      > 10 TB/s     ≤ ~40 Mo
   ├────────────┤
   │    HBM     │   mémoire GPU       256 GB/s – 1,5+ TB/s   24–80 Go
   ├────────────┤
   │  CPU DRAM  │   mémoire système   25–50 GB/s    16 Go – 1+ To
   └────────────┘
        │
        ▼  plus lent, plus grand
```

Une grande partie de l'optimisation GPU consiste à **exploiter au mieux cette hiérarchie**. PyTorch et TensorFlow donnent peu de contrôle à ce niveau. C'est pourquoi des langages comme **CUDA**, **Triton** (OpenAI) et **ROCm** (AMD) gagnent en popularité.

#### ③ Consommation électrique
- Un H100 compte 80 milliards de transistors. À pleine charge pendant un an, il consomme environ **7 000 kWh**, contre environ 10 000 kWh pour un foyer américain moyen.
- L'électricité devient un **facteur limitant** pour la croissance du calcul.
- Les fabricants indiquent la **puissance maximale** ou le **TDP** (chaleur à dissiper). La puissance maximale vaut environ 1,1 à 1,5 fois le TDP.

### Choisir un accélérateur : 3 questions

1. Peut-il faire tourner ma charge ? → FLOP/s, taille mémoire, bande passante
2. En combien de temps ? → mêmes critères
3. Pour quel coût ? → prix cloud, ou prix d'achat plus électricité

> Charge compute-bound → privilégier les FLOP/s. Charge memory-bound → privilégier la bande passante et la mémoire.

---

## 4. Optimisation au niveau du modèle

Les transformers autorégressifs sont coûteux pour **trois raisons** : leur **taille**, le **décodage autorégressif** et le **mécanisme d'attention**. Chacune a ses remèdes.

### 4.1 Compression du modèle

| Technique | Principe | En pratique |
|---|---|---|
| **Quantification** | Réduire la précision (32 → 16 → 8 → 4 bits) | ⭐ **La plus populaire** : simple, efficace, fonctionne sur la plupart des modèles. Limite : on ne descend pas sous 1 bit. |
| **Distillation** | Entraîner un petit modèle à imiter un grand | Courante |
| **Pruning (élagage)** | Supprimer des nœuds, ou mettre à zéro les paramètres les moins utiles (sparsité) | Prometteur en recherche (jusqu'à –90 % de paramètres non nuls), mais rare en pratique : difficile à mettre en œuvre, gains modestes, et tout le matériel ne sait pas exploiter la sparsité |

---

### 4.2 Contourner le goulot du décodage autorégressif

**Le problème :** un token de sortie coûte 2 à 4 fois plus cher qu'un token d'entrée. Selon Anyscale, **1 token de sortie pèse autant sur la latence que 100 tokens d'entrée**.

#### 🔮 Speculative decoding

> **Idée :** un petit modèle rapide (le *draft model*) propose plusieurs tokens, puis le gros modèle (le *target model*) les vérifie **tous en même temps**.

```
1. Le draft propose K tokens           →  t+1, t+2, …, t+K
2. Le target les vérifie en parallèle
3. Il garde la plus longue suite acceptée (j tokens) et génère 1 token de plus
4. On recommence
   → entre 1 et K+1 tokens produits par tour
```

**Pourquoi ça marche :**
- **Vérifier** est parallélisable, **générer** ne l'est pas. Le décodage prend ainsi le profil du prefill.
- Certains tokens sont faciles à prédire, même pour un petit modèle.
- Le décodage étant bandwidth-bound, il reste des **FLOP inutilisés** qui servent à vérifier gratuitement.

**Résultats :** pour Chinchilla-70B, un draft de 4B a réduit la latence de **plus de moitié** sans perte de qualité. La technique est intégrée à vLLM, TensorRT-LLM et llama.cpp.

#### 📋 Inference with reference

> **Idée :** au lieu d'un modèle brouillon, on **copie des passages de l'entrée** comme tokens candidats.

Utile quand la sortie reprend beaucoup l'entrée : questions sur un document, correction de code, conversations multi-tours. Gain observé : environ **×2**, sans modèle supplémentaire.

#### ⚡ Parallel decoding

> **Idée :** générer plusieurs tokens futurs **en même temps**, sans attendre le précédent.
> (« le chat s'assoit … **le** » : on devine « le » sans savoir si le mot d'avant sera « sur » ou « sous ».)

- **Lookahead decoding** : utilise le même décodeur et vérifie par la méthode de Jacobi (on régénère uniquement les tokens rejetés, jusqu'à ce que tout soit cohérent).
- **Medusa** : ajoute plusieurs têtes de décodage et sélectionne les meilleures combinaisons grâce à une attention arborescente. NVIDIA annonce jusqu'à **×1,9** sur Llama 3.1.
- Inconvénients : peu intuitif et parfois difficile à implémenter.

---

### 4.3 Optimiser le mécanisme d'attention

#### Le KV cache

Pour générer un token, il faut les vecteurs **clé (K)** et **valeur (V)** de tous les tokens précédents. Plutôt que de les recalculer à chaque fois, on les **met en cache**.

- Il ne sert qu'en **inférence** : à l'entraînement, toute la séquence est connue d'avance.
- Le calcul d'attention croît de façon **quadratique** (O(n²)), et le KV cache de façon **linéaire** avec la longueur de séquence.

**Taille du KV cache (sans optimisation) :**

```
2 × B × S × L × H × M
B = batch size   S = longueur de séquence   L = nb de couches
H = dimension du modèle   M = octets par valeur
```

> Exemple Llama 2 13B (40 couches, H = 5 120), batch 32, séquence 2 048, FP16
> → 2 × 32 × 2 048 × 40 × 5 120 × 2 ≈ **54 Go**
>
> Chez Google, un modèle de plus de 500B avec un batch de 512 atteint **3 To** de KV cache, soit 3 fois la taille des poids.

👉 Le KV cache est la principale raison pour laquelle les **contextes longs** sont difficiles.

#### Les 3 familles de solutions

**① Repenser l'attention** (à faire à l'entraînement ou au fine-tuning)

| Technique | Principe | Gain |
|---|---|---|
| **Local windowed attention** | Chaque token ne regarde qu'une fenêtre proche (peut alterner avec une attention globale) | Fenêtre de 1 000 tokens pour des séquences de 10 000 → KV cache **÷10** |
| **Multi-query attention** | Toutes les têtes de requête partagent les mêmes K/V | Fort |
| **Grouped-query attention** | Partage des K/V par groupes de têtes, compromis plus souple | Modulable |
| **Cross-layer attention** | Plusieurs couches adjacentes partagent les mêmes K/V | 3 couches → **÷3** |

> 📌 Character.AI (180 messages par conversation en moyenne) a combiné trois de ces techniques et réduit son KV cache de **plus de 20 fois**. La mémoire n'est plus leur goulot.

**② Mieux gérer le KV cache**
- **PagedAttention** (vLLM) : découpe le cache en blocs non contigus, ce qui réduit la fragmentation.
- Quantification du KV cache, compression adaptative, cache sélectif.

**③ Écrire des kernels d'attention**
- **FlashAttention** : fusionne plusieurs opérations en un seul kernel. FlashAttention-3 cible le H100.

---

### 4.4 Kernels et compilateurs

Un **kernel** est un morceau de code optimisé pour un matériel précis. On l'écrit en CUDA, Triton ou ROCm. Exigeant, il demande de bien connaître la hiérarchie mémoire.

**4 techniques classiques :**

| Technique | Principe |
|---|---|
| **Vectorisation** | Traiter plusieurs éléments contigus en mémoire d'un coup |
| **Parallélisation** | Découper les données en morceaux indépendants traités sur plusieurs cœurs |
| **Loop tiling** | Réordonner les accès pour coller au cache du matériel (spécifique au matériel) |
| **Fusion d'opérateurs** | Fusionner plusieurs opérations pour éviter des lectures/écritures redondantes (demande de bien connaître le modèle) |

**Compilateur :** il « abaisse » (*lowering*) le code du modèle vers le langage du matériel, en remplaçant si possible les opérations par des kernels spécialisés. Exemples : `torch.compile`, XLA/OpenXLA, TensorRT, Apache TVM, MLIR.

> 📌 **Étude de cas PyTorch (Llama-7B sur A100) :** `torch.compile`, puis quantification INT8, puis INT4, puis speculative decoding. Chaque étape augmente nettement le débit, mais l'effet sur la qualité n'est pas mesuré.

---

## 5. Optimisation au niveau du service

**Objectif :** répartir au mieux des ressources fixes (calcul et mémoire) entre des requêtes variables. Ces techniques **ne modifient pas le modèle**.

### 5.1 Batching 🚌

> Traiter chaque requête seule, c'est comme si chacun prenait sa voiture. Le batching, c'est prendre le bus : on transporte plus de monde, au prix d'un trajet parfois un peu plus long.

| Type | Fonctionnement | Analogie | Limite |
|---|---|---|---|
| **Statique** | Attend que le batch soit plein | Le bus part quand toutes les places sont prises | La première requête attend la dernière |
| **Dynamique** | Part quand le batch est plein **ou** quand une durée maximale est atteinte | Le bus part à heure fixe ou dès qu'il est plein | Batchs parfois incomplets, donc du calcul gaspillé |
| **Continu** (*in-flight*) | Chaque réponse terminée est renvoyée tout de suite et remplacée par une nouvelle requête | Le bus dépose un passager et en prend aussitôt un autre | ✅ La meilleure option pour les LLM (papier Orca) |

---

### 5.2 Séparer prefill et decode

Prefill (compute-bound) et decode (bandwidth-bound) **se gênent** s'ils partagent un GPU : un nouveau prefill prend du calcul aux décodages en cours, ce qui dégrade leur TPOT.

👉 **Solution :** des instances dédiées à chaque phase (DistServe, *Inference Without Interference*). Le transfert d'état entre instances reste peu coûteux avec NVLink.

**Ratio prefill:decode indicatif :**
- Entrées longues et priorité au TTFT → **de 2:1 à 4:1**
- Entrées courtes et priorité au TPOT → **de 1:2 à 1:1**

---

### 5.3 Prompt caching (ou context/prefix cache)

> **Idée :** les parties communes à plusieurs prompts (prompt système, long document, historique de conversation) ne sont calculées **qu'une seule fois**.

> Exemple : un prompt système de 1 000 tokens et 1 million d'appels par jour représentent environ **1 milliard de tokens** qu'on évite de retraiter chaque jour.

**Gains annoncés par Anthropic :**

| Cas d'usage | TTFT sans cache | TTFT avec cache | Réduction du coût |
|---|---|---|---|
| Discuter avec un livre (100k tokens) | 11,5 s | 2,4 s (–79 %) | –90 % |
| Many-shot prompting (10k tokens) | 1,6 s | 1,1 s (–31 %) | –86 % |
| Conversation de 10 tours | ~10 s | ~2,5 s (–75 %) | –53 % |

Le cache prend de la place en mémoire. Si votre API ne le propose pas, l'implémenter demande un vrai effort d'ingénierie.

---

### 5.4 Parallélisme

| Stratégie | Principe | Avantage | Inconvénient |
|---|---|---|---|
| **Réplication** | Plusieurs copies du modèle | Simple, plus de requêtes simultanées | Plus de puces. Placer des modèles de tailles variées sur des GPU variés revient à un problème de *bin packing* |
| **Tensor parallelism** (intra-opérateur) | Découper les tenseurs d'une opération sur plusieurs GPU | Permet de servir des modèles trop gros **et** réduit la latence | Surcoût de communication |
| **Pipeline parallelism** | Chaque GPU exécute une partie des couches, avec des micro-batchs | Permet de servir de gros modèles | **Augmente** la latence, donc plutôt réservé à l'entraînement |
| **Context parallelism** | Découper la séquence d'entrée entre machines | Contextes longs | Moins courant |
| **Sequence parallelism** | Répartir les opérateurs (attention sur une machine, feedforward sur une autre) | Contextes longs | Moins courant |

---

## 6. 🧭 À retenir

### Les 4 techniques les plus rentables, tous cas confondus

1. **Quantification** : fonctionne sur presque tous les modèles
2. **Tensor parallelism** : réduit la latence et permet de servir de gros modèles
3. **Réplication** : simple à mettre en place
4. **Optimisation de l'attention** : accélère fortement les transformers

### Quelle technique pour quel besoin ?

| Si votre charge… | Pensez à… |
|---|---|
| a des contextes longs | Gestion du KV cache, attention locale ou GQA |
| répète de longs préfixes (prompt système, documents, multi-tours) | Prompt caching |
| doit avoir une latence minimale | Plus de réplicas, tensor parallelism |
| doit coûter le moins cher | API batch, batching, quantification |
| est lente en génération | Speculative decoding, inference with reference |
| tourne sur votre propre infra | Batching continu, séparation prefill/decode, kernels compilés |

### Le fil rouge

```
Mesurer (TTFT, TPOT, goodput, MFU/MBU)
   ↓
Identifier le goulot (compute ou bande passante ? prefill ou decode ?)
   ↓
Choisir le bon niveau (modèle, matériel ou service)
   ↓
Toujours arbitrer entre latence, coût et qualité
```

> 💬 Même si vous passez par une API qui fait déjà ces optimisations, les comprendre vous aide à **évaluer et comparer** les fournisseurs, et à **diagnostiquer** vos problèmes de latence ou de coût.
