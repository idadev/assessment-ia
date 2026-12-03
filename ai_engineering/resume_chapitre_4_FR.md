# Chapitre 4 — Évaluer les systèmes d'IA (résumé)

> Un modèle n'a de valeur que s'il remplit l'usage prévu. Il faut donc l'évaluer **dans le contexte de son application**, et pas dans l'absolu.

Le chapitre comporte trois parties : (1) les **critères d'évaluation**, (2) la **sélection de modèle** (benchmarks, leaderboards, choix entre API et auto-hébergement), (3) la **conception d'un pipeline d'évaluation**.

---

## 1. Critères d'évaluation

### Le développement piloté par l'évaluation (*evaluation-driven development*)
- Une application déployée qu'on ne sait pas évaluer est pire qu'une application jamais déployée : elle coûte à maintenir sans qu'on sache si elle apporte quelque chose.
- Par analogie avec le TDD, on **définit les critères d'évaluation avant de construire**.
- Les cas d'usage les plus répandus en entreprise sont ceux dont le succès se mesure facilement : systèmes de recommandation (engagement), détection de fraude (argent économisé), génération de code (correction fonctionnelle), tâches fermées comme la classification.
- Limite : ne viser que ce qui se mesure facilement revient à chercher ses clés sous le lampadaire. Pour l'auteure, **l'évaluation est le principal frein à l'adoption de l'IA**.

Quatre familles de critères (exemple : résumer un contrat juridique) :

| Famille | Question posée |
|---|---|
| Capacité métier (*domain-specific*) | Le modèle comprend-il les contrats juridiques ? |
| Capacité de génération | Le résumé est-il cohérent et fidèle ? |
| Respect des instructions | Le format et la longueur demandés sont-ils respectés ? |
| Coût et latence | Combien ça coûte, combien de temps faut-il attendre ? |

### 1.1 Capacité métier
- Elle dépend de l'architecture, de la taille et surtout des **données d'entraînement** du modèle : un modèle qui n'a jamais vu de latin ne comprendra pas le latin.
- Elle s'évalue avec des benchmarks métier, publics ou privés, en général par **évaluation exacte**.
- **Code** : la correction fonctionnelle reste la référence, mais l'**efficacité** compte aussi (ex. BIRD-SQL compare le temps d'exécution de la requête générée à celui de la requête de référence). La **lisibilité** n'a pas de mesure exacte : on passe par une évaluation subjective (juge IA).
- **Hors code** : on utilise surtout des **QCM** (environ 75 % des tâches de lm-evaluation-harness en avril 2024 : MMLU, AGIEval, ARC-C…).
  - Avantages : faciles à créer, à vérifier et à comparer au hasard (25 % pour 4 choix).
  - Inconvénients : très sensibles à la forme du prompt (un espace ou le mot « Choices: » peuvent changer la réponse). Ils mesurent la capacité à **distinguer** une bonne réponse, pas à en **produire** une. Ils conviennent au savoir et au raisonnement, mal à la synthèse, à la traduction ou à la rédaction.
  - La classification est un cas particulier de QCM, avec les mêmes choix pour toutes les questions (métriques : précision, rappel, F1).

### 1.2 Capacité de génération
- Héritage de la NLG : **fluidité** et **cohérence** étaient essentielles dans les années 2010. Elles comptent moins aujourd'hui, sauf pour les modèles faibles, l'écriture créative ou les langues peu dotées. On les évalue par juge IA ou par perplexité.
- Les nouveaux enjeux sont surtout les **hallucinations** (cohérence factuelle) et la **sécurité**.

#### Cohérence factuelle (*factual consistency*)
- **Locale** : vérifiée par rapport à un contexte fourni (résumé, chatbot support face aux politiques de l'entreprise, analyse métier).
- **Globale** : vérifiée par rapport aux connaissances générales (chatbot généraliste, fact-checking).
- Le plus difficile est souvent de **déterminer ce qui est un fait** : quelles sources croire, désinformation, sophisme de l'absence de preuve. Les modèles se fient beaucoup à la pertinence d'une page et peu à ses signaux de fiabilité (références, ton neutre).
- **Conseil** : repérer les requêtes sur lesquelles le modèle hallucine le plus et en mettre davantage dans le benchmark. Typiquement, les connaissances de niche (VMO plutôt qu'IMO) et les questions sur des choses qui n'existent pas.
- **Techniques** :
  - **Juge IA** : GPT-3.5/4 font mieux que les méthodes précédentes. GPT-judge (TruthfulQA) atteint 90 à 96 % d'accord avec les humains.
  - **Auto-vérification (SelfCheckGPT)** : on génère N réponses. Si elles se contredisent, la réponse d'origine est probablement hallucinée. Efficace mais coûteux.
  - **Vérification augmentée par la recherche (SAFE, DeepMind)** : (1) découper la réponse en affirmations, (2) rendre chaque affirmation autonome, (3) générer des requêtes de recherche, (4) vérifier chaque affirmation avec les résultats.
  - **Implication textuelle (NLI)** : on classe chaque paire prémisse/hypothèse en implication, contradiction ou neutre. Des classifieurs spécialisés font l'affaire (ex. DeBERTa-v3-base-mnli-fever-anli, 184 M de paramètres).
- **Benchmark** : TruthfulQA (817 questions, 38 catégories, référence humaine experte à 94 %). La cohérence factuelle est un critère central pour le **RAG**.

#### Sécurité
- Catégories de contenus dangereux : langage inapproprié, recommandations ou tutoriels nuisibles, discours haineux, violence, stéréotypes, biais politiques ou religieux (GPT-4 classé plutôt à gauche et libertarien, Llama plutôt autoritaire selon Feng et al., 2023).
- Outils de détection : juges IA généralistes, outils de modération des fournisseurs, ou **classifieurs de toxicité spécialisés**, plus petits, plus rapides et moins chers (Perspective API, classifieur du Skoltech…).
- Benchmarks : RealToxicityPrompts (100 000 prompts), BOLD.

### 1.3 Respect des instructions (*instruction-following*)
- Si le modèle suit mal les instructions, la qualité du prompt n'y change rien. C'est indispensable pour les **sorties structurées** (JSON, regex), mais ça ne s'y limite pas : contraintes de vocabulaire (ex. Ello, stories pour enfants), de style, etc.
- Difficulté : cette capacité se **confond facilement** avec la capacité métier (le modèle ne sait-il pas écrire un poème *lục bát*, ou n'a-t-il pas compris la consigne ?). Une mauvaise performance peut aussi venir d'une mauvaise instruction.
- **IFEval (Google)** : 25 types d'instructions **vérifiables automatiquement** (mots-clés, longueur, nombre de puces, JSON…). Le score est la part d'instructions respectées.
- **INFOBench** : vision plus large (contraintes de contenu, de langue, de style). Chaque instruction est découpée en **questions oui/non**, et le score est la part de critères satisfaits. GPT-4 s'avère un évaluateur fiable et économique, moins précis que des experts mais meilleur que des annotateurs Mechanical Turk.
- **Conseil** : construire **son propre benchmark** avec ses propres instructions (YAML, interdiction de « As a language model »…).
- **Jeu de rôle (*roleplaying*)** : 8ᵉ usage le plus fréquent selon LMSYS. Il est important pour les PNJ, les compagnons IA et les assistants d'écriture. Il faut évaluer le **style** et les **connaissances** du personnage, y compris ce qu'il ne doit *pas* savoir (spoilers). Benchmarks : RoleLLM, CharacterEval. L'évaluation passe surtout par juge IA et heuristiques.

### 1.4 Coût et latence
- Il faut trouver un équilibre qualité / latence / coût (**optimisation de Pareto**). On identifie d'abord ce qui n'est pas négociable, on filtre, puis on choisit le meilleur parmi ce qui reste.
- Métriques de latence : temps jusqu'au premier token, temps par token, temps entre tokens, temps par requête… La latence dépend aussi du prompt et des paramètres d'échantillonnage.
- Distinguer **indispensable** et **souhaitable** : une latence élevée est souvent agaçante, rarement rédhibitoire.
- **API** : facturation au token, coût par token stable à l'échelle. **Auto-hébergement** : le coût est le calcul, et le coût par token baisse avec le volume. Il faut réévaluer le choix à chaque palier d'échelle.
- Le tableau 4-3 donne un exemple de grille : critère, métrique, benchmark, exigence ferme, cible idéale.

---

## 2. Sélection de modèle

Ce qui compte n'est pas le meilleur modèle en général, mais **le meilleur modèle pour son application**. La sélection se refait à chaque étape d'adaptation (prompting, finetuning…).

### Workflow
- **Attributs durs** : impossibles ou peu pratiques à changer (licence, données d'entraînement, taille, politique de confidentialité).
- **Attributs souples** : améliorables (précision, toxicité, cohérence factuelle). Une même propriété peut être dure ou souple selon le contexte : la latence est souple si on héberge le modèle, dure si on passe par une API.
- **Quatre étapes itératives** :
  1. Éliminer les modèles dont les attributs durs ne conviennent pas.
  2. Présélectionner avec les informations publiques (benchmarks, leaderboards).
  3. Expérimenter avec son propre pipeline d'évaluation.
  4. Surveiller en production et collecter du feedback.

### Build vs Buy : API ou modèle open source ?
- **Terminologie** : *open weight* (poids publiés, données non publiées) vs *open model* (données publiées aussi). La plupart des modèles « open source » sont open weight seulement.
- **Licences** : beaucoup sont propriétaires (Llama Community License…), d'autres sous Apache 2.0 (Gemma, Mistral-7B). Questions à se poser : l'usage commercial est-il autorisé ? Avec quelles restrictions (seuil de 700 M d'utilisateurs actifs mensuels pour Llama) ? Peut-on utiliser les sorties pour entraîner d'autres modèles (distillation) ?
- Les API sont proposées par les créateurs de modèles, les clouds ou des tiers. Les performances d'un même modèle peuvent varier selon le fournisseur.

**Sept axes de décision :**

| Axe | API de modèle | Auto-hébergement |
|---|---|---|
| Confidentialité des données | Données envoyées à l'extérieur, risque de fuite (cas Samsung) ou de réutilisation (CGU de Zoom) | Les données restent en interne |
| Lignée des données / copyright | Les contrats peuvent protéger | Moins de garde-fous juridiques |
| Performance | Le meilleur modèle sera probablement fermé | L'écart se réduit, mais l'open source restera sans doute un peu derrière (les incitations et le retour utilisateur jouent contre) |
| Fonctionnalités | Scaling, function calling, sorties structurées fournis, mais logprobs souvent absents | Accès aux logprobs et aux sorties intermédiaires, mais tout est à construire |
| Coût | Coût d'API, qui peut exploser à l'échelle | Talent, temps, ingénierie |
| Finetuning | Seulement si le fournisseur le permet | Possible (finetuning, quantification), si la licence l'autorise |
| Contrôle / transparence | Rate limits, risque de perte d'accès, changements de version non annoncés, sur-censure (cas Convai) | Possibilité de figer un modèle et d'inspecter ses changements |
| On-device | Impossible sans internet | Possible, mais difficile |

Bonnes pratiques : privilégier un modèle qui suit une **API standard** (souvent compatible OpenAI) pour pouvoir en changer facilement, et un modèle avec une **communauté active**.

### Benchmarks publics
- Il en existe des milliers (BIG-bench en compte 214 à lui seul). Les *evaluation harnesses* les rassemblent : lm-evaluation-harness (plus de 400), OpenAI evals (environ 500).
- **Leaderboards publics** : utiles mais limités par le coût de calcul, donc peu de benchmarks (Open LLM Leaderboard : 4, puis 6). Les critères de sélection sont souvent flous (HELM et Hugging Face n'avaient que 2 benchmarks en commun). Les benchmarks saturent vite : en juin 2024, Hugging Face les a remplacés par MMLU-PRO, MATH lvl 5, GPQA, MuSR, BBH et IFEval.
- **Corrélation entre benchmarks** : deux benchmarks très corrélés sont redondants et amplifient les biais. WinoGrande, MMLU et ARC-C sont fortement corrélés, TruthfulQA beaucoup moins.
- **Agrégation** : la moyenne simple (Hugging Face) traite tous les scores comme équivalents. HELM utilise le **taux de victoire moyen** (*mean win rate*).
- **Leaderboard personnalisé** : choisir des benchmarks adaptés à son cas d'usage et récents, vérifier qu'ils sont fiables, pondérer selon ses priorités. Il faut parfois faire tourner les évaluations soi-même, ce qui coûte cher (HELM complet sur 30 modèles : 80 000 à 100 000 $).
- L'objectif est seulement de **présélectionner** quelques modèles pour des tests plus rigoureux.

### Contamination des données
- Le modèle a été entraîné sur les données de test et mémorise les réponses (cf. l'article satirique « Pretraining on the Test Set Is All You Need »).
- Elle est le plus souvent **involontaire** (scraping du web, sources communes) et parfois **volontaire pour de bonnes raisons** (entraîner le modèle final sur des données de benchmark de qualité).
- **Détection** :
  - **Recouvrement de n-grammes** (ex. 13 tokens identiques) : précis mais coûteux, et nécessite l'accès aux données d'entraînement.
  - **Perplexité** anormalement basse : moins précise mais beaucoup moins coûteuse.
- Bonnes pratiques : publier le taux de contamination et les scores sur la partie propre du benchmark, garder une partie des données de test privée. GPT-3 était contaminé à au moins 40 % sur 13 benchmarks.
- **Les benchmarks publics servent à écarter les mauvais modèles, pas à trouver le meilleur.**

---

## 3. Concevoir son pipeline d'évaluation

### Étape 1 — Évaluer tous les composants du système
- Évaluer la sortie de bout en bout **et** chaque sortie intermédiaire (ex. extraction de l'employeur depuis un CV : PDF → texte, puis texte → employeur).
- **Par tour** (qualité de chaque réponse) vs **par tâche** (la tâche est-elle accomplie, et en combien de tours ?). L'évaluation par tâche compte davantage pour l'utilisateur, mais les frontières entre tâches sont floues. Exemple : *twenty_questions* de BIG-bench.

### Étape 2 — Rédiger une grille d'évaluation
- C'est **l'étape la plus importante** : une grille ambiguë produit des scores trompeurs.
- Définir ce que l'application doit faire **et ce qu'elle ne doit pas faire** (hors périmètre).
- **Définir les critères** : une réponse correcte n'est pas forcément bonne (LinkedIn : « Vous ne correspondez pas du tout au poste » est exact mais inutile). En moyenne, 2,3 critères par application (LangChain). Exemple : pertinence, cohérence factuelle, sécurité.
- **Barèmes avec exemples** : choisir l'échelle (binaire, 1 à 5, -1/0/1…), illustrer chaque note, puis faire valider par des humains.
- **Relier aux métriques business** : par exemple, 80 % de cohérence factuelle permet d'automatiser 30 % du support, 98 % en permet 90 %. Définir un **seuil d'utilité**. Attention aux métriques d'engagement qui peuvent pousser vers des fonctionnalités addictives.

### Étape 3 — Choisir les méthodes et les données
- **Méthodes** : adaptées à chaque critère (classifieur de toxicité, similarité sémantique, juge IA). On peut les combiner, par exemple un classifieur bon marché sur 100 % des données et un juge IA coûteux sur 1 %. Utiliser les **logprobs** quand ils sont disponibles (confiance, perplexité). L'humain reste l'étoile polaire, y compris en production (LinkedIn évalue jusqu'à 500 conversations par jour). Prévoir aussi le **feedback utilisateur** en production.
- **Données annotées** : privilégier les données de production. **Découper par segments** (*slicing*) pour repérer les biais, déboguer, trouver des axes d'amélioration et éviter le **paradoxe de Simpson**. Prévoir plusieurs jeux : distribution réelle, erreurs fréquentes, fautes de frappe, hors périmètre… En résumé : *si quelque chose compte pour vous, mettez un jeu de test dessus.*
- **Taille** : vérifier la stabilité par **bootstrap**. Règle d'OpenAI : diviser par 3 l'écart à détecter multiplie par 10 le nombre d'échantillons nécessaires (30 % → ~10, 10 % → ~100, 3 % → ~1 000, 1 % → ~10 000 pour 95 % de confiance). Minimum conseillé : 300 exemples, idéalement 1 000.

### Évaluer son pipeline d'évaluation
- Donne-t-il les bons signaux (les meilleures réponses ont-elles les meilleurs scores, et cela se traduit-il en résultats business) ?
- Est-il fiable et reproductible (variance, température du juge à 0) ?
- Les métriques sont-elles corrélées entre elles ?
- Quels coût et latence ajoute-t-il ?

### Itérer
- Les critères évoluent avec les besoins, mais le pipeline doit rester assez stable pour guider le développement.
- **Tracer toutes les variables** : données, barème, prompt et paramètres du juge IA.

---

## À retenir
- Définir ses critères **avant** de construire, et les relier à des métriques business.
- Quatre familles de critères : capacité métier, génération (cohérence factuelle, sécurité), respect des instructions, coût et latence.
- Le choix entre API et auto-hébergement dépend de sept axes et doit être réexaminé régulièrement.
- Les benchmarks publics sont **souvent contaminés** et mal agrégés : ils servent à filtrer, pas à décider.
- Aucune méthode d'évaluation n'est parfaite. **Combiner plusieurs approches** permet d'en limiter les biais.
