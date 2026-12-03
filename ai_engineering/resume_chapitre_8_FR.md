# Chapitre 8 — L'ingénierie des données (*Dataset Engineering*)

*Résumé didactique*

---

## 🧭 Avant de commencer : de quoi parle ce chapitre ?

> 💡 **L'idée clé**
> **La qualité d'un modèle dépend de la qualité de ses données d'entraînement.**
> La meilleure équipe de ML du monde, avec une puissance de calcul infinie, ne pourra pas finetuner un bon modèle **sans données**.

**L'objectif de l'ingénierie des données** : construire le jeu de données qui permet d'entraîner le **meilleur modèle possible**, idéalement **dans le budget prévu**.

**Pourquoi c'est devenu central :**
- de moins en moins d'entreprises peuvent entraîner un modèle de zéro. **Les données deviennent leur avantage concurrentiel** ;
- la gestion des données n'est plus une tâche secondaire : il existe désormais des **rôles dédiés** (annotateurs, créateurs de jeux de données, ingénieurs qualité des données).

> 📊 **Un chiffre parlant** : pour GPT-3, **2 personnes** étaient créditées pour le travail sur les données. Pour GPT-4, **80**, sans compter les annotateurs sous-traités !

**Plan du chapitre**

| Partie | Question |
|---|---|
| 1. La curation | De quelles données a-t-on besoin ? En quelle quantité ? Qu'est-ce que la qualité ? |
| 2. L'acquisition et l'annotation | Où trouver les données ? Comment les annoter ? |
| 3. L'augmentation et la synthèse | Comment **générer** des données ? |
| 4. Le traitement | Comment inspecter, dédupliquer, nettoyer et formater ? |

> ⚠️ Ces étapes ne sont **pas linéaires** : on fait souvent des allers-retours.
> 💬 L'auteure le dit sans détour : malgré les outils et les bonnes pratiques, les données, c'est surtout **« du labeur, des larmes et de la sueur »**.

> 📝 Le chapitre se concentre sur les données de **post-entraînement** (finetuning), les plus utiles aux développeurs d'applications, avec quelques leçons tirées du pré-entraînement.

---

### 🔄 Encadré : l'IA centrée sur les données

| IA centrée sur le **modèle** | IA centrée sur les **données** |
|---|---|
| Améliorer les **modèles** : nouvelles architectures, plus grande taille, nouvelles techniques d'entraînement | Améliorer les **données** : nouvelles techniques de traitement, jeux de données de qualité |
| *« Avec le même jeu de données (ImageNet), qui entraîne le meilleur modèle ? »* | *« Avec le même modèle, qui construit le meilleur jeu de données ? »* |

> 🏆 Les compétitions centrées sur les données se multiplient : le concours d'**Andrew Ng** (2021), **DataComp** (2023-2024), DataPerf, dcbench…

> 💡 En réalité, les vrais progrès demandent d'investir **dans les deux**.

---

# Partie 1 — La curation des données

## 1.1 Quelles données vous faut-il ?

> 🎯 **Principe** : les données d'entraînement doivent **montrer les comportements** que vous voulez apprendre au modèle.

**Le format dépend du type d'entraînement :**

| Type d'entraînement | Format des données |
|---|---|
| Finetuning auto-supervisé | Séquences de texte |
| Finetuning d'instructions | (instruction, réponse) |
| Finetuning par préférence | (instruction, réponse gagnante, réponse perdante) |
| Modèle de récompense | Format de préférence, **ou** ((instruction, réponse), score) |

### 🧩 Deux comportements particulièrement difficiles à enseigner

**① Le raisonnement étape par étape (*Chain-of-Thought*)**

Pour apprendre au modèle à raisonner étape par étape, il faut des réponses **qui raisonnent étape par étape** dans les données.

> 📈 Ajouter des réponses CoT aux données de finetuning **double presque** la précision sur certaines tâches (Chung et al.).

> 🍎 **Comparez :**
> - **Sans CoT** : *« Point d'ébullition de l'azote ? »* → *« -320,4 °F »*
> - **Avec CoT** : *« La cantine avait 23 pommes, en a utilisé 20 et en a acheté 6. Combien en reste-t-il ? »* → *« Elle avait 23 pommes. Elle en a utilisé 20, donc 23 − 20 = 3. Elle en a acheté 6, donc 3 + 6 = 9. »*
>
> 👉 Rédiger un raisonnement complet demande bien plus de travail. Les jeux de données CoT sont donc **plus rares**.

**② L'utilisation d'outils**

- On fait souvent appel à des **experts métier** (ex. de vrais assistants personnels pour entraîner un assistant IA).
- ⚠️ Quand on leur demande d'expliquer comment ils travaillent, les humains **oublient des étapes**. Il vaut mieux les **observer**.
- ⚠️ **Ce qui est efficace pour un humain ne l'est pas forcément pour une IA** :

  > 🔍 Pour chercher une information, un humain ouvre un navigateur, tape la requête et clique sur chaque résultat. Une IA envoie la requête à une API et **traite tous les résultats d'un coup**.
  >
  > 👉 D'où l'usage fréquent de **simulations** et de données **synthétiques**.

- Les données d'outils demandent parfois un **format spécial** : l'IA peut envoyer plusieurs messages par tour (un à l'interpréteur de code, un à l'utilisateur). Llama 3 a conçu un format multi-messages avec des en-têtes source/destination.

### 💬 Un tour ou plusieurs tours ?

| Données à un tour | Données multi-tours |
|---|---|
| Répondre à **une** instruction | Apprendre à **résoudre une tâche** en plusieurs échanges (clarifier, corriger…) |
| ✅ Plus simples, plus faciles à obtenir | ❌ Demandent des scénarios conçus exprès |

### 🗑️ Curer, c'est aussi **retirer** des données

> 🤖 **Exemple** : des utilisateurs se plaignent que le chatbot est **arrogant**. Quand on lui demande de vérifier un fait, il ajoute *« c'est correct, mais le style pourrait être amélioré »*, puis réécrit le texte sans qu'on le lui demande.
>
> 🔎 On trouve dans les données d'entraînement **des exemples de suggestions non demandées**.
>
> ✅ **Solution** : les **retirer**, et ajouter des exemples de vérification **sans réécriture superflue**.

---

## 1.2 Les trois critères d'or : qualité, couverture, quantité

> 🍳 **L'analogie de la cuisine**
> Entraîner un modèle, c'est cuisiner, et les données sont les **ingrédients**.
> - **Qualité** = la qualité des ingrédients (avec des produits avariés, pas de bon plat).
> - **Couverture** = le bon **mélange** d'ingrédients (ni trop, ni trop peu de sucre).
> - **Quantité** = **combien** d'ingrédients il vous faut.

---

### ⭐ A. La qualité

> 🎯 **Un peu de données de qualité vaut mieux que beaucoup de données bruitées.**

| Preuve | Résultat |
|---|---|
| **Yi** (Young et al., 2024) | **10 000** instructions soignées battent **des centaines de milliers** d'instructions bruitées |
| **LIMA** (Zhou et al., 2023) | Llama 65B finetuné sur **1 000** exemples soignés : réponses équivalentes ou préférées à GPT-4 dans **43 %** des cas. Mais moins robuste qu'un produit commercial |
| **Llama 3** | Les données humaines sont **plus sujettes aux erreurs et aux incohérences**, surtout sur les règles de sécurité nuancées. L'équipe a développé des outils d'annotation **assistés par IA** |

**Qu'est-ce que des données « de qualité » ?**

> 💡 **Réponse courte** : des données qui vous aident à faire votre travail **efficacement et de façon fiable**.

**Réponse longue, en six caractéristiques :**

| Caractéristique | Signification | Exemple |
|---|---|---|
| 🎯 **Pertinentes** | En lien avec la tâche | Des textes de loi du XIXᵉ siècle sont inutiles pour le droit actuel… mais parfaits pour étudier le droit du XIXᵉ |
| 📐 **Alignées sur la tâche** | Les annotations correspondent aux exigences | Tâche factuelle → annotations exactes. Tâche créative → annotations créatives. Réponse concise attendue → annotations concises |
| 🔁 **Cohérentes** | Entre exemples et entre annotateurs | Deux dissertations notées 3/5 doivent avoir une qualité comparable |
| 🧹 **Bien formatées** | Conformes au format attendu | Retirer les balises HTML, les espaces superflus, les incohérences de casse ou de format numérique |
| 🦄 **Suffisamment uniques** | Peu de doublons | Les doublons créent des biais et de la contamination |
| ⚖️ **Conformes** | Respectent les règles internes et la loi | Pas de données personnelles si c'est interdit |

> 📝 L'auteure parle d'« alignées » plutôt que d'« exactes » : selon la tâche, la réponse **exacte** n'est pas toujours celle que veut l'utilisateur.

> ✅ Une **bonne grille d'annotation** est indispensable pour obtenir des données à la fois **alignées** et **cohérentes**.

---

### 🌈 B. La couverture (ou diversité)

> 🎯 Les données doivent couvrir **toute la gamme des problèmes** que le modèle devra résoudre, **et toutes les façons** dont les utilisateurs les formulent.

**Exemples :**
- certains utilisateurs écrivent des instructions **détaillées**, d'autres **courtes** : il faut les deux ;
- les requêtes contiennent souvent des **fautes de frappe** : il faut des exemples avec des fautes ;
- l'application gère plusieurs **langages de programmation** : il faut tous ceux qui comptent pour vos utilisateurs.

**Chaque application a ses propres axes de diversité :**

| Application | Diversité **inutile** | Diversité **essentielle** |
|---|---|---|
| Traducteur français → anglais | Les langues | Les sujets, longueurs, registres |
| Chatbot de recommandation international | Les domaines | Les langues et les cultures |

> ⚠️ Plus n'est pas toujours mieux : ajouter des données **trop hétérogènes** peut **dégrader** les performances (*« The Data Addition Dilemma »*, 2024).

#### 🦙 Le cas Llama 3

> 💡 Meta l'affirme : l'architecture de Llama 3 change peu par rapport aux versions précédentes. Les gains viennent **surtout de la qualité et de la diversité des données**, et de l'échelle.

**Le mélange de domaines change selon la phase d'entraînement :**

| Domaine | Pré-entraînement | Finetuning supervisé | Finetuning par préférence |
|---|---|---|---|
| Connaissances générales | 50 % | 52,66 % | **81,99 %** |
| Maths et raisonnement | **25 %** | 21,19 % | 5,89 % |
| Code | **17 %** | 14,89 % | 6,93 % |
| Multilingue | 8 % | 3,01 % | 5,19 % |
| Type examen | — | 8,14 % | — |
| Contexte long | — | 0,11 % | — |

> 🔍 **À remarquer** :
> - en pré-entraînement et en SFT, **maths + raisonnement + code ≈ la moitié** des données, bien plus que leur part sur internet. Cela confirme que le **code et les maths de qualité** renforcent le **raisonnement** ;
> - en finetuning par préférence, ils tombent à **12,82 %** : on cherche alors à refléter la **vraie distribution des préférences** des utilisateurs.

**Comment choisir le bon mélange ?**
- refléter l'**usage réel** de l'application ;
- ou **expérimenter** : Meta a entraîné de petits modèles sur chaque mélange candidat pour **prédire** les performances d'un grand modèle.

#### 🧪 Qualité vs diversité : l'expérience

> Zhou et al. (2023) ont entraîné un modèle 7B sur **3 jeux de 2 000 exemples** :
> 1. de qualité mais **peu diversifié** ;
> 2. diversifié mais de **faible qualité** ;
> 3. **diversifié ET de qualité**. 🏆
>
> 👉 Il faut **les deux**.

---

### 🔢 C. La quantité

> 💬 *« Demander combien de données il vous faut, c'est comme demander combien d'argent il vous faut. »* Ça dépend !

- **À un extrême** : un LLM peut apprendre à partir d'**un seul exemple** (Howard et Whitaker).
- **À l'autre** : certaines équipes finetunent sur **des millions** d'exemples.
- **Pour comparer** : Llama 3 a été pré-entraîné sur **16 000 milliards** de tokens, soit environ 15 milliards d'exemples de 2 000 tokens.

> 📝 **L'ossification** : avec **énormément** de données, finetuner peut être **moins bon** qu'entraîner de zéro. Le pré-entraînement **fige** les poids, qui s'adaptent moins bien. Les **petits modèles** y sont plus sensibles.

**Trois facteurs, en plus de la qualité et de la diversité :**

| Facteur | Impact |
|---|---|
| 🛠️ **La technique** | Finetuning complet : des dizaines de milliers à des millions d'exemples. **PEFT** (LoRA) : quelques centaines à quelques milliers |
| 🧩 **La complexité de la tâche** | Classer un avis positif/négatif < répondre sur des rapports financiers |
| 💪 **Le modèle de base** | Plus il est proche du but, **moins** il faut d'exemples. **Contrairement au pré-entraînement**, un gros modèle demande ici **moins** de données |

> 📊 **Expérience d'OpenAI** :
> - avec **100** exemples, les modèles plus avancés font **bien mieux** après finetuning ;
> - avec **550 000** exemples, **tous** les modèles se valent.
>
> 👉 **Peu de données → PEFT sur un modèle avancé. Beaucoup de données → finetuning complet sur un modèle plus petit.**

#### 🚦 La bonne méthode : commencer petit

> ✅ Avant d'investir dans un gros jeu de données, testez avec **un petit jeu soigné (environ 50 exemples)** :
> - c'est suffisant ? Parfait !
> - nette amélioration ? Plus de données aideront encore ;
> - **aucune** amélioration ? Un jeu plus gros fera **rarement** la différence.
>
> ⚠️ **Mais attention avant de conclure** : un échec peut venir d'autre chose (taux d'apprentissage, qualité des données, prompts). Dans la **grande majorité** des cas, on voit une amélioration dès **50 à 100 exemples**.

#### 💡 Astuce : réduire le besoin en données de qualité

Commencer par des données **moins chères**, puis affiner avec les données de qualité :

| De… | …vers | Exemple |
|---|---|---|
| Auto-supervisé | Supervisé | Documents juridiques bruts, puis paires question/réponse juridiques |
| Données moins pertinentes | Données pertinentes | Sentiment de tweets, puis sentiment d'avis produits |
| Données synthétiques | Données réelles | Rapports médicaux synthétiques, puis vrais rapports (⚠️ plus délicat à réussir) |

#### 📈 Estimer le besoin : la courbe de gain

Finetunez sur **25 %, 50 %, 100 %** de vos données et tracez la courbe :
- **pente forte** : doubler les données apportera un **gain significatif** ;
- **plateau** : doubler les données n'apportera **presque rien**.

> 📉 **Rendements décroissants** : les 1 000 premiers exemples peuvent apporter +10 points, les 1 000 suivants seulement +5.

> 🌈 **La diversité des tâches compte aussi** : passer de **9 à 282 tâches** améliore nettement les performances, puis les gains ralentissent jusqu'à 1 836 tâches (Chung et al., 2022).

> 💰 **Et le budget ?** 10 000 $ d'annotation à 2 $ l'exemple = **5 000 exemples maximum**. Et chaque dollar dépensé en données, c'est un dollar de moins pour le calcul.

---

# Partie 2 — L'acquisition et l'annotation

## 2.1 Où trouver les données ?

> 🎯 **Objectif** : un jeu de données assez **grand**, de la **qualité** et de la **diversité** voulues, en respectant la **vie privée** et la **réglementation**.

**Les sources possibles** : données publiques, données achetées, annotation, synthèse.

### 🏆 La meilleure source : votre propre application

> 💡 Les données de votre application sont **parfaitement pertinentes et alignées** : elles correspondent exactement à la distribution qui vous intéresse.
>
> 🔄 **Le volant d'inertie des données** (*data flywheel*) : utiliser les données générées par vos utilisateurs pour **améliorer le produit en continu**, ce qui attire plus d'utilisateurs, qui génèrent plus de données…
>
> 😄 L'auteure plaisante : elle a tellement entendu parler de *data flywheel* dans des présentations qu'elle se demande s'il est **légal** de lancer une startup d'IA sans le mentionner.

### 🧩 En pratique : un assemblage de sources

> 🛠️ **Exemple de construction d'un jeu (instruction, réponse) :**
> 1. Trouver un jeu public prometteur : **10 000** exemples.
> 2. Retirer les instructions de mauvaise qualité : **9 000**.
> 3. Mettre de côté les **3 000** réponses médiocres : il reste **6 000** exemples de qualité.
> 4. Réécrire à la main les 3 000 réponses : **9 000** exemples de qualité.
> 5. Le sujet X manque ? Créer des modèles d'instructions et en synthétiser **2 000** par IA.
> 6. Annoter ces 2 000 à la main : **11 000** exemples.
>
> ⚠️ **En réalité, c'est bien plus chaotique** : on réécrit la grille d'annotation, on réannote, on fait vérifier les faits par d'autres annotateurs, on s'aperçoit qu'il y a trop d'exemples par modèle et que la diversité en souffre…

### 📚 Les ressources de données publiques

| Ressource | Contenu |
|---|---|
| **Hugging Face**, **Kaggle** | Des centaines de milliers de jeux de données |
| **Google Dataset Search** | Moteur de recherche sous-estimé |
| **Data.gov**, data.gov.in | Données publiques gouvernementales |
| **ICPSR** (Univ. du Michigan) | Études en sciences sociales |
| **UCI ML Repository**, **OpenML** | Dépôts historiques |
| **AWS Open Data** | Jeux hébergés par le cloud |
| **lm-evaluation-harness** | Plus de 400 benchmarks, environ 2 000 exemples chacun, assez pour du PEFT |

> ⚠️ **Ne faites jamais entièrement confiance** à des données publiques : **inspectez-les**.
> ⚠️ **Vérifiez toujours la licence**, et l'**origine** : une partie d'un jeu sous licence commerciale peut venir d'une source qui ne l'est pas.

---

## 2.2 L'annotation

> 🎯 Le plus dur n'est pas d'annoter, c'est de **rédiger la grille d'annotation**.

**Les questions auxquelles la grille doit répondre :**
- à quoi ressemble une **bonne** réponse, et **pourquoi** ?
- une réponse peut-elle être **correcte mais inutile** ?
- quelle différence entre un **3** et un **4** ?

> 😟 **Un constat inquiétant** : beaucoup d'équipes **abandonnent l'annotation soignée** en cours de route, à cause du temps qu'elle demande, en espérant que le modèle **devinera** les bonnes réponses. Ça marche parfois… mais c'est trop risqué pour beaucoup d'applications.
>
> 📝 LinkedIn cite la grille d'annotation parmi les **parties les plus difficiles** de son pipeline d'IA.

> ✅ **Bonne nouvelle** : ces grilles sont **les mêmes** que pour les données d'évaluation (chapitre 4). Raison de plus pour investir dans l'évaluation : vos exemples d'évaluation peuvent servir de **graines** pour synthétiser de nouvelles données.

---

# Partie 3 — L'augmentation et la synthèse de données

## 3.1 Deux notions à distinguer

| **Augmentation** | **Synthèse** |
|---|---|
| Créer de nouvelles données **à partir de données réelles** | Générer des données qui **imitent** les propriétés des données réelles |
| 🐱 Retourner la photo d'un vrai chat | 🖱️ Simuler les mouvements de souris d'un bot sur une page web |

> 📝 Les deux visent à **automatiser** la création de données. L'auteure utilise souvent « synthèse » pour les deux.

> 💡 **Rien de nouveau** : en génie logiciel, des bibliothèques comme **Faker** génèrent depuis longtemps de faux noms, adresses ou numéros pour les tests. Ce qui change, c'est que l'IA peut maintenant produire des données **complexes et réalistes** : notes médicales, contrats, états financiers, vidéos…

> ⚠️ Les données synthétiques **ne remplacent pas complètement** les données humaines. Le **mélange** des deux donne souvent les meilleurs résultats.

---

## 3.2 Pourquoi synthétiser des données ? 5 raisons

| Raison | Explication | Exemple |
|---|---|---|
| 📈 **Quantité** | Produire des données **à grande échelle** | Météo rare, exploration sous-marine, accidents de voitures autonomes |
| 🌈 **Couverture** | Cibler des caractéristiques précises | Textes très courts ou très longs, exemples **adversariaux**, classes **rares**, résumés **volontairement faux** pour entraîner un détecteur d'incohérences (TrueTeacher) |
| ⭐ **Qualité** | Parfois **meilleure** que l'humain | Données d'outils, problèmes de maths complexes, préférences **plus cohérentes** (l'humain varie selon son humeur) |
| 🔒 **Confidentialité** | Souvent la **seule** option | Faux dossiers de patients, faux sinistres d'assurance |
| ⚗️ **Distillation** | Entraîner un petit modèle à imiter un gros | Voir 3.6 |

> 🧪 **Anthropic** (Perez et al., 2022) a généré des jeux de données pour tester **154 comportements** d'IA (personnalité, opinions politiques, éthique, biais). Les jeux écrits par un modèle **approchent la qualité** des jeux écrits par des humains, et la **dépassent parfois**.

---

## 3.3 Les techniques traditionnelles

### 📋 A. Par règles et modèles (*templates*)

**Le principe** : un **modèle** de document dont un générateur aléatoire remplit les champs.

> 💳 **Exemple** : un modèle de transaction bancaire (ID, date, montant, commerçant, lieu, statut…). Beaucoup de modèles de détection de fraude sont d'abord entraînés sur des transactions **synthétiques** pour **prouver leur faisabilité**, avant d'accéder aux vraies données.

**Usages courants** : factures, CV, formulaires fiscaux, relevés bancaires, contrats, fichiers de configuration, regex, équations…

> 🏆 **AlphaGeometry** (DeepMind) : un modèle de géométrie de niveau Olympiades entraîné sur **100 millions** d'exemples synthétiques.

### 🔄 B. Par transformations simples

**Images** : rotation, recadrage, mise à l'échelle, effacement partiel.
> 🐱 Un chat retourné reste un chat. AlexNet (2012) a montré l'intérêt de cette technique sur ImageNet.

**Texte** : remplacer un mot par un synonyme.
> *« C'est une infirmière **fantastique** »* → *« C'est une infirmière **formidable** »*

#### ⚖️ Utiliser l'augmentation pour réduire les biais

| Original | Augmenté |
|---|---|
| Elle est une infirmière fantastique. | **Il** est un infirmier fantastique. / Elle est une **médecin** fantastique. |
| Le PDG, **M.** Alex Wang… | La PDG, **Mme** Alexa Wang… |
| Ma **mère** a préparé le dîner. | Mon **père** a préparé le dîner. |
| **Emily** a toujours aimé le violon. | **Mohammed** a toujours aimé le violon. |

#### 🌪️ La perturbation (ajout de bruit)

> 😱 **La découverte** : une perturbation infime peut **tromper** un modèle.
> - du bruit blanc sur une photo de bateau, et le modèle voit… une voiture ;
> - **« One Pixel Attack »** : changer **un seul pixel** suffit à tromper le modèle sur **68 %** des images de CIFAR-10 !
> - les risques sont réels : se faire passer pour un employé autorisé, faire confondre un séparateur avec une voie à une voiture autonome.

> ✅ **La parade** : **entraîner sur des données perturbées**. Le modèle devient **plus performant et plus robuste** (ImageNet-C et ImageNet-P : 15 types de dégradations comme la luminosité, la neige ou le bruit).
> 📝 BERT : **1,5 %** des tokens remplacés par des mots aléatoires, avec un léger gain de performance.

> 🎨 **Snap** génère des variantes de ses personnages (couleur de peau, morphologie, coiffure, vêtements, expressions) pour couvrir les cas rares et **réduire les biais**.

### 🎮 C. La simulation

> 💡 **Le principe** : au lieu de collecter des données dans le monde réel (cher, dangereux), on **simule**.

| Domaine | Exemple |
|---|---|
| 🚗 **Voitures autonomes** | Un cheval sur l'autoroute ? On le simule (CARLA, SimulationCity de Waymo) |
| 🤖 **Robotique** | Verser du café : simuler plein de mouvements, ne garder que ceux qui réussissent |
| 🛠️ **Utilisation d'outils** | Simuler plusieurs séquences d'actions et garder **la plus efficace** comme réponse annotée |
| 💹 **Événements rares** | Introductions en bourse, faillites, défauts de fabrication, scénarios climatiques extrêmes |

> ⚖️ **La règle d'or de la simulation** : un robot qui marche en simulation peut **échouer** dans le réel, mais s'il **échoue en simulation**, il échouera **sûrement** dans le réel.
> 📝 Le domaine **Sim2Real** étudie le passage de la simulation au réel.

---

## 3.4 La synthèse par IA

### 🎭 L'IA comme simulateur

- **Simuler des API** sans les appeler (StableToolBench).
- **Simuler des humains**, avec le **self-play** (jouer contre soi-même) :
  > 🎮 Le bot Dota 2 d'OpenAI jouait l'équivalent de **180 ans de parties par jour**. AlphaGo a appris sur des millions de parties contre lui-même.
  > 💼 Applicable aux agents : des IA qui **négocient** entre elles, une IA « client mécontent » face à une IA « support client ».

### ✍️ La reformulation et la traduction

> 🔑 *« Comment réinitialiser mon mot de passe ? »* devient :
> - *« J'ai oublié mon mot de passe. »*
> - *« Comment changer mon mot de passe ? »*
> - *« Étapes pour réinitialiser un mot de passe. »*

> 🏆 **MetaMath** : **15 000** problèmes de maths réécrits de plusieurs façons ont donné **près de 400 000** exemples. Les modèles entraînés dessus battent des modèles **plus gros**.

**La traduction** : passer de langues **bien dotées** à des langues **peu dotées** (quechua, lao…).

> 🔄 **Vérifier par rétro-traduction** : on traduit X (anglais) en Y (lao), puis Y à nouveau en X′ (anglais). **Si X′ est très différent de X, la traduction Y est probablement mauvaise.**

**Même le code peut se traduire** d'un langage à l'autre (Llama 3 l'a fait pour élargir ses langages).

### 📚 Synthèse pour le pré-entraînement ou le post-entraînement ?

> 💡 La synthèse est **bien plus fréquente en post-entraînement**.
> - **Pourquoi ?** Le pré-entraînement vise à **ajouter des connaissances**. L'IA peut **reformuler** des connaissances existantes, mais difficilement en **créer de nouvelles**.
> - Les données de post-entraînement (instructions, préférences) sont aussi **les plus coûteuses** à produire à la main.
>
> 📝 Cela dit, internet est déjà rempli de contenu généré par IA, donc les modèles sont sans doute déjà en partie pré-entraînés sur des données synthétiques. Et il existe des jeux comme **Cosmopedia** : 25 milliards de tokens de manuels, articles et histoires synthétiques.

**Données de préférence synthétiques** : attention aux **biais du juge IA**, comme le biais de première position.
> ✅ **L'astuce de NVIDIA** : interroger le juge **deux fois en inversant l'ordre** des réponses, et ne garder le triplet que si le juge choisit **le même gagnant les deux fois**.

---

## 3.5 La synthèse d'instructions

On peut synthétiser **les instructions**, **les réponses**, ou **les deux**.

### Les méthodes classiques

**Générer les instructions** : partir d'une liste de **sujets**, de **mots-clés** ou de **modèles**, et générer N instructions pour chacun (la liste elle-même peut être générée par IA).

> 💬 **UltraChat** : ChatGPT génère 30 sujets du quotidien, puis 30 à 50 sous-sujets pour chacun, puis les instructions et les réponses.

> 🦙 **Alpaca** (Stanford) : à partir de **175** exemples graines (Self-Instruct), GPT-3 génère **52 000** paires (instruction, réponse) dans le même esprit.

### 🔄 L'instruction inversée (*reverse instruction*)

> 💡 **Le constat** : pour une IA, il est **plus difficile** de générer une longue réponse de qualité qu'une courte instruction. Plus la réponse est longue, plus il y a de risques d'**hallucination**.
>
> ✅ **L'idée** : partir de **contenus longs et de qualité écrits par des humains** (histoires, livres, Wikipédia) et demander à l'IA de **générer l'instruction** qui aurait produit ce contenu.
>
> 👉 On obtient des réponses de qualité, **sans hallucinations**.

**Le bootstrapping de modèle** (Li et al., 2023) :
```
 ① Quelques exemples graines → entraîner un modèle FAIBLE
          ↓
 ② Le modèle faible génère des instructions pour des contenus de qualité
          ↓
 ③ Finetuner le modèle faible sur ces nouvelles données
          ↓
 ④ Recommencer jusqu'au niveau voulu
```
> 🤯 En théorie, cela permet à un modèle de **s'améliorer en continu tout seul**. En pratique… c'est une autre histoire.

### 📏 Synthétiser pour allonger le contexte

> Pour passer de **8K** à **128K** tokens :
> 1. découper les longs documents en morceaux de moins de 8K ;
> 2. générer des paires (question, réponse) pour chaque morceau ;
> 3. entraîner avec le **document long entier** comme contexte.
>
> 👉 Le modèle apprend à **chercher l'information dans un contexte étendu**.

### 🦙 Étude de cas : le pipeline de code de Llama 3

> 🏆 Le pipeline le plus impressionnant du chapitre, qui a produit **plus de 2,7 millions** d'exemples de code synthétiques pour Llama 3.1.

```
 1. 📝 L'IA génère des descriptions de problèmes de programmation (sujets variés)
 2. 💻 L'IA génère des solutions dans différents langages
       (avec règles de bonne programmation + raisonnement CoT)
 3. 🧪 L'IA génère des tests unitaires
 4. 🔍 Vérification : parsers + linters (erreurs de syntaxe) + tests (erreurs d'exécution)
 5. 🔧 Échec ? On redonne au modèle le problème, sa solution fausse et les retours d'erreur
       → il corrige (environ 20 % des solutions se sont auto-corrigées)
 6. 🌐 L'IA traduit le code vers d'autres langages → on filtre ce qui échoue aux tests
 7. 💬 L'IA génère des explications et de la documentation
       → on filtre avec la RÉTRO-TRADUCTION :
          code → explication → code régénéré
          On ne garde que si le code régénéré est fidèle à l'original
```

> ✅ **Seuls les exemples qui passent toutes les vérifications** entrent dans le jeu final.

---

## 3.6 Vérifier les données

> 🎯 Les données synthétiques s'évaluent **comme toute sortie d'IA** : par **correction fonctionnelle** et par **juges IA**.

> 💡 **Le parallèle avec le chapitre 4** : on construit plus volontiers des applications qu'on sait évaluer, et on **synthétise plus volontiers des données qu'on sait vérifier**.
> 👉 C'est pourquoi le **code** est la donnée la plus synthétisée : on peut l'**exécuter**.

**Les techniques de vérification :**

| Technique | Principe |
|---|---|
| ⚙️ **Correction fonctionnelle** | Exécuter le code, passer les tests |
| 🤖 **Juge IA** | Note de 1 à 5, ou bon/mauvais, ou « respecte-t-il ces critères ? » |
| 🔎 **Détection d'incohérences factuelles** | Retirer les exemples probablement hallucinés (chapitre 4) |
| 🕵️ **Détecteur de contenu IA** | Si on distingue **facilement** le synthétique du réel, le synthétique n'est pas bon |
| 🎓 **Classifieur de qualité** | Ex. prédire si un article généré serait accepté à NeurIPS, et retirer les rejets évidents |
| 🏷️ **Détection de sujet** | Retirer les exemples hors sujet |
| 📊 **Détection d'anomalies** | Les exemples atypiques sont souvent de mauvaise qualité |
| 📏 **Heuristiques** | Exemples vides, trop courts ou trop longs, filtrage par mot-clé, auteur, date, source |

> 🧪 **Les heuristiques de Self-Instruct** : retirer les exemples répétitifs, les instructions trop longues ou trop courtes, les mêmes instructions avec des réponses différentes, et les sorties qui répètent l'entrée.

> 🎯 **Le test ultime** : les données **améliorent-elles le modèle** en conditions réelles ? Pour beaucoup de modèles, les données synthétiques ont **passé ce test**.

---

## 3.7 Les limites des données générées par IA

> ⚠️ Les données synthétiques prendront de plus en plus de place, mais **ne remplaceront sans doute jamais** totalement les données humaines. Voici **quatre raisons**.

### 1️⃣ Le contrôle qualité

> 🗑️ *« Garbage in, garbage out »* : des données médiocres en entrée donnent un modèle médiocre en sortie. Sans méthode fiable pour **vérifier** la qualité, on hésite à utiliser du synthétique.

### 2️⃣ L'imitation superficielle

> 🎭 Les modèles « imitateurs » copient bien le **style** du modèle enseignant, mais peinent sur l'**exactitude** et la **généralisation** (Gudibande et al., 2023).

> 😱 **Pire, l'imitation peut apprendre à halluciner** : si l'enseignant sait résoudre des problèmes de maths complexes, l'élève apprend à produire **des réponses qui ressemblent à des solutions**… sans savoir résoudre les problèmes.
>
> 📝 Le même problème existe avec les annotateurs humains : si un annotateur répond avec des connaissances que le modèle **n'a pas**, il lui apprend à halluciner.

### 3️⃣ L'effondrement du modèle (*model collapse*)

> 📉 Entraîner **récursivement** un modèle sur des données générées par IA peut provoquer des **défauts irréversibles** (Shumailov et al., 2023).

**Pourquoi ?**
> 🎲 Les modèles génèrent plus volontiers les **événements probables** (« pas de cancer ») que les **improbables** (« cancer »).
> À chaque itération, les événements fréquents sont **surreprésentés** et les événements rares **disparaissent** peu à peu.
> 👉 Le modèle **oublie les cas rares**.

**Mais il y a de l'espoir :**
- l'effondrement est inévitable si les données sont **100 % synthétiques**, mais **évitable en mélangeant** avec des données réelles (Gerstgrasser et al., 2024) ;
- ⚠️ personne ne donne encore **la bonne proportion** ;
- des succès existent : **Nemotron-4 340B-Instruct** a utilisé **98 % de données synthétiques** en finetuning, et Llama 2-7B atteint presque le même niveau en maths avec du synthétique. **Mais sur une seule itération.**

> ⚖️ **Amplification des biais** : entraîner sur les sorties d'anciens modèles peut **amplifier leurs biais** (Taori et Hashimoto, 2023).

### 4️⃣ La lignée des données devient opaque

> 🕵️ **Risque juridique** : si le modèle X qui génère vos données a été entraîné sur du contenu **protégé**, votre modèle peut l'être aussi.
> 📊 **Risque d'évaluation** : si le modèle X a été entraîné sur le benchmark B, vos résultats sur B sont **contaminés**.
>
> 👉 Sans lignée claire, difficile d'évaluer la **viabilité commerciale** d'un modèle ou de **faire confiance** à ses résultats.

---

## 3.8 La distillation de modèle

> 📖 **Définition**
> Un **petit modèle (l'élève)** apprend à **imiter un gros modèle (l'enseignant)**. On « distille » le savoir du gros dans le petit (Hinton et al., 2015).

**Exemples :**

| Modèle | Résultat |
|---|---|
| **DistilBERT** | **40 %** plus petit que BERT, conserve **97 %** de ses capacités, **60 %** plus rapide |
| **Alpaca** | Llama-7B finetuné sur des données de text-davinci-003 (175 Md) : un comportement similaire pour **4 %** de la taille |
| **BuzzFeed** | Flan-T5 + LoRA + données de text-davinci-003 : **−80 %** de coûts d'inférence (performance non précisée) |

> ⚠️ **Toutes les licences ne le permettent pas.** Beaucoup interdisent d'utiliser les sorties d'un modèle pour en entraîner un autre, surtout un concurrent.

### 🔄 Synthétique ne veut pas dire distillation

> 💡 La **distillation** suppose que l'enseignant est la **référence absolue** de l'élève. Mais un élève peut aussi **dépasser** son enseignant !
>
> 🏆 **Nemotron-4** (NVIDIA) : un modèle de **340 Md** finetuné avec des données générées par **Mixtral-8x7B**, un modèle **plus petit**. Résultat : **l'élève bat l'enseignant** sur de nombreuses tâches.

> 🦙 **La leçon de Llama 3** :
> - s'entraîner **sans discernement** sur ses propres données générées **n'aide pas**, et peut même **dégrader** le modèle ;
> - mais en **vérifiant** la qualité et en ne gardant que les données **validées**, on peut **améliorer un modèle en continu** avec ses propres données.

---

# Partie 4 — Le traitement des données

> 💡 **L'astuce de l'auteure** : lisez les **articles de modèles** qui détaillent leurs données. Ils regorgent de conseils pratiques.

### ⚡ Trois conseils d'efficacité

> Avec beaucoup de données, chaque étape peut prendre **des heures, voire des jours**.
> 1. **L'ordre des étapes est libre** : faites d'abord la moins coûteuse (si dédupliquer est plus rapide que nettoyer, dédupliquez d'abord).
> 2. **Faites des essais** sur un échantillon avant de tout traiter.
> 3. **Ne modifiez jamais les données sur place** : gardez une copie de l'original, parce qu'une autre équipe peut en avoir besoin autrement, et qu'un **bug** peut tout corrompre.

---

## 4.1 🔍 Inspecter les données

**Commencez par les questions de base** : d'où viennent les données ? Comment ont-elles été traitées ? À quoi ont-elles déjà servi ?

**Tracez des distributions :**
- tokens fréquents, longueur des entrées, longueur des réponses ;
- tokens spéciaux ? sujets ? langues ? Sont-ils pertinents pour votre tâche ?
- **par source, par date, par annotateur**.

> 🧪 **Exemple créatif** (Microsoft, 2023) : comparer GPT-3 et GPT-4 via la distribution des paires **(verbe, nom)** et la **longueur des réponses**. GPT-4 a des associations verbe-nom **plus variées** et des réponses **plus longues**.

**Les questions à se poser :**
- certains types de questions ont-ils des réponses plus longues ou de meilleures notes ?
- y a-t-il des **valeurs aberrantes** ? D'où viennent-elles ?
- les notes de **chaque annotateur** suivent-elles la distribution attendue ? Certains donnent-ils des réponses plus courtes ou des notes plus généreuses ?
- avec plusieurs annotations par exemple : quel est le **désaccord entre annotateurs** ? Résolvez les conflits.

### 👀 L'inspection manuelle, l'activité la plus rentable

> 💬 **Greg Brockman** (cofondateur d'OpenAI) : *« L'inspection manuelle des données a probablement le meilleur rapport valeur/prestige de toutes les activités du machine learning. »*

> ⏱️ **L'expérience de l'auteure** : **15 minutes** passées à regarder les données lui ont souvent évité **des heures** de galère.

**Comment faire :**
- les exemples ont-ils du **sens** ?
- **annotez vous-même** quelques exemples et comparez avec les annotations existantes ;
- **vérifiez les faits** des réponses ;
- même requête avec des réponses différentes ? Même réponse pour des requêtes différentes ?

---

## 4.2 🔁 Dédupliquer

**Pourquoi c'est important :**

> 🖍️ **Exemple** :
>
> | Produit | Prix |
> |---|---|
> | crayon rouge | 20 $ |
> | compas vert | 2 $ |
> | crayon rouge | 20 $ ← doublon |
> | crayon rouge | 20 $ ← doublon |
> | crayon vert | 1 $ |
>
> 👉 Le modèle risque de conclure que **tout ce qui est rouge est cher** !

**Les dégâts des doublons :**
- ils **faussent la distribution** et introduisent des **biais** ;
- ils **contaminent le jeu de test** (un exemple à l'entraînement, son doublon au test) ;
- ils gaspillent du temps et du calcul.

> 😱 **Étude d'Anthropic** : répéter **0,1 %** des données **100 fois** fait tomber un modèle de **800 M** de paramètres au niveau d'un modèle de **400 M**, alors que **90 %** des autres tokens restent uniques !

**Les types de doublons (pour des documents) :**
- le **document entier** en double ;
- **à l'intérieur** d'un document (le même paragraphe deux fois) ;
- **entre documents** (la même citation célèbre partout).

> 🤔 **À vous de définir ce qu'est un doublon** : au niveau du document, du paragraphe, de la phrase ou du token ? Correspondance exacte ou 80 % de recouvrement suffisent ? Deux listes avec les mêmes éléments dans un ordre différent ?

**Les méthodes :**

| Méthode | Principe | Coût |
|---|---|---|
| **Comparaison par paires** | Comparer chaque exemple à tous les autres (exact, n-grammes, flou, sémantique) | ❌ Cher sur de gros volumes |
| **Hachage** | Ranger les exemples dans des cases et ne comparer que dans la même case (**MinHash**, **filtre de Bloom**) | ✅ Efficace |
| **Réduction de dimension** | Réduire les dimensions, puis comparer (techniques de recherche vectorielle) | ✅ Efficace |

> 🛠️ Bibliothèques : dupeGuru, Dedupe, datasketch, TextDistance, TheFuzz, deduplicate-text-datasets.

---

## 4.3 🧹 Nettoyer et filtrer

**① Retirer le formatage superflu**
> 🏆 **Databricks** : retirer le Markdown et le HTML superflus a amélioré la précision de **20 %** et réduit la longueur des entrées de **60 %** !

**② Retirer ce qui n'est pas conforme** : données personnelles, données sensibles, contenu protégé, contenu toxique, champs interdits (code postal, nom, genre…).

**③ Retirer les données de mauvaise qualité** (voir les techniques de vérification).

> 🔎 **L'inspection manuelle révèle des heuristiques inattendues** : les annotations faites dans la **seconde moitié** d'une session sont de **moins bonne qualité**, sans doute à cause de l'ennui ou de la fatigue (Kern et al., 2024).

**④ Trop de données pour votre budget ?** Sélectionnez les plus utiles :
- **apprentissage actif** : choisir les exemples dont le modèle apprendra le plus ;
- **échantillonnage par importance** : choisir les exemples les plus importants pour la tâche ;
- Meta (Sorscher et al., 2022) : de bonnes métriques d'**élagage des données** peuvent **réduire fortement** les coûts du deep learning.

---

## 4.4 📐 Formater

Chaque modèle a son **tokenizer** et son **chat template** (chapitre 5). Un mauvais template provoque des **bugs étranges**.

### 💡 Du prompt few-shot au finetuning

> **Avant (prompt 3-shot avec le modèle de base)** :
> ```
> Classe l'élément suivant comme comestible ou non comestible.
> Élément : burger      → Étiquette : comestible
> Élément : voiture     → Étiquette : non comestible
> Élément : champignon  → Étiquette : comestible
> Élément : {INPUT}     → Étiquette :
> ```
>
> **Données de finetuning** : chaque exemple du prompt devient un exemple d'entraînement.
>
> | Entrée | Sortie |
> |---|---|
> | burger --> | comestible |
> | voiture --> | non comestible |
> | champignon --> | comestible |
>
> **Après finetuning**, le prompt devient simplement :
> ```
> {INPUT} -->
> ```
>
> 👉 **Beaucoup plus court**, donc moins de tokens et moins de coûts.

> 📝 En finetuning, les instructions n'ont généralement plus besoin de **description de tâche** ni d'**exemples** : avec assez de données, le modèle apprend le comportement **directement**.

### ⚠️ Le piège du format à l'inférence

> Si l'entraînement utilise `burger -->`, alors **tous ces prompts posent problème** :
> - `burger` : il manque la flèche ;
> - `Item: burger -->` : un préfixe en trop ;
> - `burger --> ` : un espace en trop à la fin.
>
> ✅ **Le prompt d'utilisation doit correspondre exactement au format d'entraînement.**

---

# 🎓 À retenir

**Sur les principes**
- **La qualité du modèle = la qualité des données.** Les données sont devenues **l'avantage concurrentiel**.
- Le principe est simple : réfléchir aux **comportements** à enseigner, puis construire des données qui les **montrent**.
- Curer, c'est aussi **retirer** les données qui enseignent de mauvais comportements.

**Sur les trois critères d'or**
- ⭐ **Qualité** : peu de données de qualité valent mieux que beaucoup de données bruitées (LIMA : 1 000 exemples). Six caractéristiques : **pertinentes, alignées, cohérentes, bien formatées, uniques, conformes**.
- 🌈 **Couverture** : refléter la **diversité réelle** des usages. Il faut **qualité ET diversité**.
- 🔢 **Quantité** : ça dépend de la technique, de la tâche et du modèle de base. **Commencez par environ 50 exemples** et tracez la **courbe de gain**.

**Sur l'acquisition**
- La meilleure source, ce sont **vos propres utilisateurs** (*data flywheel*).
- La **grille d'annotation** est la partie la plus difficile, et c'est **la même** que pour l'évaluation.
- Vérifiez toujours **licences et origines** des données publiques.

**Sur la synthèse**
- Elle sert à améliorer **quantité, couverture, qualité**, à protéger la **confidentialité** et à **distiller**.
- Techniques : **règles**, **transformations**, **perturbation**, **simulation**, **IA** (reformulation, traduction, self-play, instruction inversée).
- On synthétise plus volontiers ce qu'on peut **vérifier**, d'où la domination du **code** (pipeline Llama 3).
- Quatre limites : **qualité**, **imitation superficielle**, **effondrement du modèle** (mélanger avec du réel !) et **lignée opaque**.

**Sur le traitement**
- **Inspecter** (15 minutes à regarder les données peuvent faire gagner des heures), **dédupliquer**, **nettoyer**, **formater**.
- Le format d'utilisation doit **correspondre exactement** au format d'entraînement.

> 💬 **Le mot de la fin de l'auteure** : on peut automatiser la génération de données, mais on ne peut pas automatiser **la réflexion** sur les données qu'on veut, ni les grilles d'annotation, ni **l'attention aux détails**.
> Mais les problèmes difficiles appellent des solutions **créatives**, et la conception de jeux de données en demande beaucoup.

> ➡️ **La suite** : vous avez un super modèle. Comment le **servir** efficacement ? Le chapitre 9 traite de l'**optimisation de l'inférence** (latence et coût).
