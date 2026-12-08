# ✅ Check-list : une application d'agents de code prête pour la production

> Un **agent de code** ne se contente pas de répondre : il lit des fichiers, les modifie, exécute des commandes et recommence jusqu'au résultat.
>
> La règle à retenir : **un agent de code exécute du code que personne n'a encore relu.**
> Construisez comme si ce code pouvait être hostile.

---

## 🗺️ Vue d'ensemble

```text
Tâche ─► Environnement isolé et jetable ─► Boucle agent (lire · modifier · tester)
                                                   │
        Humain ◄── Pull request ◄── Vérification indépendante
```

| Domaine | La question à se poser |
|---|---|
| 🏗️ [Architecture](#️-1-architecture) | La boucle s'arrête-t-elle, et le travail est-il vraiment vérifié ? |
| 🔐 [Sécurité](#-2-sécurité) | Quel est le pire que l'agent puisse faire ? |
| ⚙️ [MLOps](#️-3-mlops) | Comment savoir qu'il réussit mieux qu'avant ? |
| 🧭 [Leadership](#-4-leadership) | Qui est responsable du code qu'il écrit ? |

**Priorités**

- 🔴 **Bloquant** : pas de mise en production sans.
- 🟠 **Important** : à traiter dans les premières semaines.

**À propos des exemples**

- Ils utilisent le SDK Python `anthropic` et Docker. Les principes valent pour d'autres outils.
- Ce sont des extraits pédagogiques : `store`, `vault`, `git`, `log` ou `tickets` désignent vos propres composants.

---

## 🏗️ 1. Architecture

### 1.0 🟠 Avant tout : faut-il écrire votre propre boucle ?

Écrire un agent fiable demande du travail. Trois options existent :

| Option | Vous gérez | À choisir si |
|---|---|---|
| **Managed Agents** (Anthropic, en bêta) | La configuration et vos outils | Vous ne voulez héberger ni la boucle ni le bac à sable |
| **Claude Agent SDK** | L'hébergement | Vous voulez une boucle et des outils de code prêts à l'emploi |
| **API + votre boucle** | Tout | Vous avez besoin d'un contrôle total |

Les exemples suivants montrent la troisième option, car elle rend chaque mécanisme visible. **Les principes de sécurité s'appliquent aux trois.**

---

### 1.1 🔴 Borner la boucle et lire `stop_reason`

**Pourquoi ?** Un agent peut tourner en rond toute la nuit, et la facture avec lui.

❌ **Mauvaise pratique**

```python
while True:                                      # aucune limite
    r = client.messages.create(model=MODEL, max_tokens=1000,
                               tools=TOOLS, messages=messages)
    if "terminé" in r.content[0].text:           # fragile, parfois même pas du texte
        break
    block = r.content[-1]
    messages.append({"role": "user", "content": run(block.input["cmd"])})
    # tour de l'assistant perdu, résultat non relié à l'appel
```

✅ **Bonne pratique**

```python
import time
from dataclasses import dataclass

import anthropic

client = anthropic.Anthropic(timeout=600.0, max_retries=3)

@dataclass
class Budget:
    max_turns: int = 50
    max_seconds: float = 1800
    max_output_tokens: int = 400_000

def run_agent(task: str, tools: list, execute) -> str:
    budget, start, spent = Budget(), time.monotonic(), 0
    messages = [{"role": "user", "content": task}]
    bad_json = 0

    for _ in range(budget.max_turns):
        if time.monotonic() - start > budget.max_seconds or spent > budget.max_output_tokens:
            return "budget_exceeded"
        try:
            with client.beta.messages.stream(
                model="claude-opus-5-5",                 # à placer en configuration
                max_tokens=64_000,
                output_config={"effort": "high"},
                cache_control={"type": "ephemeral"},     # cache l'historique qui grossit
                tools=tools,
                messages=messages,
                betas=["server-side-fallback-2026-07-01"],   # repli si refus
                fallbacks="default",
            ) as stream:
                response = stream.get_final_message()
        except ValueError:                               # arguments d'outil illisibles
            bad_json += 1
            if bad_json > 2:
                return "invalid_tool_input"
            continue

        bad_json = 0
        spent += response.usage.output_tokens

        if response.stop_reason == "refusal":
            return "refused"
        if response.stop_reason == "max_tokens":
            return "truncated"                           # ne jamais exécuter un appel tronqué

        messages.append({"role": "assistant", "content": response.content})   # TOUT le contenu
        if response.stop_reason == "pause_turn":
            continue

        calls = [b for b in response.content if b.type == "tool_use"]
        if not calls:
            return "agent_finished"                      # « fini » ne veut pas dire « réussi »

        # tous les résultats dans UN SEUL message
        messages.append({"role": "user", "content": [execute(c) for c in calls]})

    return "max_turns"
```

- [ ] Limites de tours, de durée et de tokens
- [ ] Chaque fin anormale a un statut explicite
- [ ] Annulation possible à tout moment
- [ ] Détection des répétitions (même appel, même erreur)

---

### 1.2 🔴 Concevoir des outils précis, avec des erreurs utiles

**Pourquoi ?** L'agent ne comprend votre système qu'à travers ses outils. Un message d'erreur clair lui permet de se corriger.

❌ **Mauvaise pratique**

```python
TOOLS = [{"name": "do", "description": "fait des choses",
          "input_schema": {"type": "object"}}]

def execute(call):
    result = eval(call.input["code"])      # tout est permis ; une exception arrête tout
    return str(result)
```

✅ **Bonne pratique**

```python
from pathlib import Path
from pydantic import BaseModel, ConfigDict, ValidationError

TOOLS = [{
    "name": "edit_file",
    "description": "Remplace un extrait dans un fichier du projet. "
                   "L'extrait old doit apparaître exactement une fois.",
    "eager_input_streaming": True,   # les gros contenus arrivent au fil de l'eau
    "input_schema": {
        "type": "object",
        "properties": {"path": {"type": "string"},
                       "old": {"type": "string"},
                       "new": {"type": "string"}},
        "required": ["path", "old", "new"],
        "additionalProperties": False,
    },
}]

class EditArgs(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    path: str
    old: str
    new: str

def edit_file(root: Path, a: EditArgs) -> str:
    target = safe_path(root, a.path)                     # voir 2.2
    content = target.read_text(encoding="utf-8")
    count = content.count(a.old)
    if count != 1:
        raise ValueError(f"extrait trouvé {count} fois : ajoutez des lignes de contexte")
    target.write_text(content.replace(a.old, a.new), encoding="utf-8")
    return f"{a.path} modifié"

def execute(call, root: Path) -> dict:
    result = {"type": "tool_result", "tool_use_id": call.id}
    try:
        if call.name != "edit_file":
            raise ValueError("outil inconnu")
        result["content"] = edit_file(root, EditArgs.model_validate(call.input))
    except (ValidationError, ValueError, OSError) as e:
        result["content"], result["is_error"] = str(e)[:2000], True   # l'agent peut corriger
    return result
```

> 💡 Dans la boucle 1.1, `execute` reçoit seulement l'appel : liez `root` avec `functools.partial(execute, root=workspace)`.

- [ ] Peu d'outils, noms et descriptions sans ambiguïté
- [ ] Arguments validés avant exécution
- [ ] Les erreurs reviennent à l'agent avec `is_error`

---

### 1.3 🔴 Protéger le contexte

**Pourquoi ?** Un seul log de 50 000 lignes peut saturer le contexte et noyer l'information utile.

❌ **Mauvaise pratique**

```python
output = subprocess.run(["pytest", "-vv"], capture_output=True, text=True).stdout
messages.append(tool_result(call.id, output))      # tout, quelle que soit la taille

del messages[1:10]                                 # « pour faire de la place »
```

✅ **Bonne pratique**

```python
def clip(output: str, log_path: str, limit: int = 20_000) -> str:
    if len(output) <= limit:
        return output
    head, tail = output[:limit // 4], output[-limit * 3 // 4:]   # la fin contient l'erreur
    return (f"{head}\n[... {len(output) - limit} caractères coupés, "
            f"sortie complète : {log_path} ...]\n{tail}")
```

> ⚠️ Gardez l'historique en **ajout seul**. Le réécrire casse le cache et peut invalider les blocs de raisonnement.
> Pour les longues tâches : compaction côté serveur, nettoyage géré par l'API, ou nouvel agent avec un résumé écrit.

- [ ] Sorties d'outils tronquées intelligemment, version complète consultable
- [ ] Consignes du projet (build, tests, conventions) dans un fichier versionné
- [ ] Stratégie définie pour les tâches longues

---

### 1.4 🔴 Vérifier le résultat hors de l'agent

**Pourquoi ?** « J'ai corrigé le bug » est une affirmation, pas une preuve. Un agent peut aussi faire passer les tests en les modifiant.

❌ **Mauvaise pratique**

```python
if run_agent(task, TOOLS, execute) == "agent_finished":
    git.push("main")
```

✅ **Bonne pratique**

```python
from fnmatch import fnmatch

PROTECTED = ["tests/*", ".github/*", "conftest.py", "*/conftest.py", "pyproject.toml"]

def verify(changed_files: list[str], run_in_clean_sandbox) -> list[str]:
    problems = [f"fichier protégé modifié : {f}"
                for f in changed_files if any(fnmatch(f, p) for p in PROTECTED)]

    for command in (["ruff", "check", "."], ["mypy", "src"], ["pytest", "-q"]):
        if run_in_clean_sandbox(command).returncode != 0:
            problems.append(f"échec : {' '.join(command)}")
    return problems
```

> 💡 Si la tâche demande d'écrire des tests, autorisez-le, mais faites relire ces modifications explicitement.

- [ ] La réussite est décidée par le code, pas par le modèle
- [ ] Vérification dans un environnement neuf
- [ ] Modification des tests, de la CI ou des règles signalée

---

### 1.5 🟠 Pouvoir reprendre une tâche

❌ **Mauvaise pratique**

```python
messages = []   # en mémoire : un redémarrage perd 40 minutes de travail
```

✅ **Bonne pratique**

```python
async def run_step(task_id: str, call) -> dict:
    done = await store.get_result(task_id, call.id)
    if done is not None:
        return done                       # déjà exécuté : pas de deuxième effet de bord

    await store.mark_started(task_id, call.id)
    result = await execute_async(call)
    await store.save_result(task_id, call.id, result)
    return result
```

> ⚠️ Un arrêt entre le début et la fin d'un appel laisse un état **inconnu**. Pour une action externe, vérifiez ce qui s'est passé avant de la rejouer.

- [ ] Historique et état persistés à chaque étape
- [ ] Une tâche = un environnement = une branche
- [ ] File d'attente et limite de tâches en parallèle

---

## 🔐 2. Sécurité

> **Règle d'or :** la sécurité vient de ce que l'environnement **interdit**, pas de ce que le prompt **demande**.

### 2.1 🔴 Exécuter dans un bac à sable jetable

❌ **Mauvaise pratique**

```python
subprocess.run(command, shell=True)   # sur votre serveur, avec tous vos droits
```

✅ **Bonne pratique**

```python
import subprocess
import uuid

def run_sandboxed(command: list[str], workspace: str, timeout: int = 300):
    name = f"agent-{uuid.uuid4().hex}"
    docker = [
        "docker", "run", "--rm", "--name", name,
        "--network", "none",                      # aucun réseau
        "--read-only", "--tmpfs", "/tmp",
        "--user", "1000:1000",
        "--cap-drop", "ALL",
        "--security-opt", "no-new-privileges",
        "--memory", "2g", "--cpus", "2", "--pids-limit", "256",
        "--volume", f"{workspace}:/workspace", "--workdir", "/workspace",
        "agent-runtime:1.4.2",                    # image figée, dépendances préinstallées
        *command,
    ]
    try:
        return subprocess.run(docker, capture_output=True, text=True,
                              errors="replace", timeout=timeout)
    except subprocess.TimeoutExpired:
        subprocess.run(["docker", "kill", name], capture_output=True)   # sinon il continue
        raise
```

> ⚠️ Un conteneur seul n'est pas une frontière parfaite. Pour du code réellement non fiable ou multi-client, préférez **gVisor** ou des **micro-VM**.

- [ ] Environnement neuf par tâche, détruit ensuite
- [ ] Jamais de socket Docker ni de dossier personnel monté
- [ ] Limites CPU, mémoire, disque, processus, durée
- [ ] Une liste de commandes autorisées **ne remplace pas** le bac à sable (`pytest` exécute n'importe quel code)

---

### 2.2 🔴 Confiner les accès aux fichiers

❌ **Mauvaise pratique**

```python
def read_file(path: str) -> str:
    return open(path).read()          # "../../.ssh/id_rsa" passe sans problème
```

✅ **Bonne pratique**

```python
from pathlib import Path

DENIED_NAMES = {".env", ".git", ".ssh", ".aws", "id_rsa"}

def safe_path(root: Path, requested: str) -> Path:
    root = root.resolve()
    target = (root / requested).resolve()          # suit les liens symboliques
    if not target.is_relative_to(root):
        raise ValueError("chemin hors du projet")
    if DENIED_NAMES & set(target.relative_to(root).parts):
        raise ValueError("fichier interdit")
    return target
```

> 💡 Idéalement, les outils de fichiers s'exécutent eux aussi **dans** le bac à sable.

- [ ] Racine du projet imposée
- [ ] Fichiers sensibles absents de l'environnement, pas seulement « interdits »

---

### 2.3 🔴 Ne donner aucun secret à l'agent

**Pourquoi ?** Tout ce que l'agent peut lire, il peut l'écrire dans un fichier, un log ou une pull request.

❌ **Mauvaise pratique**

```python
subprocess.run(cmd, env=os.environ)               # clés API, jetons de production...
system = f"Utilise ce jeton GitHub : {GITHUB_TOKEN}"
```

✅ **Bonne pratique**

```python
# le jeton reste HORS du bac à sable, dans un service de confiance
async def open_pull_request(task) -> str:
    token = await vault.short_lived_token(
        repo=task.repo,
        permissions={"contents": "write", "pull_requests": "write"},
        ttl_minutes=10,
    )
    branch = f"agent/{task.id}"                   # nom choisi par le code, pas par le modèle
    await git.push(task.workspace_snapshot, task.repo, branch, token)
    return await git.create_pr(task.repo, branch, token, draft=True)
```

- [ ] Aucun secret de production dans l'environnement d'exécution
- [ ] Jetons courts, limités à un dépôt
- [ ] Scan de secrets sur le diff **avant** publication
- [ ] Hooks et configuration Git du bac à sable jamais exécutés côté hôte

---

### 2.4 🔴 Traiter tout contenu lu comme non fiable

**Pourquoi ?** Un ticket, un README, un commentaire de code ou une page web peut contenir des instructions piégées. Aucun filtre ne les arrête toutes.

Le danger maximal apparaît quand ces **trois** éléments sont réunis :

> 🔓 accès à des données privées **+** 📥 contenu non fiable **+** 📤 possibilité d'envoyer vers l'extérieur

❌ **Mauvaise pratique**

```python
task = f"Fais tout ce que demande ce ticket public : {issue.body}"
sandbox = Sandbox(network="full", secrets=ALL_SECRETS)
```

✅ **Bonne pratique**

```python
from urllib.parse import urlsplit

ALLOWED_HOSTS = {"pypi.internal.example.com"}     # miroir interne

def egress_allowed(url: str) -> bool:             # appliqué par un proxy HORS du bac à sable
    parts = urlsplit(url)
    return parts.scheme == "https" and parts.hostname in ALLOWED_HOSTS

def capabilities(author_is_trusted: bool) -> dict:
    return {
        "network": "proxy" if author_is_trusted else "none",
        "can_open_pr": author_is_trusted,         # sinon un humain publie
        "production_access": False,               # jamais
    }
```

- [ ] Réseau fermé par défaut
- [ ] Droits réduits quand la demande vient de l'extérieur
- [ ] La CI des branches de l'agent n'expose aucun secret (le code poussé s'y exécute)

---

### 2.5 🔴 Demander l'accord humain au bon moment

**Pourquoi ?** Tout faire approuver fatigue, et on finit par cliquer sans lire. Réservez l'approbation à ce qui compte.

❌ **Mauvaise pratique**

```python
if action.model_says_safe:     # le modèle s'autorise lui-même
    execute(action)
```

✅ **Bonne pratique**

```python
AUTOMATIC = {"read_file", "edit_file", "run_tests", "search"}   # réversible et isolé
NEEDS_APPROVAL = {"add_dependency", "open_pr", "call_external_api"}

def decide(tool: str) -> str:
    if tool in AUTOMATIC:
        return "allow"
    if tool in NEEDS_APPROVAL:
        return "ask"
    return "deny"                  # tout le reste, y compris les nouveaux outils
```

- [ ] Interdiction par défaut
- [ ] La demande montre l'action **exacte** (commande, diff), pas un résumé du modèle
- [ ] Aucune action destructrice en production

---

### 2.6 🔴 Contrôler les dépendances

**Pourquoi ?** Un modèle peut inventer un nom de paquet. Des attaquants publient justement ces noms.

❌ **Mauvaise pratique**

```python
run(f"pip install {package_suggested_by_agent}")
```

✅ **Bonne pratique**

```python
import re

APPROVED = {"requests", "pydantic", "httpx"}

def check_dependency(requirement: str) -> str:
    match = re.fullmatch(r"([A-Za-z0-9][A-Za-z0-9._-]*)==([0-9][\w.]*)", requirement)
    if not match:
        raise ValueError("format attendu : nom==version (ni URL, ni option pip)")
    name = re.sub(r"[-_.]+", "-", match[1]).lower()
    return "allow" if name in APPROVED else "ask"

# installation depuis le miroir interne, avec empreintes :
# pip install --require-hashes -r requirements.lock
```

- [ ] Versions figées et empreintes vérifiées
- [ ] Nouvelle dépendance = validation humaine
- [ ] Analyse de vulnérabilités et de licences sur le diff

---

## ⚙️ 3. MLOps

### 3.1 🔴 Évaluer sur de vraies tâches, plusieurs fois

**Pourquoi ?** Le même agent, sur la même tâche, peut réussir puis échouer. Un seul essai ne prouve rien.

❌ **Mauvaise pratique**

```python
run_agent("écris une fonction fibonacci", TOOLS, execute)   # « ça marche ! »
```

✅ **Bonne pratique**

```python
from dataclasses import dataclass
from statistics import mean

@dataclass(frozen=True)
class EvalTask:
    id: str
    repo_commit: str           # état du dépôt avant la correction
    prompt: str
    hidden_tests: str          # jamais visibles par l'agent

def evaluate(tasks: list[EvalTask], trials: int = 5) -> dict:
    rates, costs = {}, []
    for task in tasks:
        outcomes = []
        for _ in range(trials):
            with fresh_sandbox(task.repo_commit) as box:    # aucun accès à l'historique futur
                run = box.run_agent(task.prompt)
                outcomes.append(box.run_hidden_tests(task.hidden_tests))
                costs.append(run.cost_usd)
        rates[task.id] = mean(outcomes)

    return {"success": mean(rates.values()),
            "cost_per_success": sum(costs) / max(1, sum(r * trials for r in rates.values())),
            "by_task": rates}
```

- [ ] Tâches tirées de l'historique réel de vos dépôts
- [ ] Tâches difficiles, impossibles et piégées comprises
- [ ] Lecture régulière des transcriptions, pas seulement des scores
- [ ] Les évaluations ne contiennent pas la solution (historique Git, cache)

---

### 3.2 🔴 Versionner et comparer avant de déployer

❌ **Mauvaise pratique**

```python
SYSTEM_PROMPT += "\nSois plus prudent !!!"     # modifié en production, sans mesure
```

✅ **Bonne pratique**

```python
@dataclass(frozen=True)
class AgentConfig:
    model: str
    effort: str
    prompt_version: str
    tools_version: str
    image: str

def can_promote(baseline: dict, candidate: dict, safety_failures: int) -> bool:
    return (safety_failures == 0                                          # aucune tolérance
            and candidate["success"] >= baseline["success"] - 0.02
            and candidate["cost_per_success"] <= baseline["cost_per_success"] * 1.20)
```

> 💡 Les marges de 2 points et 20 % sont des exemples. Avec peu de tâches, l'écart mesuré peut n'être que du bruit.

- [ ] Modèle, prompts, outils et image versionnés ensemble
- [ ] Déploiement progressif et retour arrière
- [ ] Prompts revus à chaque changement de modèle (les consignes anciennes peuvent nuire)

---

### 3.3 🔴 Tracer chaque action

❌ **Mauvaise pratique**

```python
print("l'agent travaille...")
```

✅ **Bonne pratique**

```python
import json
import time

def audited(task_id: str, call, execute) -> dict:
    start = time.monotonic()
    result = execute(call)
    log.info(json.dumps({
        "task_id": task_id,
        "tool": call.name,
        "args": redact(call.input),           # masquer secrets et données personnelles
        "ok": not result.get("is_error", False),
        "duration_s": round(time.monotonic() - start, 2),
    }))
    return result
```

À surveiller :

- [ ] Taux de réussite vérifiée, par type de tâche
- [ ] Tours, durée et coût par tâche (médiane et p95)
- [ ] Erreurs d'outils, abandons, refus
- [ ] Tentatives d'accès interdits ⚠️

---

### 3.4 🟠 Maîtriser les coûts

❌ **Mauvaise pratique**

```python
system = f"Il est {datetime.now()}.\n{INSTRUCTIONS}"   # le cache ne sert jamais
tools = random.sample(TOOLS, len(TOOLS))               # ordre variable : même effet
```

✅ **Bonne pratique**

```python
system = INSTRUCTIONS                       # stable
tools = sorted(TOOLS, key=lambda t: t["name"])
# la date et le contexte variable vont dans le premier message utilisateur

def cache_hit_ratio(usage) -> float:
    total = (usage.input_tokens + usage.cache_read_input_tokens
             + usage.cache_creation_input_tokens)
    return usage.cache_read_input_tokens / total if total else 0.0
```

- [ ] Taux de cache surveillé
- [ ] Plafonds par tâche, par utilisateur et par jour
- [ ] Choix du modèle et de l'effort guidé par le **coût par tâche réussie**

---

## 🧭 4. Leadership

> Un agent peut produire du code plus vite qu'une équipe ne peut le relire.
> Le rôle du leadership : que la vitesse ne remplace pas la responsabilité.

### 4.1 🔴 Élargir l'autonomie par paliers

❌ **Mauvaise pratique**

```python
AGENT_PERMISSIONS = "admin"   # « pour aller plus vite »
```

✅ **Bonne pratique**

```python
from enum import IntEnum

class Autonomy(IntEnum):
    SUGGEST = 1        # propose un diff
    DRAFT_PR = 2       # ouvre une PR, relue par un humain
    LOW_RISK = 3       # fusion automatique : docs, formatage

def level_for(success_rate: float, tasks_done: int, incidents_90d: int,
              critical_repo: bool) -> Autonomy:
    if incidents_90d or tasks_done < 50:
        return Autonomy.SUGGEST
    if critical_repo or success_rate < 0.95:
        return Autonomy.DRAFT_PR
    return Autonomy.LOW_RISK
```

- [ ] Niveaux et critères écrits
- [ ] Rétrogradation automatique après incident
- [ ] Zones exclues définies (paiement, authentification, infrastructure...)

---

### 4.2 🔴 Garder un humain responsable de chaque changement

❌ **Mauvaise pratique**

```python
if ci_is_green:
    merge()            # « c'est l'agent qui l'a écrit »
```

✅ **Bonne pratique**

```python
def merge_blockers(pr) -> list[str]:
    checks = {
        "un humain commanditaire":           bool(pr.requested_by),
        "relu par une AUTRE personne":       bool(set(pr.human_approvers) - {pr.requested_by}),
        "CI réussie":                        pr.ci_passed,
        "taille relisible (< 400 lignes)":   pr.changed_lines < 400,
        "identifié comme écrit par un agent": "agent-generated" in pr.labels,
    }
    return [name for name, ok in checks.items() if not ok]
```

> 💡 Appliquez ces règles dans la plateforme Git (protection de branche, propriétaires de code), là où l'agent ne peut pas les modifier. Pour le niveau 3 (voir 4.1), définissez une exception écrite et étroite.

- [ ] « L'agent l'a fait » n'est jamais une explication suffisante
- [ ] Petites PR, avec description et preuves de test
- [ ] Temps de relecture prévu dans la planification

---

### 4.3 🟠 Mesurer la valeur, pas le volume

❌ **Mauvaise pratique**

```python
kpi = lines_of_code_generated      # récompense le bavardage et la dette
```

✅ **Bonne pratique**

```python
def health_metrics(prs: list) -> dict:
    merged = [p for p in prs if p.merged]
    return {
        "merge_rate": len(merged) / max(1, len(prs)),
        "revert_rate": sum(p.reverted for p in merged) / max(1, len(merged)),
        "review_hours": sum(p.review_hours for p in prs) / max(1, len(prs)),
        "cost_per_merged_pr": sum(p.cost_usd for p in prs) / max(1, len(merged)),
    }
```

- [ ] Mesure de référence **avant** le déploiement
- [ ] Qualité et satisfaction des développeurs suivies avec la vitesse
- [ ] Bilan régulier : continuer, ajuster ou arrêter

---

### 4.4 🔴 Se préparer à l'incident

❌ **Mauvaise pratique**

```python
# pour arrêter l'agent : trouver la bonne personne, puis redéployer
```

✅ **Bonne pratique**

```python
async def emergency_stop(reason: str, actor: str) -> None:
    await flags.set("agents_enabled", False)      # plus aucune nouvelle tâche
    await queue.cancel_all_running()
    await sandboxes.destroy_all(keep_logs=True)   # conserver les preuves
    await vault.revoke_agent_tokens()
    await tickets.create(priority="P1", title=reason, reporter=actor)
```

- [ ] Arrêt d'urgence testé régulièrement
- [ ] Runbooks : fuite de secret, action destructrice, dérive de coût
- [ ] Post-mortems sans blâme ; chaque incident devient un cas d'évaluation

---

### 4.5 🟠 Accompagner les équipes et le cadre légal

❌ **Mauvaise pratique**

```python
rollout = {"formation": None, "regles": "débrouillez-vous", "equipes": "toutes, lundi"}
```

✅ **Bonne pratique**

```python
rollout = {
    "pilote": "deux équipes volontaires, six semaines",
    "formation": ["rédiger une tâche claire", "relire un diff d'agent", "injection de prompt"],
    "referent": "lead-plateforme",
    "regles": "docs/politique-agents.md",
    "revues": ["juridique (licences, propriété)", "données (fournisseur, rétention)"],
}
```

- [ ] Règles d'usage connues : quels dépôts, quelles données
- [ ] Compétences entretenues, y compris chez les juniors
- [ ] Contrat fournisseur, licences et conformité validés

---

## 📋 Récapitulatif avant mise en production

### 🔴 Bloquant

| ☐ | Point | Section |
|---|---|---|
| ☐ | Boucle bornée, `stop_reason` traité | 1.1 |
| ☐ | Outils précis et validés | 1.2 |
| ☐ | Contexte protégé | 1.3 |
| ☐ | Vérification indépendante | 1.4 |
| ☐ | Bac à sable jetable | 2.1 |
| ☐ | Fichiers confinés | 2.2 |
| ☐ | Aucun secret accessible | 2.3 |
| ☐ | Contenu non fiable, réseau fermé | 2.4 |
| ☐ | Approbation humaine ciblée | 2.5 |
| ☐ | Dépendances contrôlées | 2.6 |
| ☐ | Évaluations sur de vraies tâches | 3.1 |
| ☐ | Configuration versionnée et comparée | 3.2 |
| ☐ | Journal d'audit | 3.3 |
| ☐ | Autonomie par paliers | 4.1 |
| ☐ | Humain responsable | 4.2 |
| ☐ | Arrêt d'urgence | 4.4 |

### 🟠 Dans les premières semaines

| ☐ | Point | Section |
|---|---|---|
| ☐ | Choix « construire ou utiliser » documenté | 1.0 |
| ☐ | Reprise des tâches | 1.5 |
| ☐ | Maîtrise des coûts | 3.4 |
| ☐ | Métriques de valeur | 4.3 |
| ☐ | Accompagnement des équipes | 4.5 |

---

## 🧨 Le test final

Posez ces cinq questions à votre équipe. Chaque réponse floue est un chantier.

1. Si l'agent décide de tout supprimer, **que perd-on** ?
2. Si un ticket contient des instructions piégées, **que peut-il sortir** ?
3. Si l'agent affirme avoir réussi, **qui le vérifie** ?
4. Si la facture double cette nuit, **qui le voit** ?
5. Si du code d'agent casse la production, **qui répond** ?

---

## 📚 Pour aller plus loin

- **OWASP Top 10 for LLM Applications** : injection de prompt, autonomie excessive
- **SLSA** : sécurité de la chaîne d'approvisionnement logicielle
- **NIST AI Risk Management Framework** : gouvernance des risques
- **Documentation de votre fournisseur** : modèles, paramètres et fonctions bêta évoluent vite, vérifiez-les avant de copier un exemple
