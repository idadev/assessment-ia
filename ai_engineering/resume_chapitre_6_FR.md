# Chapitre 6 — RAG et Agents

*Résumé didactique*

---

## 🧭 Avant de commencer : de quoi parle ce chapitre ?

Pour bien répondre, un modèle a besoin de deux choses :

1. **des instructions** : *comment* faire la tâche (sujet du chapitre 5) ;
2. **du contexte** : *les informations* nécessaires pour la faire.

Les instructions sont **les mêmes pour toutes les requêtes**. Le contexte, lui, **change à chaque requête**.

> 💡 **L'idée clé**
> Un humain à qui il manque des informations se trompe plus souvent. Un modèle aussi : sans contexte, il **hallucine**.

Ce chapitre présente les deux grandes façons de construire ce contexte :

| Pattern | Principe |
|---|---|
| **RAG** | Le modèle va **chercher** l'information dans des sources externes (documents, bases de données). |
| **Agents** | Le modèle **utilise des outils** (recherche web, API, code…) et peut même **agir** sur le monde. |

Il se termine par un troisième sujet qui relie les deux : **la mémoire**.

---

# Partie 1 — Le RAG

## 1.1 Qu'est-ce que le RAG ?

**RAG** signifie *Retrieval-Augmented Generation* : une génération enrichie par la recherche d'informations.

> 📖 **Définition**
> Le RAG améliore la réponse d'un modèle en allant **récupérer l'information pertinente** dans une mémoire externe : base interne, historique de conversations, internet…

**Un peu d'histoire :**
- **2017** : Chen et al. proposent le schéma « chercher puis générer ». Le système récupère les 5 pages Wikipédia les plus pertinentes, puis un modèle les « lit » pour répondre.
- **2020** : Lewis et al. inventent le terme *RAG*. Ils montrent qu'avec la bonne information, le modèle donne des réponses **plus détaillées** et **hallucine moins**.

**Exemple concret**
> *« L'imprimante A300 d'Acme peut-elle imprimer 100 pages par seconde ? »*
> Le modèle répondra bien mieux si on lui fournit la **fiche technique** de l'A300.

### 🔁 Une analogie utile

> Construire le contexte pour un modèle de fondation, c'est l'équivalent du **feature engineering** en ML classique.
> Dans les deux cas, on donne au modèle **l'information dont il a besoin** pour traiter l'entrée.

---

## 1.2 Les longs contextes vont-ils tuer le RAG ?

Beaucoup le pensent. L'auteure, non, et elle avance **deux arguments** :

**① Les données grandissent plus vite que les contextes.**
On crée sans cesse de nouvelles données et on en supprime rarement. Il y aura toujours des applications qui ont besoin de plus que la limite du modèle.

**② Pouvoir lire un long contexte ne veut pas dire bien l'utiliser.**
Plus le contexte est long, plus le modèle risque de **se concentrer sur la mauvaise partie**. Et chaque token en plus coûte de l'argent et du temps.

> ✅ **Ce que le RAG apporte** : n'envoyer au modèle que l'information **la plus pertinente**. Résultat : moins de tokens, et souvent de meilleures réponses.

> 📝 **À noter** : Anthropic indique que pour Claude, si la base de connaissances fait **moins de 200 000 tokens** (environ 500 pages), on peut tout mettre directement dans le prompt, sans RAG.

---

## 1.3 L'architecture d'un système RAG

Un système RAG a **deux composants** :

```
            ┌──────────────┐        ┌──────────────┐
 Requête ──▶│  RETRIEVER   │──────▶ │  GÉNÉRATEUR  │──▶ Réponse
            │ (recherche)  │ docs   │   (modèle)   │
            └──────┬───────┘        └──────────────┘
                   │
            Mémoire externe
         (documents, base, web)
```

- **Le retriever** va chercher l'information.
- **Le générateur** produit la réponse à partir de cette information.

> ⚠️ **Le point essentiel** : la qualité d'un RAG dépend **avant tout de la qualité de son retriever**.

### Les deux fonctions du retriever

| Fonction | Rôle |
|---|---|
| **Indexation** | Préparer les données pour pouvoir les retrouver vite plus tard. |
| **Interrogation** (*querying*) | Envoyer une requête pour récupérer les données pertinentes. |

👉 La façon d'**indexer** dépend de la façon dont on veut **retrouver** les données.

### Le découpage en morceaux (*chunks*)

Un document peut faire 10 tokens… ou 1 million. Si on récupère des documents entiers, le contexte peut exploser.

**Solution** : on découpe chaque document en **morceaux (chunks)** de taille raisonnable. Pour chaque requête, on récupère les chunks les plus pertinents, on les ajoute au prompt, puis on envoie le tout au modèle.

---

## 1.4 Les algorithmes de recherche

La recherche d'information (*information retrieval*) n'a rien de nouveau : l'idée a **un siècle**. C'est la base des moteurs de recherche et des systèmes de recommandation.

> 🎯 **Le principe de base** : classer les documents selon leur **pertinence** par rapport à la requête.
> Les algorithmes diffèrent par la **façon de calculer** ce score de pertinence.

Deux grandes familles :

| Famille | Autre nom | Ce qu'elle compare |
|---|---|---|
| **Par termes** (*term-based*) | Recherche lexicale | Les **mots** |
| **Par embeddings** (*embedding-based*) | Recherche sémantique | Le **sens** |

> 📝 Dans la littérature, on parle aussi de recherche **sparse** (vecteurs remplis de zéros) vs **dense**. L'auteure préfère la distinction termes / embeddings, plus parlante. Par exemple, SPLADE utilise des embeddings creux mais se comporte comme une recherche sémantique.

---

### 🔤 A. La recherche par termes

**L'idée** : chercher les documents qui contiennent les mots de la requête.

Mais cette approche soulève **deux problèmes**, et chacun a sa solution :

**Problème 1 : trop de documents contiennent le mot.**
→ On garde ceux qui le contiennent **le plus souvent**.
→ C'est la **fréquence du terme (TF, *Term Frequency*)**.

**Problème 2 : tous les mots n'ont pas la même importance.**
Dans *« recettes faciles de cuisine vietnamienne à faire à la maison »*, les mots « vietnamienne » et « recettes » comptent plus que « de » ou « à ».
→ Intuition : **plus un mot apparaît dans beaucoup de documents, moins il est informatif.**
→ C'est la **fréquence inverse de document (IDF)** : nombre total de documents divisé par le nombre de documents qui contiennent le mot.

> 🧮 **Exemple d'IDF** : 10 documents, dont 5 contiennent le mot → IDF = 10 / 5 = **2**.
> Plus l'IDF est élevé, plus le mot est important.

**TF-IDF** combine les deux mesures.

#### Les outils classiques

- **Elasticsearch** (basé sur Lucene) : utilise un **index inversé**, c'est-à-dire un dictionnaire qui associe chaque mot aux documents qui le contiennent.

  | Mot | Nb de docs | (doc, fréquence) |
  |---|---|---|
  | banana | 2 | (10, 3), (5, 2) |
  | machine | 4 | (1, 5), (10, 1), (38, 9), (42, 5) |

- **BM25** : une amélioration de TF-IDF qui **normalise par la longueur du document** (un long document contient mécaniquement plus de mots). Il reste **une référence très solide**, difficile à battre.

#### Le piège de la tokenisation

Découper la requête en mots peut **casser le sens** : « hot dog » devient « hot » + « dog ».
→ Solution : traiter les **n-grammes fréquents** comme un seul terme.
→ On ajoute souvent : passage en minuscules, suppression de la ponctuation et des mots vides (« le », « et », « est »…).

---

### 🧠 B. La recherche par embeddings (sémantique)

**Le problème de la recherche par termes** : elle compare les **mots**, pas le **sens**.

> 🎬 **Exemple** : une recherche sur « transformer architecture » peut ramener des documents sur… les transformateurs électriques ou le film *Transformers* !

**La solution** : comparer le **sens** grâce aux **embeddings**, c'est-à-dire des vecteurs qui représentent la signification d'un texte.

#### Comment ça marche ?

**À l'indexation** : chaque chunk est converti en embedding et stocké dans une **base vectorielle**.

**À la requête** :
1. On convertit la requête en embedding **avec le même modèle**.
2. On récupère les **k chunks** dont les embeddings sont **les plus proches**.

> ⚠️ Si le modèle d'embedding est mauvais, toute la recherche est mauvaise.

#### La recherche vectorielle

Stocker des vecteurs, c'est facile. Le difficile, c'est de **retrouver vite les vecteurs proches**.

**La méthode naïve : k-NN (k plus proches voisins)**
1. Calculer la similarité (ex. cosinus) entre la requête et **tous** les vecteurs.
2. Les classer.
3. Garder les k meilleurs.

✅ Précis. ❌ Lent : à réserver aux petits volumes.

**Pour les gros volumes : ANN (*Approximate Nearest Neighbors*)**
On accepte une légère perte de précision pour gagner beaucoup en vitesse.

| Algorithme | Idée en une phrase |
|---|---|
| **LSH** | Ranger les vecteurs similaires dans les mêmes « cases » grâce à un hachage. |
| **HNSW** | Construire un **graphe multi-niveaux** et le parcourir de voisin en voisin. |
| **Product Quantization** | **Compresser** chaque vecteur en sous-vecteurs pour calculer plus vite. |
| **IVF** | Regrouper les vecteurs en **clusters** (K-means) et ne chercher que dans les plus proches. |
| **Annoy** (Spotify) | Construire plusieurs **arbres binaires** aléatoires et les parcourir. |

Bibliothèques courantes : **FAISS** (Meta), **ScaNN** (Google), **Annoy** (Spotify), **Hnswlib**.

> 📝 Toute base capable de stocker des vecteurs peut devenir une « base vectorielle ». Beaucoup de bases traditionnelles s'y mettent.

---

### ⚖️ C. Termes ou embeddings : comment choisir ?

| | 🔤 Par termes | 🧠 Par embeddings |
|---|---|---|
| **Vitesse** | Beaucoup plus rapide | Génération d'embedding + recherche vectorielle : plus lent |
| **Performance** | Très bonne d'emblée, mais difficile à améliorer. Peut se tromper à cause de l'ambiguïté des mots | Peut dépasser la recherche par termes après finetuning. Accepte des requêtes plus naturelles |
| **Coût** | Bien moins cher | Embeddings, stockage et recherche peuvent coûter cher |

> ⚠️ **Faiblesse des embeddings** : ils peuvent **noyer les mots-clés précis**, comme un code d'erreur (`EADDRNOTAVAIL (99)`) ou un nom de produit.

> 💸 **Ordre de grandeur** : une base vectorielle peut représenter **1/5 voire la moitié** des dépenses en API de modèles d'une entreprise.

---

### 📏 D. Évaluer un retriever

Deux métriques principales :

| Métrique | Question posée |
|---|---|
| **Précision du contexte** | Parmi les documents récupérés, combien sont **pertinents** ? |
| **Rappel du contexte** | Parmi les documents pertinents, combien ont été **récupérés** ? |

> 💡 La **précision** est plus facile à calculer en production : un juge IA suffit. Le **rappel** demande d'annoter **tous** les documents de la base pour chaque requête.

Si l'**ordre** compte, on utilise **NDCG**, **MAP** ou **MRR**.

**Pour la recherche vectorielle, on évalue aussi** :
- la qualité des embeddings (benchmark **MTEB**) ;
- le compromis indexation / requête (site **ANN-Benchmarks** : rappel, requêtes par seconde, temps de construction, taille de l'index) ;
- un index détaillé comme **HNSW** est précis et rapide à interroger, mais lent et gourmand à construire. **LSH** est l'inverse.

Le harness **BEIR** couvre 14 benchmarks de recherche.

> ✅ **En résumé, un RAG s'évalue à trois niveaux** :
> 1. la qualité de la recherche ;
> 2. la qualité des réponses finales ;
> 3. la qualité des embeddings (si recherche sémantique).

---

### 🤝 E. Combiner les approches : la recherche hybride

En production, on combine souvent les deux familles. C'est la **recherche hybride**.

**Option 1 — En séquence (reranking)**
1. Un retriever **rapide et peu précis** (termes) sélectionne des candidats.
2. Un mécanisme **précis mais coûteux** (vecteurs) choisit les meilleurs.

> 🎬 Exemple : on récupère tous les documents contenant « transformer », puis la recherche vectorielle garde ceux qui parlent vraiment de l'architecture de réseau de neurones.

**Option 2 — En parallèle (ensemble)**
Plusieurs retrievers produisent chacun leur classement, puis on **fusionne** les classements.

L'algorithme classique est **RRF (*Reciprocal Rank Fusion*)** :
- un document classé 1ᵉʳ marque 1/1 = **1** point ;
- classé 2ᵉ, il marque 1/2 = **0,5** point ;
- on **additionne** les points de tous les retrievers.

> 🧮 Classé 1ᵉʳ par un retriever et 2ᵉ par un autre → 1 + 0,5 = **1,5**.
> (La vraie formule ajoute une constante *k*, souvent 60.)

---

## 1.5 Optimiser la recherche : 4 leviers

### ✂️ Levier 1 — La stratégie de découpage (*chunking*)

**Les options de découpage :**
- **Taille fixe** : par caractères, mots, phrases ou paragraphes (ex. 2 048 caractères).
- **Récursif** : section → paragraphe → phrase, jusqu'à ce que ça rentre. Cela évite de couper des passages liés.
- **Spécifique** : par langage de programmation, par paire question/réponse, selon la langue…
- **Par tokens** (avec le tokenizer du modèle) : pratique, mais il faut **tout réindexer** si on change de modèle.

**Le chevauchement (*overlap*)**

> 📝 *« J'ai laissé un mot à ma femme »* coupé en *« J'ai laissé »* + *« un mot à ma femme »* : le sens se perd.
> Un léger chevauchement (ex. 20 caractères pour 2 048) garantit que l'information à la frontière se retrouve dans au moins un chunk.

**Le dilemme de la taille**

| Petits chunks ➕ | Petits chunks ➖ |
|---|---|
| Plus de chunks dans le contexte | Perte d'information (le sujet n'est mentionné que dans un morceau) |
| Information plus variée | Deux fois plus d'embeddings à générer et stocker, recherche plus lente |

> ⚠️ **Il n'existe pas de taille idéale universelle.** Il faut expérimenter.

### 🔃 Levier 2 — Le reranking

Il réordonne les résultats pour les rendre plus précis. C'est utile pour **réduire le nombre de documents** envoyés au modèle.

- Par un modèle plus précis (voir la recherche hybride).
- Par **date**, pour favoriser l'information récente (actualités, e-mails, bourse).

> 💡 **Différence avec un moteur de recherche** : dans un moteur, être 1ᵉʳ ou 5ᵉ change tout. Dans un contexte, l'essentiel est d'**être inclus**. L'ordre compte un peu (le modèle lit mieux le début et la fin), mais moins.

### ✏️ Levier 3 — La réécriture de requête

> **Utilisateur** : Quand John Doe a-t-il acheté chez nous pour la dernière fois ?
> **IA** : Il y a deux semaines, un chapeau Fruity Fedora.
> **Utilisateur** : Et Emily Doe ?

*« Et Emily Doe ? »* ne veut rien dire tout seul. On réécrit la requête en :
→ *« Quand Emily Doe a-t-elle acheté chez nous pour la dernière fois ? »*

On peut le faire avec un modèle d'IA et un prompt du type *« Réécris la dernière question pour qu'elle soit compréhensible seule »*.

> ⚠️ Pour *« Et sa femme ? »*, il faut d'abord **savoir qui est sa femme**. Si l'info manque, le modèle doit le **dire**, pas inventer un nom.

### 🏷️ Levier 4 — La recherche contextuelle (*contextual retrieval*)

**L'idée** : **enrichir chaque chunk** pour qu'il soit plus facile à retrouver.

- Ajouter des **métadonnées** : tags, mots-clés, entités, codes d'erreur (ce qui résout le problème des mots-clés noyés dans les embeddings).
- Ajouter les **questions** auxquelles le chunk répond (*« J'ai oublié mon mot de passe »*, *« Je ne peux pas me connecter »*…).
- Ajouter le **contexte du document d'origine**.

> 🧪 **La méthode d'Anthropic** : un modèle génère, pour chaque chunk, un court contexte de **50 à 100 tokens** qui le situe dans le document complet. Ce contexte est **placé avant le chunk**, puis le tout est indexé.

---

## 1.6 Choisir une solution de recherche : la checklist

- ☐ Quels mécanismes supportés ? **Recherche hybride** ?
- ☐ Pour une base vectorielle : quels modèles d'embedding et quels algorithmes ?
- ☐ **Passage à l'échelle** : volume de données et trafic de requêtes ?
- ☐ Temps d'**indexation** ? Opérations en masse ?
- ☐ **Latence** des requêtes ?
- ☐ **Tarification** : au volume de documents ou de requêtes ?

(Sans oublier les besoins entreprise : contrôle d'accès, conformité…)

---

## 1.7 Le RAG au-delà du texte

### 🖼️ RAG multimodal

Le contexte peut contenir des **images, vidéos, sons**…

> Question : *« De quelle couleur est la maison dans le film Là-haut ? »*
> Le retriever peut ramener **une image** de la maison.

Deux façons de faire :
- via les **métadonnées** (titre, légende) ;
- via le **contenu**, avec un modèle d'embedding multimodal comme **CLIP**, qui place textes et images dans le même espace vectoriel.

### 📊 RAG sur données tabulaires

> Boutique fictive **Kitty Vogue** (mode pour chats) :
> *« Combien de Fruity Fedora vendus ces 7 derniers jours ? »*

Le workflow est différent :

```
Question ──▶ ① Text-to-SQL ──▶ ② Exécution SQL ──▶ ③ Génération ──▶ Réponse
```

1. **Text-to-SQL** : traduire la question en requête SQL à partir du schéma des tables.
2. **Exécution** de la requête.
3. **Génération** de la réponse à partir du résultat.

> 💡 S'il y a trop de tables pour tout mettre dans le contexte, on ajoute une étape pour **prédire quelles tables utiliser**.

---

# Partie 2 — Les Agents

## 2.1 Qu'est-ce qu'un agent ?

> 📖 **Définition** (Russell & Norvig)
> Un agent est **tout ce qui peut percevoir son environnement et agir sur lui**.

Un agent se caractérise donc par **deux choses** :

| Élément | Exemples |
|---|---|
| 🌍 **Son environnement** | Un jeu (Minecraft, Go), internet, une cuisine, le réseau routier, un ordinateur… |
| 🛠️ **Ses actions possibles** | Définies par les **outils** auxquels il a accès |

Les deux sont liés : l'environnement **détermine** les outils possibles (aux échecs, seuls les coups légaux existent), et les outils **limitent** l'environnement (un robot qui ne sait que nager reste dans l'eau).

> 💡 **Vous en utilisez déjà !**
> - **ChatGPT** est un agent : recherche web, exécution de code Python, génération d'images.
> - **Un système RAG** est un agent : le retriever et l'exécuteur SQL sont ses outils.
> - **SWE-agent** : son environnement est l'ordinateur, ses actions sont naviguer, chercher, lire et éditer des fichiers.

### Le rôle de l'IA dans l'agent

L'IA est **le cerveau** de l'agent. Elle :
1. reçoit la tâche et les retours de l'environnement ;
2. **planifie** une suite d'actions ;
3. décide si la tâche est **terminée**.

**Exemple : projeter les ventes de Fruity Fedora sur 3 mois**

```
💭 Raisonne : il me faut les ventes des 5 dernières années
🛠️ Génère la requête SQL  →  🛠️ L'exécute
💭 Raisonne : données insuffisantes, il me faut aussi les campagnes marketing
🛠️ Génère la requête SQL  →  🛠️ L'exécute
💭 Raisonne : c'est suffisant → produit la projection
✅ Raisonne : tâche terminée
```

### Pourquoi les agents ont besoin de modèles plus puissants

**① Les erreurs s'accumulent.**

> 🧮 Avec **95 %** de réussite par étape :
> - sur **10** étapes : environ **60 %** de réussite au total ;
> - sur **100** étapes : **0,6 %** !

**② Les enjeux sont plus élevés.** Avec des outils, l'agent peut faire des choses importantes, et donc des **erreurs graves**.

---

## 2.2 Les outils

Sans outils, un modèle ne sait faire qu'**une chose** (générer du texte, ou des images). Les outils le rendent **bien plus capable**.

Il y a deux types d'actions :
- 👁️ **lecture** : percevoir l'environnement ;
- ✍️ **écriture** : agir sur l'environnement.

L'ensemble des outils d'un agent s'appelle son **inventaire d'outils**.

Trois catégories d'outils :

### 📚 Catégorie 1 — Enrichir les connaissances

C'est la construction de contexte : retriever de texte ou d'images, exécuteur SQL, annuaire interne, API de stock, recherche Slack, lecteur d'e-mails…

**La navigation web** mérite une mention spéciale : elle évite que le modèle devienne **obsolète** (météo, actualités, cours de bourse, état d'un vol…).

> ⚠️ Mais elle ouvre aussi la porte aux **pires recoins d'internet**. Il faut choisir ses API avec soin.

### 🚀 Catégorie 2 — Étendre les capacités

Ces outils **compensent les faiblesses** du modèle :

| Faiblesse | Outil |
|---|---|
| Mauvais en calcul (199 999 ÷ 292 ?) | 🧮 Calculatrice |
| Dates et fuseaux horaires | 📅 Calendrier, convertisseur |
| Langues mal maîtrisées | 🌐 Traducteur |
| Exécuter et tester du code | 💻 Interpréteur de code |

> 💡 **Plus efficace qu'un entraînement** : plutôt que d'apprendre l'arithmétique au modèle, on lui donne une calculatrice.

Les outils peuvent aussi rendre un modèle **multimodal** : ChatGPT génère des images grâce à **DALL-E**, un modèle texte peut lire des PDF via un **OCR** ou de l'audio via un outil de **transcription**.

> 📈 **Chameleon** : GPT-4 avec **13 outils** dépasse GPT-4 seul (**+11,37 %** sur ScienceQA, **+17 %** sur TabMWP).

> ⚠️ L'exécution automatique de code expose aux **injections de code** (voir chapitre 5).

### ✍️ Catégorie 3 — Les actions d'écriture

L'agent **modifie** le monde : supprimer une table SQL, répondre à un e-mail, lancer un virement…

On peut ainsi automatiser **tout un processus** de prospection : rechercher des clients, trouver leurs contacts, rédiger et envoyer des e-mails, relancer, enregistrer les commandes.

> ⚠️ **L'analogie du stagiaire**
> On ne donne pas à un stagiaire le droit de supprimer la base de production. On ne laisse pas non plus une IA peu fiable lancer des virements.

L'auteure reste optimiste : si on fait confiance à une machine pour aller dans l'espace, on pourra un jour faire confiance à des agents bien sécurisés. Et les humains aussi font des erreurs.

> 📝 Chez la plupart des fournisseurs, l'usage d'outils s'appelle le **function calling**.

---

## 2.3 La planification

### Qu'est-ce qu'une tâche ?

> Une tâche = **un objectif** + **des contraintes**.
> 🧳 *Organiser un voyage de 2 semaines de San Francisco en Inde* (objectif) *avec un budget de 5 000 $* (contrainte).

Un **plan** est la feuille de route des étapes à suivre.

### Tous les plans ne se valent pas

> ❓ *« Combien d'entreprises sans chiffre d'affaires ont levé au moins 1 milliard de dollars ? »*
>
> - **Option A** : trouver toutes les entreprises sans CA, puis filtrer par montant levé.
> - **Option B** : trouver celles qui ont levé 1 Md$, puis filtrer par CA. ✅
>
> L'option B est bien plus efficace : il y a beaucoup moins d'entreprises ayant levé 1 Md$ que d'entreprises sans CA.

### 🔑 Principe clé : séparer planification et exécution

**Le risque** : un agent qui exécute directement un plan de 1 000 étapes absurde peut tourner **des heures** et brûler votre budget d'API.

**La solution** : on **génère** un plan, on le **valide**, et seulement ensuite on l'**exécute**.

```
  ┌──────────┐     ┌──────────┐     ┌──────────┐
  │ GÉNÉRER  │────▶│ VALIDER  │────▶│ EXÉCUTER │
  │ le plan  │     │ le plan  │     │ le plan  │
  └──────────┘     └────┬─────┘     └────┬─────┘
       ▲                │ ❌ mauvais      │
       └────────────────┘                │
       ▲                                 │
       └──── évaluation des résultats ◀──┘
```

**Comment valider un plan ?**
- Par **heuristiques** : rejeter les outils inexistants, les plans de plus de X étapes.
- Par un **juge IA**.

> 💡 Avec trois composants (générer, valider, exécuter), on a déjà un **système multi-agents**. D'ailleurs, la plupart des agents le sont.

**Pour aller plus vite** : générer **plusieurs plans en parallèle** et garder le meilleur (au prix d'un surcoût).

### Comprendre l'intention

Un **classifieur d'intention** aide à choisir les bons outils :
- question de facturation → outil des paiements récents ;
- mot de passe oublié → recherche dans la documentation ;
- hors périmètre → classer en **IRRELEVANT** et refuser poliment.

### L'humain dans la boucle

Un humain peut intervenir **à chaque étape** :
- fournir un plan de haut niveau ;
- valider un plan ;
- **approuver** les opérations risquées (modifier une base, fusionner du code).

> ✅ Il faut définir clairement **le niveau d'automatisation autorisé pour chaque action**.

### 🔄 Le cycle complet

1. **Générer le plan** (décomposition de la tâche)
2. **Réfléchir** : le plan est-il bon ? Sinon, en générer un autre.
3. **Exécuter** (appels de fonctions)
4. **Réfléchir** : l'objectif est-il atteint ? Corriger les erreurs, replanifier si besoin.

> 💡 Vous connaissez déjà ces briques : *« réfléchis étape par étape »* = décomposition, *« vérifie ta réponse »* = réflexion.

---

### 🤔 Les LLM savent-ils vraiment planifier ?

C'est **une question ouverte**.

**Les sceptiques :**
- **Yann LeCun** : les LLM autorégressifs **ne peuvent pas** planifier.
- **Kambhampati** : les LLM sont bons pour **extraire des connaissances** générales sur la planification, pas pour produire des **plans exécutables**.

**La position nuancée de l'auteure :**

> Planifier, c'est **chercher** parmi plusieurs chemins, **prédire** le résultat de chacun et choisir le meilleur. Cela demande parfois de **revenir en arrière**.

- L'argument « un modèle autorégressif ne peut pas revenir en arrière » est contestable : il peut **réviser** son chemin ou **recommencer**.
- Peut-être manque-t-il simplement les **bons outils** : pour planifier, il faut connaître non seulement les actions possibles, mais aussi leurs **conséquences** (tourner à droite = tomber de la falaise ?).
- Un LLM contient beaucoup de connaissances sur le monde et pourrait servir de **modèle du monde** pour prédire ces conséquences (Hao et al., 2023).
- Et même s'il ne planifie pas seul, il peut **faire partie** d'un planificateur, avec un outil de recherche et un suivi d'état.

> 📝 **Agent FM vs agent RL** : même structure (environnement + actions). La différence est le planificateur : entraîné par **apprentissage par renforcement** (long, coûteux) d'un côté, **le modèle lui-même** (prompté ou finetuné) de l'autre. Les deux finiront sans doute par fusionner.

---

### 🛠️ Générer un plan en pratique

**Le plus simple : par prompt engineering.**

On liste les actions disponibles et on donne des exemples :

```
Tâche : "Parle-moi du Fruity Fedora"
Plan  : [fetch_product_info, generate_query, generate_response]
```

**Le problème des paramètres** : ils sont souvent déduits des étapes précédentes. Si `get_time()` renvoie *2030-09-13*, l'agent en déduit la période « semaine dernière ».

> ⚠️ Mais souvent l'information manque : *« Prix moyen des meilleures ventes »*, combien de produits ? sur quelle période ? Le modèle doit **deviner**, et il peut se tromper ou **halluciner** une fonction ou un paramètre.

**5 leviers pour mieux planifier :**
1. ✍️ Un meilleur prompt système, avec plus d'exemples
2. 📖 De meilleures descriptions des outils et de leurs paramètres
3. 🔧 Des fonctions plus simples (découper une fonction complexe en deux)
4. 💪 Un modèle plus puissant
5. 🎯 Un modèle finetuné pour la planification

### 📞 Le function calling

**Comment ça marche, en général :**
1. **Déclarer l'inventaire d'outils** : nom de la fonction, paramètres, documentation.
2. **Préciser les outils autorisés** pour chaque requête, avec un mode :
   - `required` : au moins un outil obligatoire ;
   - `none` : aucun outil ;
   - `auto` : le modèle décide.

> 🧪 *« Combien de kg font 40 livres ? »* → le modèle répond : appeler `lbs_to_kg` avec `{"lbs": 40}`.

> 💡 **Conseil** : demandez toujours à l'agent d'**afficher les paramètres** qu'il utilise, et vérifiez-les.

### 🔭 La granularité du plan

> Il y a un compromis : un plan **détaillé** est dur à générer mais facile à exécuter. Un plan **de haut niveau**, c'est l'inverse.

**Solution : planifier de façon hiérarchique** (trimestres → mois → semaines).

**Noms de fonctions ou langage naturel ?**

| Plan avec noms de fonctions | Plan en langage naturel |
|---|---|
| `get_time()`, `fetch_top_products()`… | « obtenir la date », « trouver la meilleure vente »… |
| ❌ Casse si un outil est renommé | ✅ Résiste aux changements d'API |
| ❌ Réentraîner si on avait finetuné | ✅ Le modèle hallucine moins |
| ✅ Directement exécutable | ❌ Nécessite un **traducteur** vers des commandes (une tâche simple, faisable par un petit modèle) |

### 🔀 Les plans complexes (flux de contrôle)

| Flux | Exemple |
|---|---|
| **Séquentiel** | Exécuter le SQL *après* l'avoir généré |
| **Parallèle** | Récupérer le prix de 100 produits en même temps |
| **Condition (if)** | Lire le rapport financier de NVIDIA, puis acheter *ou* vendre |
| **Boucle (for)** | Générer des nombres aléatoires *jusqu'à* tomber sur un nombre premier |

> 💡 Ici, c'est **l'IA** qui décide des conditions, pas du code déterministe. Lors du choix d'un framework, vérifiez quels flux il supporte : le **parallélisme** réduit beaucoup la latence.

---

### 🪞 Réflexion et correction d'erreurs

> La réflexion n'est pas **nécessaire** pour qu'un agent fonctionne, mais elle l'est pour qu'il **réussisse**.

**Quand réfléchir ?**
- après la requête : est-elle faisable ?
- après le plan : tient-il la route ?
- après chaque étape : est-on sur la bonne voie ?
- à la fin : la tâche est-elle accomplie ?

**ReAct** (Yao et al., 2022) : alterner **raisonnement** et **action**.

```
Pensée 1      : ...
Action 1      : ...
Observation 1 : ...
   ... (jusqu'à ce que la tâche soit finie) ...
Pensée N      : ...
Action N      : Terminer [réponse]
```

**Reflexion** (Shinn et al., 2023) sépare la réflexion en deux modules :
- un **évaluateur** qui juge le résultat ;
- un module d'**auto-réflexion** qui analyse ce qui n'a pas marché.

> 🧪 Exemple : le code généré échoue sur 1/3 des tests. L'agent comprend qu'il a oublié les tableaux entièrement négatifs et génère une nouvelle version qui les prend en compte.

| ✅ Avantages | ❌ Inconvénients |
|---|---|
| Facile à mettre en place | Beaucoup de tokens (pensées, observations) |
| Gains de performance surprenants | Coût et latence plus élevés |
| | Beaucoup d'exemples dans le prompt, donc moins de place pour le reste |

---

### 🧰 Choisir ses outils

> Plus d'outils = plus de capacités… mais aussi **plus de difficulté** à bien les utiliser (et des descriptions qui prennent de la place dans le contexte).

Les tailles d'inventaire varient beaucoup : **Toolformer** (5 outils), **Chameleon** (13), **Gorilla** (1 645 API !).

**4 méthodes pour choisir :**
1. Comparer les performances avec **différents jeux d'outils**.
2. Faire une **ablation** : retirer un outil. Si rien ne change, on le supprime.
3. Repérer les outils sur lesquels l'agent **se trompe souvent** et les remplacer s'ils restent trop difficiles malgré le prompting ou le finetuning.
4. Tracer la **distribution des appels** d'outils.

**Ce qu'on observe (Chameleon) :**
- des **tâches** différentes demandent des outils différents (ScienceQA utilise beaucoup la recherche de connaissances) ;
- des **modèles** différents ont des **préférences** différentes (GPT-4 utilise plus d'outils que ChatGPT).

**Et si l'agent créait ses propres outils ?**
- **Chameleon** étudie les **transitions** entre outils : si deux outils sont souvent utilisés ensemble, on peut les fusionner.
- **Voyager** utilise un **gestionnaire de compétences** : chaque nouvelle compétence (un programme) qui fonctionne est ajoutée à une bibliothèque réutilisable.

---

## 2.4 Les modes d'échec et l'évaluation des agents

> 🎯 **Évaluer, c'est détecter les échecs.**
> Méthode : identifier les **modes d'échec** et mesurer leur **fréquence**.

### ❌ Échecs de planification

**1. Mauvaise utilisation d'outil (le cas le plus fréquent)**

| Type d'erreur | Exemple |
|---|---|
| Outil invalide | Appeler `bing_search` qui n'existe pas dans l'inventaire |
| Bon outil, paramètres invalides | `lbs_to_kg` appelé avec 2 paramètres au lieu d'1 |
| Bon outil, mauvaises valeurs | `lbs = 100` au lieu de `120` |

**2. Objectif non atteint**
> 🧳 Voyage San Francisco → **Hanoï**, 5 000 $ : l'agent planifie vers **Hô Chi Minh-Ville**, ou dépasse le budget.

> ⏰ **Contrainte souvent oubliée : le temps.** Une demande de subvention terminée après la date limite ne sert à rien.

**3. Erreur de réflexion**
> 🏨 Répartir 50 personnes dans 30 chambres : l'agent en place 40 et **affirme** avoir terminé.

**Comment mesurer ?** On crée un jeu de tests (tâche, inventaire d'outils), on génère K plans par tâche, et on calcule :
- le % de plans valides ;
- le nombre moyen de tentatives pour obtenir un plan valide ;
- le % d'appels d'outils valides ;
- la fréquence de chaque type d'erreur.

On analyse ensuite : **quels types de tâches** échouent ? **quels outils** posent problème ?

### 🔧 Échecs d'outils

Le bon outil est appelé, mais **le résultat est faux** :
- l'outil lui-même se trompe (légende d'image fausse, SQL incorrect) ;
- erreur de **traduction** du plan en commandes ;
- **outil manquant** (pas d'accès internet pour obtenir un cours de bourse).

> ✅ **Bonnes pratiques** : tester chaque outil **séparément**, **afficher** chaque appel et son résultat, et observer les experts métier pour savoir quels outils **manquent**.

### 🐢 Efficacité

Un agent peut réussir… de manière inefficace. À suivre :
- nombre moyen d'**étapes** par tâche ;
- **coût** moyen par tâche ;
- **durée** de chaque action (lesquelles sont lentes ou chères ?).

> 💡 **Attention aux comparaisons avec un humain** : visiter 100 pages web est long pour un humain, trivial pour un agent qui les ouvre toutes en même temps.

---

# Partie 3 — La mémoire

## 3.1 Pourquoi la mémoire ?

Le RAG et les agents manipulent **beaucoup d'informations**, souvent plus que la limite de contexte. Un agent doit retenir des instructions, des exemples, des plans, des résultats d'outils, des réflexions…

## 3.2 Les trois types de mémoire

| Mémoire | Où ? | Caractéristiques | 🧍 Chez l'humain |
|---|---|---|---|
| **Connaissances internes** | Dans les poids du modèle | Disponibles partout, ne changent qu'en réentraînant | Savoir respirer |
| **Mémoire à court terme** | Le contexte | Rapide, mais **limitée**, ne persiste pas entre les tâches | Le prénom de la personne qu'on vient de rencontrer |
| **Mémoire à long terme** | Sources externes (RAG) | Persistante, modifiable **sans toucher au modèle** | Livres, notes, ordinateur |

> 🎯 **Quelle mémoire pour quelle information ?**
> - utile à **toutes** les tâches → **connaissances internes** (entraînement ou finetuning) ;
> - utile **rarement** → **mémoire à long terme** ;
> - utile **maintenant** → **mémoire à court terme**.

## 3.3 Ce que la mémoire apporte

1. **Gérer le trop-plein** d'informations pendant une session.
2. **Conserver l'information entre les sessions**. Un coach IA à qui il faut raconter sa vie à chaque fois est inutile. S'il se souvient que vous avez adoré *Le Problème à trois corps*, il vous recommandera des livres similaires.
3. **Rester cohérent** : se souvenir de ses réponses précédentes pour noter une blague de la même façon deux fois.
4. **Préserver la structure des données** : stocker des prospects dans un tableur, une liste d'actions dans une file d'attente…

## 3.4 Comment gérer la mémoire ?

Un système de mémoire a deux fonctions :
- la **gestion** : quoi garder en mémoire courte, quoi envoyer en mémoire longue ;
- la **récupération** : retrouver l'information utile en mémoire longue (comme le RAG).

> 💡 **Le partage du contexte** : si l'on réserve 30 % du contexte aux informations récupérées en mémoire longue, la mémoire courte dispose de 70 %. Au-delà, le surplus part en mémoire longue.

**Les stratégies de gestion :**

| Stratégie | Principe | Limite |
|---|---|---|
| **FIFO** (premier entré, premier sorti) | On retire les messages les plus anciens | ⚠️ Les premiers messages contiennent souvent **l'objectif** de la conversation ! |
| **Résumé** | Résumer la conversation (et suivre les entités nommées) | Peut perdre des détails |
| **Résumé + classifieur** (Bae et al.) | Combiner le résumé et les informations clés qu'il a oubliées | Plus complexe |
| **Réflexion** (Liu et al.) | Après chaque action : insérer, fusionner ou **remplacer** une information obsolète | Plus coûteux |

> 🤔 **En cas d'informations contradictoires** : garder la plus récente ? Laisser un juge IA trancher ? Cela dépend du cas. Les contradictions peuvent **embrouiller** l'agent… ou lui donner **plusieurs points de vue**.

---

# 🎓 À retenir

**Sur le RAG**
- Il construit un **contexte propre à chaque requête**, à partir de sources externes.
- Il ne disparaîtra pas avec les longs contextes : il est **plus efficace et moins cher**.
- **Le retriever fait tout** : par termes (BM25, rapide et solide) ou par embeddings (plus puissant, plus cher). En production, on combine les deux en **recherche hybride**.
- Les leviers d'optimisation : **chunking**, **reranking**, **réécriture de requête**, **recherche contextuelle**.

**Sur les agents**
- Un agent = **environnement + outils**, avec l'IA comme **planificateur**.
- Le RAG est un **cas particulier d'agent** (le retriever est un outil).
- Les outils servent à **enrichir les connaissances**, **étendre les capacités** et **agir** (écriture).
- **Séparer planification et exécution**, et ajouter de la **réflexion** (ReAct, Reflexion).
- Plus l'agent est autonome, plus ses échecs peuvent être **graves** : sécurité et humain dans la boucle sont indispensables.
- On l'évalue sur la **planification**, les **outils** et l'**efficacité**.

**Sur la mémoire**
- Trois niveaux : **interne**, **court terme**, **long terme**.
- Elle permet la **personnalisation**, la **cohérence** et la gestion du **trop-plein d'information**.

> ➡️ **La suite** : le RAG et les agents agissent uniquement sur l'**entrée** du modèle. Le chapitre 7 explique comment **modifier le modèle lui-même** (finetuning).
