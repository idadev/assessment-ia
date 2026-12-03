# Chapitre 10 — Architecture d'une application IA et feedback utilisateur

> **En une phrase :** ce chapitre montre comment assembler toutes les techniques vues dans le livre pour construire un vrai produit IA, puis comment récolter (et bien interpréter) le feedback des utilisateurs pour l'améliorer en continu.

Le chapitre se divise en **deux grandes parties** :

1. 🏗️ **L'architecture** : partir du plus simple et ajouter des briques une à une.
2. 💬 **Le feedback utilisateur** : quoi collecter, quand, comment, et quels pièges éviter.

---

## Partie 1 — Construire l'architecture pas à pas

### 🟢 Le point de départ : l'architecture minimale

```
Utilisateur → Requête → API du modèle → Réponse → Utilisateur
```

- Pas de contexte enrichi, pas de garde-fous, pas d'optimisation.
- « API du modèle » couvre à la fois les API tierces (OpenAI, Google, Anthropic…) et les modèles auto-hébergés.

À partir de là, on ajoute des composants **au fil des besoins**. L'ordre ci-dessous est celui qu'on observe le plus souvent en production, mais **chaque équipe doit suivre l'ordre qui a du sens pour elle**.

| Étape | Brique ajoutée | Objectif |
|:---:|---|---|
| 1 | Enrichissement du contexte | Donner au modèle les bonnes informations |
| 2 | Garde-fous (guardrails) | Protéger le système et les utilisateurs |
| 3 | Routeur + passerelle (gateway) | Gérer plusieurs modèles, sécuriser |
| 4 | Caches | Réduire latence et coûts |
| 5 | Patterns agentiques | Boucles, actions d'écriture, logique complexe |
| ➕ | Monitoring & observabilité | Détecter et comprendre les pannes |
| ➕ | Orchestration | Chaîner toutes les briques |

---

### Étape 1 — Enrichir le contexte

💡 **Idée clé :** la construction du contexte, c'est le *feature engineering* des modèles de fondation.

- Sources possibles : recherche de texte, d'images, de données tabulaires (RAG), ou **outils** (recherche web, météo, actualités…).
- Presque tous les fournisseurs d'API le proposent (upload de fichiers, tool use)…
- … mais avec des **limites différentes** : nombre et type de documents, taille des chunks, algorithmes de recherche, exécution parallèle ou non des fonctions, tâches longues, etc.

👉 Une solution RAG spécialisée accepte autant de documents que la base vectorielle peut en contenir ; une API générique n'en accepte souvent qu'une poignée.

---

### Étape 2 — Mettre des garde-fous

On les place **partout où il y a une exposition au risque**. Deux familles :

#### 🔒 Garde-fous en entrée

Ils protègent contre deux risques :

1. **Fuite d'informations privées** vers des API externes. Par exemple :
   - un employé colle un secret d'entreprise dans un prompt ;
   - un développeur met des politiques internes dans le prompt système ;
   - un outil récupère des données privées et les injecte dans le contexte.
2. **Prompts malveillants** qui compromettent le système (voir chapitre 5).

**Comment faire ?** Utiliser des outils de détection de données sensibles (numéros d'identité, téléphones, comptes bancaires, visages, mots-clés liés à la propriété intellectuelle).

Si une donnée sensible est détectée, deux options :
- ❌ bloquer toute la requête ;
- 🎭 **masquer** la donnée (ex. `[PHONE NUMBER]`), puis la **démasquer** dans la réponse grâce à un dictionnaire inverse.

> ⚠️ Le risque ne peut jamais être totalement éliminé, seulement réduit.

#### 🛡️ Garde-fous en sortie

Deux rôles : **détecter** les échecs et **définir la politique** pour chaque type d'échec.

| Catégorie | Exemples d'échecs |
|---|---|
| **Qualité** | JSON invalide, hallucinations, réponse tout simplement mauvaise |
| **Sécurité** | Contenu toxique, fuite d'infos sensibles, déclenchement d'exécution de code, risque pour l'image de marque |

📌 Ne pas oublier de mesurer le **taux de faux refus** : un système trop prudent frustre les utilisateurs légitimes.

**Politiques de gestion :**
- 🔁 **Réessayer** : les modèles étant probabilistes, un nouvel essai peut suffire. Inconvénient : latence et coût.
- ⚡ **Appels en parallèle** : envoyer la requête deux fois en même temps et garder la meilleure réponse (plus d'appels, mais latence maîtrisée).
- 🙋 **Basculer vers un humain** : sur mots-clés, détection de colère par analyse de sentiment, ou après un certain nombre d'échanges.

#### ⚖️ Les compromis à connaître

- **Fiabilité vs latence** : certaines équipes renoncent aux garde-fous pour rester rapides.
- **Streaming** : difficile d'évaluer une réponse partielle → du contenu dangereux peut s'afficher avant d'être bloqué.
- **Auto-hébergé vs API tierce** : les API tierces fournissent déjà des garde-fous ; l'auto-hébergement réduit le besoin de garde-fous en entrée (rien ne sort de chez vous).

Outils prêts à l'emploi : Purple Llama (Meta), NeMo Guardrails (NVIDIA), PyRIT et content filters (Azure), Perspective API, API de modération d'OpenAI.

---

### Étape 3 — Ajouter un routeur et une passerelle

#### 🧭 Le routeur

Au lieu d'un seul modèle pour tout, on oriente chaque requête vers **la solution la plus adaptée**.

**Avantages :**
- des modèles **spécialisés** (ex. support technique vs facturation) ;
- des **économies** : les requêtes simples vont vers des modèles moins chers.

**Comment ça marche ?** Un **classifieur d'intention** prédit ce que veut l'utilisateur.

Exemple pour un chatbot de support :
- réinitialiser un mot de passe → page FAQ ;
- erreur de facturation → opérateur humain ;
- problème technique → chatbot spécialisé dépannage.

**Bonus du classifieur :**
- refuser poliment les sujets hors périmètre **sans gaspiller un appel d'API** ;
- détecter les requêtes ambiguës et demander une clarification (« Freezing » : geler le compte ou parler de la météo ?).

Autres types de routeurs : **prédicteur de prochaine action** pour un agent (interpréteur de code ou recherche web ?), choix de la source dans la mémoire.

📌 Les routeurs doivent être **rapides et peu coûteux** (petits modèles type BERT, GPT-2, ou classifieurs entraînés from scratch).

📌 Pattern le plus courant : **routage → récupération → génération → scoring**.

#### 🚪 La passerelle (model gateway)

Une **couche intermédiaire** qui offre une interface unifiée vers tous les modèles.

| Fonction | Bénéfice |
|---|---|
| Interface unifiée | Si une API change, on ne modifie que la passerelle |
| Contrôle d'accès | Plus besoin de distribuer les clés d'API de l'organisation |
| Gestion des coûts | Suivi et limitation des appels |
| Fallback | Bascule vers un autre modèle en cas de panne ou de rate limit |
| Point central | Idéal pour load balancing, logs, analytics, voire cache et garde-fous |

Exemples : Portkey, MLflow AI Gateway, Wealthsimple LLM Gateway, TrueFoundry, Kong, Cloudflare.

---

### Étape 4 — Réduire la latence avec des caches

On parle ici de **cache système** (le KV cache et le prompt cache sont traités au chapitre 9).

#### 🎯 Cache exact

- On ne réutilise une réponse que si la requête est **strictement identique**.
- Aussi utile pour éviter des recherches vectorielles redondantes.
- Particulièrement intéressant pour les requêtes longues (chain-of-thought, SQL, recherche web).
- Stockage : mémoire, Redis, PostgreSQL… avec une **politique d'éviction** (LRU, LFU, FIFO).
- À ne **pas** mettre en cache : requêtes propres à un utilisateur (« où en est ma commande ? ») ou dépendantes du temps (« quel temps fait-il ? »).

> ⚠️ **Danger de fuite :** si une réponse générée avec les données de l'utilisateur X est mise en cache comme une réponse générique, l'utilisateur Y pourrait la recevoir… avec les infos de X.

#### 🧠 Cache sémantique

- On réutilise une réponse si la nouvelle requête est **sémantiquement proche** (« capitale du Vietnam » ≈ « ville capitale du Vietnam »).
- Fonctionnement : embedding de la requête → recherche vectorielle → si la similarité dépasse un seuil, on renvoie la réponse en cache.

| ✅ Pour | ❌ Contre |
|---|---|
| Meilleur taux de hit | Dépend d'embeddings, d'une recherche vectorielle et d'un seuil fiables |
| Économies potentielles | Seuil difficile à régler |
| | Risque de renvoyer une mauvaise réponse |
| | La recherche vectorielle elle-même coûte du temps et du calcul |

👉 À n'adopter que si le **taux de hit est élevé**, et après avoir évalué les risques.

---

### Étape 5 — Ajouter des patterns agentiques

- Le flux n'est plus forcément séquentiel : **boucles, exécution parallèle, branches conditionnelles**.
- Exemple : le système juge sa réponse incomplète, relance une recherche, puis régénère.
- **Actions d'écriture** : envoyer un e-mail, passer une commande, lancer un virement…
  - 🚀 rendent le système bien plus capable ;
  - ⚠️ l'exposent à beaucoup plus de risques → **à accorder avec la plus grande prudence**.

> Plus le système est complexe, plus il a de points de défaillance… d'où l'importance de la section suivante.

---

### 🔭 Monitoring et observabilité

💡 L'observabilité doit être pensée **dès la conception**, pas ajoutée après coup.

**Monitoring vs observabilité :**
- *Monitoring* : on surveille les sorties externes, sans garantie qu'elles expliquent le problème interne.
- *Observabilité* : on instrumente le système pour pouvoir **déduire son état interne** à partir des logs et métriques, sans redéployer de code.

**Trois indicateurs issus du DevOps :**

| Sigle | Signification | Question posée |
|---|---|---|
| **MTTD** | Mean Time To Detection | Combien de temps pour détecter un incident ? |
| **MTTR** | Mean Time To Response | Combien de temps pour le résoudre ? |
| **CFR** | Change Failure Rate | Quel % de déploiements nécessite un correctif ou un rollback ? |

#### 📊 Les métriques

> Une métrique n'est pas un but en soi : elle sert à **détecter un problème** ou **repérer une opportunité**.

👉 On part des **modes de défaillance** à détecter, puis on conçoit les métriques.

Ce qu'on peut suivre :
- **Format** : taux de JSON invalide, et combien sont facilement réparables.
- **Qualité** : cohérence factuelle, concision, créativité… (souvent via des juges IA).
- **Sécurité** : toxicité, données sensibles, déclenchement des garde-fous, taux de refus, requêtes anormales.
- **Signaux conversationnels** : générations interrompues, nombre de tours par conversation, longueur des entrées/sorties, diversité des tokens.
- **Par composant** : pertinence et précision du contexte pour le RAG, stockage et temps de requête pour la base vectorielle.
- **Latence** : TTFT (temps jusqu'au premier token), TPOT (temps par token), latence totale.
- **Coûts** : nombre de requêtes, volume de tokens, requêtes par seconde (rate limits).

📌 Corréler ces métriques à la **métrique « étoile du nord »** du business (utilisateurs actifs, durée de session, abonnements).
📌 Pouvoir les **découper** par utilisateur, release, version de prompt, période…

#### 📝 Logs et traces

- **Métriques** = agrégées → disent *qu'il* y a un problème.
- **Logs** = journal d'événements → disent *ce qui* s'est passé.
- **Traces** = événements reliés → montrent *le chemin complet* d'une requête à travers le système.

**Règle d'or : tout logger.** Configuration, nom du modèle, paramètres d'échantillonnage, template de prompt, requête, prompt final, sorties intermédiaires, appels d'outils…

📌 Inspecter manuellement les données de production **chaque jour** : notre perception de ce qu'est une bonne réponse évolue au contact des vraies données.

#### 🌊 Détection des dérives (drift)

Trois sources de changement à surveiller :
1. **Prompt système modifié** à votre insu (template mis à jour, typo corrigée par un collègue).
2. **Comportement des utilisateurs** qui s'adaptent à l'outil (ex. ils apprennent à demander des réponses plus courtes).
3. **Modèle sous-jacent mis à jour** par le fournisseur sans prévenir (des écarts de performance notables ont été observés entre versions d'une même API).

---

### 🎼 Orchestration du pipeline IA

Un **orchestrateur** définit comment les composants travaillent ensemble. Il fonctionne en deux temps :

1. **Définition des composants** : modèles, sources de données, outils, outils d'évaluation.
2. **Chaînage** : la composition des étapes, par exemple :
   1. traiter la requête brute ;
   2. récupérer les données pertinentes ;
   3. construire le prompt ;
   4. générer la réponse ;
   5. évaluer la réponse ;
   6. si elle est bonne → l'utilisateur ; sinon → un humain.

📌 Pour la latence : paralléliser ce qui peut l'être (ex. routage et suppression des PII en même temps).

Outils : LangChain, LlamaIndex, Flowise, Langflow, Haystack.

> 💡 **Conseil :** commencer **sans** orchestrateur. Il ajoute de la complexité et peut masquer des détails critiques, ce qui rend le débogage plus difficile.

**Critères pour choisir un orchestrateur :**
- intégration et extensibilité ;
- support des pipelines complexes (branches, parallélisme, gestion d'erreurs) ;
- facilité d'utilisation, performance (pas d'appels cachés !) et passage à l'échelle.

---

## Partie 2 — Le feedback utilisateur

### 🎯 Pourquoi c'est crucial pour l'IA

- Le feedback sert à **évaluer** et à **orienter** le développement…
- … mais en IA, c'est aussi une **donnée propriétaire** qui alimente le **data flywheel** : plus d'utilisateurs → plus de données → meilleurs modèles → plus d'utilisateurs.
- Usages : **évaluation**, **entraînement** des futurs modèles, **personnalisation**.

> ⚠️ Le feedback, ce sont des **données utilisateur** : respect de la vie privée et transparence sur leur usage.

---

### 🗣️ Extraire le feedback conversationnel

| Type | Définition | Points forts | Points faibles |
|---|---|---|---|
| **Explicite** | 👍/👎, étoiles, « Avons-nous résolu votre problème ? » | Facile à interpréter | Rare, demande un effort, biais de réponse |
| **Implicite** | Déduit des actions de l'utilisateur | Abondant | Bruité, difficile à interpréter |

L'interface conversationnelle permet à l'utilisateur de donner du feedback **naturellement**, comme dans une discussion. Exemple : face à trois hôtels proposés, répondre « Il n'y a rien sous 200 $ ? » révèle une sensibilité au prix… et que l'assistant n'a pas encore bien cerné la personne.

#### 💬 Feedback en langage naturel (contenu des messages)

- **Arrêt prématuré** : génération stoppée, application quittée, agent laissé sans réponse → mauvais signe.
- **Correction d'erreur** : « Non, … », « Je voulais dire… », reformulation, correction ciblée (« Bill est le suspect, pas la victime »).
- **Demande de confirmation** : « Tu es sûr ? », « Montre-moi les sources » → manque de détails ou de confiance.
- **Modification directe** de la réponse (ex. code corrigé) → signal très fort, et **donnée de préférence** gratuite : (réponse originale = perdante, réponse éditée = gagnante).
- **Plaintes** : réponse fausse, hors sujet, trop longue, pas assez détaillée… (le dataset FITS montre que la catégorie la plus fréquente est la **reformulation de la demande**, avec environ 27 % des cas).
- **Sentiment** : frustration, « Pfff »… Une conversation qui commence en colère et finit bien a sans doute résolu le problème.
- **Taux de refus du modèle** : « Désolé, je ne peux pas… » → utilisateur probablement mécontent.

#### 🖱️ Autres signaux (actions de l'utilisateur)

- **Régénération** : insatisfaction… ou simple envie de comparer (fréquent en création). Signal plus fort avec une facturation à l'usage.
- **Organisation des conversations** :
  - supprimer → plutôt mauvais signe (sauf conversation gênante) ;
  - renommer → bonne conversation, mais mauvais titre auto-généré.
- **Longueur de conversation** : positive pour un compagnon IA, négative pour un support client.
- **Diversité du dialogue** : conversation longue mais répétitive → l'utilisateur tourne en rond.

📌 Un même signal peut être ambigu (partager une conversation = elle est utile… ou elle contient une erreur flagrante). **Étudiez vos utilisateurs** et **combinez les signaux**.

---

### 🧩 Concevoir la collecte de feedback

#### ⏰ Quand demander ?

Tout au long du parcours, de façon **non intrusive**. Moments particulièrement utiles :

1. **Au début** : pour calibrer (scan du visage, niveau de langue…). À rendre **optionnel** sauf si indispensable.
2. **Quand ça se passe mal** : permettre de signaler, régénérer, changer de modèle, éditer, ou passer à un humain. Exemple : l'**inpainting** en génération d'image (sélectionner une zone et décrire la correction).
3. **Quand le modèle hésite** : proposer deux options côte à côte (ex. résumé court vs détaillé), ou demander « Est-ce la même personne ? » comme Google Photos.
4. **Quand ça se passe bien ?** Débat ouvert :
   - Apple déconseille de demander du feedback positif (les bons résultats doivent être la norme) ;
   - d'autres y voient un moyen d'identifier les fonctionnalités adorées → solution : ne demander qu'à **une petite fraction** des utilisateurs (attention aux biais si l'échantillon est trop petit).

#### 🛠️ Comment demander ?

Le feedback doit **s'intégrer au flux de travail**, être facile à donner… et facile à ignorer.

**Bons exemples :**
- **Midjourney** : 4 images → *upscale* (signal positif fort), *variations* (signal positif plus faible), *régénérer* (aucune ne convient… ou curiosité).
- **GitHub Copilot** : suggestion en gris → Tab pour accepter, continuer à taper pour ignorer. Les deux sont du feedback.

**Le défi des applis autonomes** (ChatGPT, Claude) : non intégrées au flux de travail, elles ne savent pas si l'e-mail généré a vraiment été envoyé, contrairement à Gmail.

**Bonnes pratiques :**
- ✅ Collecter le **contexte** autour du feedback (5 à 10 derniers tours), avec le consentement de l'utilisateur.
- ✅ **Expliquer** comment le feedback est utilisé → les utilisateurs en donnent plus et de meilleure qualité.
- ❌ Ne pas demander l'impossible (choisir entre deux réponses mathématiques qu'on ne comprend pas → prévoir « Je ne sais pas »).
- ✅ Des icônes et infobulles claires : un formulaire mal conçu (emoji en colère placé à la place des 5 étoiles) produit du bruit.
- 🤔 **Privé ou public ?** Les utilisateurs sont plus francs en privé (après que X a masqué les likes, leur nombre aurait augmenté), mais le privé réduit la découvrabilité et l'explicabilité.

---

### ⚠️ Les limites du feedback

#### Les biais

| Biais | Description | Parade |
|---|---|---|
| **Indulgence** | Noter plus positivement que mérité (pour éviter un formulaire de justification, par politesse…) | Regarder la distribution ; remplacer les chiffres par des libellés descriptifs |
| **Aléatoire** | Cliquer au hasard par manque de motivation | Réduire l'effort demandé |
| **Position** | Le premier choix est plus cliqué | Randomiser l'ordre ou modéliser l'effet de position |
| **Préférence** | Préférer la réponse la plus longue, ou la dernière vue (récence) | Inspecter et corriger lors de l'analyse |

📌 Exemple : chez Uber en 2015, la note moyenne des chauffeurs était de 4,8. Le système restait utile pour distinguer les bons des mauvais chauffeurs.

#### 🔄 La boucle de rétroaction dégénérée

> On n'obtient du feedback que sur **ce qu'on montre**.

- Les prédictions influencent le feedback, qui influence le modèle suivant → les **biais initiaux s'amplifient**.
- Exemple : la vidéo A, à peine mieux classée que B, reçoit plus de clics, monte encore… et B disparaît (*biais de popularité*, *bulle de filtre*).
- Exemple : quelques fans de chats → plus de chats → plus de fans de chats → l'application devient un « paradis félin ». Le même mécanisme peut amplifier racisme, sexisme ou contenus explicites.
- **Sycophantie** : un modèle entraîné sur le feedback humain apprend à dire ce que l'utilisateur veut entendre, plutôt que ce qui est exact.

> 💡 Le feedback est précieux, mais utilisé sans discernement, il peut **détruire votre produit**.

---

## 🧾 À retenir

1. **Commencer simple** et ajouter des briques (contexte, garde-fous, routeur/passerelle, cache, agents) **selon les besoins réels**.
2. Chaque brique apporte capacité, sécurité ou vitesse… **et de nouveaux modes de défaillance**.
3. L'**observabilité** se conçoit dès le départ : métriques pour détecter, logs pour comprendre, traces pour localiser.
4. Commencer **sans orchestrateur** pour garder la maîtrise du système.
5. Le **feedback utilisateur** est un avantage compétitif (data flywheel), surtout s'il est **implicite et intégré** au flux de travail.
6. Le feedback est **biaisé** : l'analyser avant d'agir, et se méfier des boucles dégénérées et de la sycophantie.
7. L'ingénierie IA se rapproche du **produit** : la conception du feedback n'est plus seulement l'affaire des PM.
8. La plupart des problèmes d'IA sont des **problèmes de système** : il faut savoir prendre du recul et regarder l'ensemble.
