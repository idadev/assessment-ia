# Bonnes pratiques de niveau expert : RAG, agent, intégration d'API

Chaque exemple n'utilise que la bibliothèque standard (Python 3.10+) et s'exécute seul. Les appels aux modèles sont simulés, et les exemples illustrent un principe : ils ne sont pas prêts pour la production.

## Socle commun
- Constituer un jeu d'évaluation versionné et des seuils d'acceptation **avant** d'optimiser.
- Versionner ensemble le modèle, les prompts, les outils, les paramètres et les index.
- Tracer chaque requête (étapes, tokens, coût, latence), avec masquage des données personnelles.
- Traiter toute sortie de modèle et tout contenu externe comme non fiables.

---

## 1. RAG

### 1.1 Architecture
- Séparer l'ingestion (asynchrone, idempotente, rejouable) de la requête.
- Propager mises à jour et suppressions, dédupliquer, mesurer la fraîcheur.
- Conserver pour chaque chunk sa source, sa version, ses droits et son modèle d'embedding.
- Réindexer sans interruption (double index puis bascule).

```python
import hashlib

EMBEDDING_MODEL = "embed-v1"  # changer de modèle impose de réindexer
index: dict[str, dict] = {}   # simule la base vectorielle

def ingest(doc_id: str, chunks: list[str]) -> int:
    """Indexe un document de façon idempotente et renvoie le nombre d'écritures."""
    wanted = {}
    for position, text in enumerate(chunks):
        # L'identifiant dépend du contenu : rejouer l'ingestion ne duplique rien
        key = f"{EMBEDDING_MODEL}|{doc_id}|{position}|{text}"
        wanted[hashlib.sha256(key.encode()).hexdigest()] = {
            "doc_id": doc_id, "position": position,
            "text": text, "model": EMBEDDING_MODEL,
        }
    # Supprime les chunks de l'ancienne version du document
    stale = [k for k, v in index.items() if v["doc_id"] == doc_id and k not in wanted]
    for k in stale:
        del index[k]
    # N'écrit (et ne paie l'embedding) que pour ce qui est nouveau
    new = {k: v for k, v in wanted.items() if k not in index}
    index.update(new)
    return len(new)

assert ingest("rh-01", ["congés", "télétravail"]) == 2
assert ingest("rh-01", ["congés", "télétravail"]) == 0   # rejeu sans effet
assert ingest("rh-01", ["congés"]) == 0 and len(index) == 1  # suppression propagée
```

### 1.2 Tech Lead
- Tester séparément parsing, chunking, recherche et génération.
- Bloquer les régressions en CI.
- N'ajouter une brique que si un gain mesuré justifie son coût.
- Alimenter le jeu d'évaluation avec les échecs de production.

```python
# Jeu d'évaluation : question -> documents qui doivent être retrouvés
GOLDEN = [
    ("Combien de jours de congés ?", {"rh-01"}),
    ("Comment déclarer un incident ?", {"it-07"}),
]

def fake_search(question: str, k: int) -> list[str]:
    """Remplace le vrai moteur de recherche dans cet exemple."""
    return (["rh-01", "rh-02"] if "congés" in question else ["it-07"])[:k]

def recall_at_k(search, k: int = 5) -> float:
    """Part moyenne des documents attendus présents dans les k premiers résultats."""
    scores = [len(set(search(q, k)) & expected) / len(expected) for q, expected in GOLDEN]
    return sum(scores) / len(scores)

def test_no_regression():
    baseline = 0.90  # score de la version en production
    score = recall_at_k(fake_search)
    # Le message d'échec donne les deux valeurs pour diagnostiquer vite
    assert score >= baseline, f"recall@5={score:.2f} < {baseline:.2f}"

test_no_regression()  # en CI, pytest découvre et lance cette fonction
```

### 1.3 Expertise IA
- Combiner recherche lexicale et vectorielle, puis reclasser.
- Découper selon la structure du document et contextualiser les chunks.
- Mesurer la recherche à part de la réponse (fidélité, citations).
- S'abstenir quand les sources sont absentes ou faibles.
- Calibrer les juges LLM sur des annotations humaines.

```python
def reciprocal_rank_fusion(rankings: list[list[str]], k: int = 60) -> list[str]:
    """Fusionne des classements sans comparer leurs scores, d'échelles différentes."""
    scores: dict[str, float] = {}
    for ranking in rankings:
        for rank, doc_id in enumerate(ranking, start=1):
            # Un document bien classé par plusieurs moteurs cumule les points
            scores[doc_id] = scores.get(doc_id, 0.0) + 1 / (k + rank)
    return sorted(scores, key=scores.get, reverse=True)

def answer(reranked: list[tuple[str, float]], threshold: float = 0.5) -> str:
    """Refuse de répondre si aucune source n'est assez pertinente."""
    sources = [doc for doc, score in reranked if score >= threshold]
    if not sources:
        return "Je ne trouve pas cette information dans la documentation."
    return f"Réponse fondée sur : {', '.join(sources)}"  # ici : appel au LLM

lexical = ["a", "b", "c"]   # résultats BM25
vector = ["b", "d", "a"]    # résultats par similarité d'embeddings
assert reciprocal_rank_fusion([lexical, vector])[0] == "b"
assert answer([("b", 0.2)]).startswith("Je ne trouve pas")
```

### 1.4 Sécurité
- Appliquer les droits **au moment de la recherche**, jamais par le prompt.
- Traiter les documents comme des vecteurs d'injection indirecte.
- Contrôler la provenance contre l'empoisonnement du corpus.
- Étendre l'effacement aux embeddings, caches et traces.
- Cloisonner index et caches entre clients.

```python
from dataclasses import dataclass

@dataclass(frozen=True)
class Chunk:
    text: str
    tenant: str
    allowed_groups: frozenset[str]

def authorized(chunks: list[Chunk], tenant: str, groups: set[str]) -> list[Chunk]:
    """Filtre AVANT le classement : le modèle ne voit jamais un texte interdit."""
    # tenant et groups viennent de la session authentifiée, jamais du prompt
    return [c for c in chunks if c.tenant == tenant and c.allowed_groups & groups]

corpus = [
    Chunk("Grille des salaires", "acme", frozenset({"rh"})),
    Chunk("Charte informatique", "acme", frozenset({"rh", "tous"})),
    Chunk("Contrat confidentiel", "globex", frozenset({"tous"})),
]
visible = authorized(corpus, tenant="acme", groups={"tous"})
assert [c.text for c in visible] == ["Charte informatique"]
```

En pratique, ce filtre doit être exécuté par la base de recherche elle-même.

### 1.5 Leadership
- Désigner un propriétaire pour chaque source.
- Définir avec le métier ce qu'est une bonne réponse.
- Annoncer les limites et le taux d'erreur attendu.
- Piloter par les tâches résolues, pas par le volume de questions.

```python
from datetime import date, timedelta

SOURCES = [
    {"name": "Politique RH", "owner": "equipe-rh", "reviewed": date(2026, 11, 1)},
    {"name": "Guide VPN", "owner": None, "reviewed": date(2025, 3, 15)},
]

def governance_report(sources: list[dict], today: date, max_age_days: int = 180) -> list[str]:
    """Rend visibles les dettes documentaires à arbitrer avec le métier."""
    issues = []
    for s in sources:
        if s["owner"] is None:
            issues.append(f"{s['name']} : aucun responsable")
        if today - s["reviewed"] > timedelta(days=max_age_days):
            issues.append(f"{s['name']} : revue périmée")
    return issues

assert len(governance_report(SOURCES, today=date(2026, 12, 2))) == 2
```

---

## 2. Agent

### 2.1 Architecture
- Choisir l'autonomie minimale : appel simple, workflow, puis agent.
- Réserver le multi-agent à un besoin démontré.
- Persister l'état et rendre les actions idempotentes.
- Imposer des budgets d'itérations, de coût et de durée.

```python
def run_agent(decide, tools: dict, state: dict, max_steps: int = 10) -> str:
    """Boucle d'agent bornée, reprenable, sans double effet de bord."""
    while state["step"] < max_steps:                # budget d'itérations
        action = decide(state)                      # ici : appel au LLM
        if action["tool"] == "finish":
            return "terminé"
        key = action["id"]                          # clé d'idempotence stable
        if key not in state["done"]:                # déjà exécutée avant une panne ?
            state["done"][key] = tools[action["tool"]](**action["args"])
        state["step"] += 1                          # à persister après chaque étape
    return "budget épuisé"                          # arrêt explicite, jamais infini

sent = []
tools = {"send": lambda to: sent.append(to)}
stubborn = lambda state: {"id": "mail-1", "tool": "send", "args": {"to": "a@example.com"}}
state = {"step": 0, "done": {}}
assert run_agent(stubborn, tools, state, max_steps=3) == "budget épuisé"
assert len(sent) == 1  # un seul envoi malgré trois demandes
```

En production, la clé d'idempotence doit aussi être transmise au service appelé, qui couvre la panne survenue entre l'action et la sauvegarde.

### 2.2 Tech Lead
- Concevoir des outils peu nombreux, non ambigus, typés, aux erreurs exploitables.
- Évaluer trajectoires et résultats sur plusieurs exécutions.
- Tester dans un bac à sable avec des outils simulés.
- Rendre chaque exécution rejouable.

```python
ORDERS = {"CMD-001": "expédiée"}  # outil simulé : aucun système réel touché

def get_order_status(order_id: str) -> dict:
    """Renvoie le statut d'une commande. Format attendu : CMD-NNN."""
    if not order_id.startswith("CMD-"):
        # L'erreur explique comment se corriger : le modèle peut réessayer
        return {"ok": False, "error": "Format invalide. Attendu : CMD-001."}
    if order_id not in ORDERS:
        return {"ok": False, "error": "Commande inconnue. Demandez le numéro au client."}
    return {"ok": True, "status": ORDERS[order_id]}

def success_rate(agent, expected: str, trials: int = 20) -> float:
    """Un agent n'est pas déterministe : on mesure un taux, pas un essai."""
    return sum(agent() == expected for _ in range(trials)) / trials

assert get_order_status("001")["ok"] is False
assert success_rate(lambda: get_order_status("CMD-001").get("status"), "expédiée") == 1.0
```

### 2.3 Expertise IA
- Gérer le contexte : compaction, mémoire externe, chargement à la demande.
- Donner un objectif et des critères de fin plutôt qu'un script rigide.
- Vérifier le travail par des preuves, pas par la déclaration de l'agent.
- Mesurer réussite, coût par tâche réussie et interventions humaines.
- Encadrer la mémoire longue (auteur, expiration).

```python
def compact(messages: list[dict], summarize, keep_last: int = 4) -> list[dict]:
    """Résume l'historique ancien pour préserver la fenêtre de contexte."""
    if len(messages) <= keep_last + 1:
        return messages
    goal, old, recent = messages[0], messages[1:-keep_last], messages[-keep_last:]
    summary = {"role": "user", "content": f"Résumé des étapes : {summarize(old)}"}
    # L'objectif initial est conservé mot pour mot
    # Avec une vraie API, ne pas séparer un appel d'outil de son résultat
    return [goal, summary, *recent]

history = [{"role": "user", "content": f"m{i}"} for i in range(12)]
short = compact(history, summarize=lambda old: f"{len(old)} messages")
assert len(short) == 6 and short[0]["content"] == "m0"
```

### 2.4 Sécurité
- Moindre privilège et identifiants à courte durée.
- Ne pas réunir sans garde-fou données privées, contenu non fiable et sortie externe.
- Validation humaine pour les actions irréversibles.
- Politiques appliquées dans le code, hors du modèle.
- Isoler l'exécution, auditer les outils tiers.

```python
# Liste blanche : tout outil absent est refusé
POLICY = {"read_ticket": "auto", "refund": "approval"}

def execute(tool: str, args: dict, tools: dict, approve) -> str:
    """Point de passage obligé entre la demande du modèle et l'action réelle."""
    rule = POLICY.get(tool)
    if rule is None:
        return "refusé : outil non autorisé"
    # L'humain voit les arguments exacts qui seront exécutés
    if rule == "approval" and not approve(tool, args):
        return "refusé : validation humaine"
    return tools[tool](**args)

tools = {"read_ticket": lambda id: f"ticket {id}", "refund": lambda amount: "remboursé"}
deny = lambda tool, args: False
assert execute("read_ticket", {"id": 7}, tools, deny) == "ticket 7"
assert execute("refund", {"amount": 500}, tools, deny).startswith("refusé")
assert execute("delete_db", {}, tools, deny).startswith("refusé")
```

### 2.5 Leadership
- Un humain responsable des actions de l'agent.
- Autonomie étendue par paliers.
- Coupe-circuit et procédure d'incident testés.
- Accompagner les équipes et préserver leurs compétences.

```python
LEVELS = ["observation", "suggestion", "action_validée", "autonome"]

def next_level(current: str, runs: int, success: float, incidents: int) -> str:
    """Critères de promotion convenus à l'avance, donc discutables et auditables."""
    i = LEVELS.index(current)
    if incidents > 0:
        return LEVELS[max(i - 1, 0)]                  # un incident fait reculer
    if runs >= 200 and success >= 0.97:               # seuils à fixer avec le métier
        return LEVELS[min(i + 1, len(LEVELS) - 1)]
    return current                                    # preuves insuffisantes

assert next_level("suggestion", runs=500, success=0.99, incidents=0) == "action_validée"
assert next_level("autonome", runs=500, success=0.99, incidents=1) == "action_validée"
assert next_level("suggestion", runs=20, success=1.0, incidents=0) == "suggestion"
```

La décision de promotion reste signée par le responsable : la fonction ne fait que la proposer.

---

## 3. Intégration d'API

### 3.1 Architecture
- Isoler le fournisseur derrière une abstraction mince.
- Timeouts, retries avec backoff et jitter, circuit breakers, mode dégradé.
- Streaming pour l'interactif, files et batch pour le différé.
- Anticiper les quotas.

```python
import random
import time

class TransientError(Exception):
    """Erreur qui mérite un nouvel essai (429, 503, délai dépassé)."""

def call_with_retry(call, fallback, attempts: int = 3, base: float = 0.5, sleep=time.sleep):
    """Réessaie les erreurs passagères puis bascule en mode dégradé."""
    for attempt in range(attempts):
        try:
            return call(timeout=30)  # jamais d'appel sans délai maximal
        except TransientError:
            if attempt < attempts - 1:
                # Attente exponentielle aléatoire : évite les rafales synchronisées
                sleep(random.uniform(0, base * 2 ** attempt))
    return fallback()
    # Les autres erreurs (400, 401) remontent : réessayer serait inutile

def down(timeout):
    raise TransientError

assert call_with_retry(down, lambda: "service dégradé", sleep=lambda s: None) == "service dégradé"
```

Vérifiez si votre SDK réessaie déjà, pour ne pas multiplier les tentatives.

### 3.2 Tech Lead
- Valider les sorties contre un schéma, avec des corrections bornées.
- Gérer troncature, refus et réponse invalide.
- Épingler les versions de modèle et planifier les migrations.
- Séparer tests déterministes et évaluations.
- Déployer en canary avec retour arrière.

```python
import json

CATEGORIES = {"facturation", "technique", "autre"}

def classify(ticket: str, llm, max_attempts: int = 2) -> str:
    """Obtient une catégorie valide ou échoue clairement."""
    prompt = f'Classe ce ticket. Réponds en JSON {{"category": ...}} : {ticket}'
    for _ in range(max_attempts):
        text, stop_reason = llm(prompt)  # llm est injecté : testable sans réseau
        if stop_reason == "refusal":
            break                        # inutile d'insister
        if stop_reason == "max_tokens":
            continue                     # réponse tronquée : ne pas l'interpréter
        try:
            category = json.loads(text)["category"]
            if category in CATEGORIES:
                return category
        except (json.JSONDecodeError, KeyError, TypeError):
            pass
        prompt += f"\nRéponse invalide. Catégories permises : {sorted(CATEGORIES)}"
    raise ValueError("classification impossible : router vers un humain")

replies = iter([("pas du JSON", "end_turn"), ('{"category": "technique"}', "end_turn")])
assert classify("Le VPN ne marche plus", lambda p: next(replies)) == "technique"
```

Les valeurs de `stop_reason` varient selon le fournisseur. Préférez les sorties structurées natives quand elles existent.

### 3.3 Expertise IA
- Choisir le modèle par tâche sur des évaluations internes.
- Placer le contenu stable en tête pour le prompt caching.
- Router selon la difficulté, mesurer le coût par résultat utile.
- Évaluer aussi le modèle de repli.

```python
def cheapest_passing(results: list[dict], min_quality: float) -> str:
    """Choisit le modèle au meilleur coût par réussite au-dessus du seuil."""
    eligible = [r for r in results if r["quality"] >= min_quality]
    if not eligible:
        raise ValueError("aucun modèle n'atteint le seuil")
    # Un modèle peu cher qui échoue souvent peut coûter plus par résultat utile
    return min(eligible, key=lambda r: r["cost_per_call"] / r["quality"])["model"]

# Valeurs fictives issues de VOTRE jeu d'évaluation
results = [
    {"model": "petit", "quality": 0.82, "cost_per_call": 0.001},
    {"model": "moyen", "quality": 0.94, "cost_per_call": 0.004},
    {"model": "grand", "quality": 0.97, "cost_per_call": 0.020},
]
assert cheapest_passing(results, min_quality=0.90) == "moyen"
```

### 3.4 Sécurité
- Clés côté serveur, en coffre, avec rotation.
- Minimiser les données, vérifier rétention et localisation.
- Valider et échapper les sorties avant HTML, SQL ou commande.
- Plafonner l'usage par utilisateur.

```python
import html
import os
import re

def load_key() -> str:
    """La clé vient de l'environnement ou d'un coffre, jamais du code source."""
    key = os.environ.get("LLM_API_KEY")
    if not key:
        raise RuntimeError("LLM_API_KEY manquante")
    return key

def redact(text: str) -> str:
    """Masque les e-mails avant envoi. Ne couvre pas les autres données personnelles."""
    return re.sub(r"[\w.+-]+@[\w-]+(\.[\w-]+)+", "[EMAIL]", text)

def render(model_output: str) -> str:
    """La sortie du modèle est échappée comme une saisie utilisateur."""
    return f"<p>{html.escape(model_output)}</p>"

assert redact("Contact : jean@example.com.") == "Contact : [EMAIL]."
assert "<script>" not in render("<script>alert(1)</script>")
```

### 3.5 Leadership
- Arbitrer qualité, coût, latence et dépendance au fournisseur.
- Associer tôt juridique, sécurité et DPO (RGPD, AI Act).
- Suivre un budget avec alertes et responsable.
- Documenter les décisions (ADR) et leurs conditions de réexamen.

```python
def budget_status(spent: float, budget: float, day: int, days_in_month: int) -> str:
    """Alerte sur la projection de fin de mois, avant que le budget soit consommé."""
    forecast = spent / day * days_in_month  # projection linéaire simple
    if spent >= budget:
        return "bloquer le non critique"
    if forecast > budget:
        return "alerter le responsable"
    return "ok"

assert budget_status(spent=400, budget=1000, day=10, days_in_month=30) == "alerter le responsable"
assert budget_status(spent=200, budget=1000, day=10, days_in_month=30) == "ok"
```

---

## 4. Reprendre un projet existant (legacy)

Ces pratiques s'appliquent aux trois types de projets. Règle d'or : **comprendre et mesurer avant de modifier**.

### 4.1 Architecture
- Cartographier l'existant à partir du code et des traces, pas seulement de la documentation.
- Créer des coutures (interfaces, injection de dépendances) autour des zones à changer.
- Migrer progressivement (strangler fig) plutôt que tout réécrire.
- Pouvoir revenir à l'ancien chemin sans redéploiement.

```python
import zlib

def route(request_id: str, legacy, modern, percent: int):
    """Strangler fig : envoie une part croissante du trafic vers le nouveau code."""
    # Hachage stable : une même requête suit toujours le même chemin
    bucket = zlib.crc32(request_id.encode()) % 100
    if bucket < percent:                 # percent=0 : retour arrière immédiat
        return modern(request_id)
    return legacy(request_id)

old = lambda r: "ancien"
new = lambda r: "nouveau"
assert route("req-1", old, new, percent=0) == "ancien"
assert route("req-1", old, new, percent=100) == "nouveau"
```

### 4.2 Tech Lead
- Écrire des tests de caractérisation avant de refactorer.
- Séparer les commits de refactoring des changements de comportement.
- Prioriser la dette là où le code change souvent et casse.
- Améliorer par petits pas, sur le code que l'on touche.

```python
def legacy_price(quantity, vip):
    """Code hérité, non documenté : on ne le modifie pas avant de l'avoir figé."""
    p = quantity * 10
    if quantity > 10:
        p = p * 0.9
    if vip and quantity != 13:   # bizarrerie : bug ou règle métier ?
        p -= 5
    return p

def refactored_price(quantity, vip):
    """Version plus lisible, qui conserve volontairement la bizarrerie."""
    total = quantity * 10 * (0.9 if quantity > 10 else 1)
    return total - (5 if vip and quantity != 13 else 0)

def characterize(func) -> dict:
    """Photographie le comportement actuel, juste ou non, sur de nombreuses entrées."""
    return {(q, vip): round(func(q, vip), 2) for q in range(50) for vip in (False, True)}

# La moindre différence de comportement fait échouer le test
assert characterize(refactored_price) == characterize(legacy_price)
```

Une bizarrerie se corrige ensuite dans un changement distinct, après confirmation du métier.

### 4.3 Expertise IA
- Établir une référence (qualité, coût, latence) avant tout changement de modèle ou de prompt.
- Retrouver les prompts et paramètres dispersés dans le code et les versionner.
- Comparer ancien et nouveau en mode fantôme, cas par cas.
- Avec un assistant de code, exiger des preuves (tests, références) et relire ses changements.

```python
def shadow_compare(inputs: list[str], current, candidate) -> list[dict]:
    """Exécute les deux versions et liste les divergences à faire relire."""
    differences = []
    for item in inputs:
        before = current(item)        # seule réponse servie à l'utilisateur
        try:
            after = candidate(item)   # observée, jamais servie
        except Exception as error:    # le candidat ne doit rien casser
            after = f"erreur : {type(error).__name__}"
        if before != after:
            differences.append({"input": item, "current": before, "candidate": after})
    return differences

diff = shadow_compare(["A", "b"], current=str.lower, candidate=lambda s: s)
assert diff == [{"input": "A", "current": "a", "candidate": "A"}]
```

Le candidat doit être sans effet de bord. En production, exécutez-le de façon asynchrone et comparez les textes générés avec une évaluation plutôt qu'à l'identique.

### 4.4 Sécurité
- Chercher les secrets dans le code **et** l'historique, puis révoquer ceux qui ont fuité.
- Inventorier les dépendances et leurs vulnérabilités.
- Recenser les flux de données envoyés aux modèles.
- Vérifier la licence et la politique interne avant de confier le code à un outil d'IA.

```python
import re

# Motifs indicatifs : un outil spécialisé en couvre bien davantage
SECRET_PATTERNS = {
    "clé de type sk-": re.compile(r"\bsk-[A-Za-z0-9_-]{20,}"),
    "mot de passe en dur": re.compile(r"(?i)password\s*=\s*['\"][^'\"]+['\"]"),
}

def find_secrets(source: str) -> list[tuple[int, str]]:
    """Signale la ligne et le type, sans jamais recopier le secret dans le rapport."""
    return [
        (number, label)
        for number, line in enumerate(source.splitlines(), start=1)
        for label, pattern in SECRET_PATTERNS.items()
        if pattern.search(line)
    ]

sample = "import os\nPASSWORD = 'exemple-factice'\nkey = os.environ['KEY']"
assert find_secrets(sample) == [(2, "mot de passe en dur")]
```

Retirer un secret du code ne suffit pas : il reste dans l'historique et doit être révoqué.

### 4.5 Leadership
- Écouter l'équipe et comprendre les choix passés avant de les juger.
- Obtenir un premier gain modeste et visible.
- Présenter la dette en risques et en coûts pour le métier.
- Réduire la dépendance à une seule personne (binômage, ADR, documentation).

```python
def hotspots(files: list[dict], top: int = 2) -> list[str]:
    """Priorise la dette : fichiers à la fois complexes et souvent modifiés."""
    ranked = sorted(files, key=lambda f: f["changes"] * f["complexity"], reverse=True)
    return [
        # Un auteur unique signale un risque de perte de connaissance
        f["path"] + (" (un seul auteur)" if f["authors"] == 1 else "")
        for f in ranked[:top]
    ]

# Valeurs fictives : à tirer de l'historique git et d'un outil de complexité
files = [
    {"path": "billing.py", "changes": 40, "complexity": 30, "authors": 1},
    {"path": "old_export.py", "changes": 1, "complexity": 80, "authors": 1},
    {"path": "api.py", "changes": 25, "complexity": 12, "authors": 4},
]
assert hotspots(files) == ["billing.py (un seul auteur)", "api.py"]
```

### Les 30 premiers jours
1. **Semaine 1** : faire tourner le projet, lire les incidents, rencontrer l'équipe et les utilisateurs.
2. **Semaine 2** : cartographier les flux, mesurer la référence, traiter les risques de sécurité urgents.
3. **Semaine 3** : poser des tests de caractérisation sur les zones les plus risquées.
4. **Semaine 4** : livrer une petite amélioration et partager une feuille de route priorisée.
