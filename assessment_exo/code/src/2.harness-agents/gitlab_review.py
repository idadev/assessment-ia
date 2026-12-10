"""Revue sur checkout : collecte existante, outils fermés, preuves et Markdown local."""
from dataclasses import asdict
import hashlib
import json
from pathlib import Path
import re
from urllib.parse import quote

from gitlab_checkout import Checkout, CheckoutError, CheckoutLimits, contains_secret, private_directory
from gitlab_collect import CollectionError, ReadLimits
from gitlab_context import _history
from gitlab_live import HTTPS, InferenceBudget, LiveError, OpenRouter, load_env
from gitlab_policy import Action, Kind
from gitlab_poll import JobLimits, poll_once
from gitlab_prompts import Prompt
from gitlab_revision import RevisionReader, Selection
from gitlab_runtime import GenerationRequest, ProviderReply, RunCode, RuntimeErrorClosed, Usage, _decode
from gitlab_store import ConversationKey, JobStatus, Message, Store
from gitlab_output import export_bytes, export_result


APP = Path(__file__).resolve().parent
MAX_TURNS = 6
MAX_TOOLS = 8


def load_review_prompt(action):
    if action not in (Action.AUDIT, Action.REPLY):
        raise LiveError("Action de revue locale invalide.")
    text = (APP / "prompts/revue-locale.md").read_text(encoding="utf-8")
    return Prompt(action, text)


def _json(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True)


def _text(value, maximum=4000):
    if (not isinstance(value, str) or not value.strip() or len(value.encode()) > maximum
            or any(ord(c) < 32 and c not in "\n\t" for c in value) or contains_secret(value)):
        raise RuntimeErrorClosed(RunCode.INVALID)
    return value


def _no_secrets(value):
    if isinstance(value, str) and contains_secret(value):
        raise RuntimeErrorClosed(RunCode.INVALID)
    if isinstance(value, dict):
        for item in value.values():
            _no_secrets(item)
    if isinstance(value, (tuple, list)):
        for item in value:
            _no_secrets(item)


def validate_findings(result, checkout, criteria):
    """Vérifie structure et provenance des citations, jamais la vérité de l'impact."""
    if (not isinstance(result, dict)
            or set(result) != {"status", "summary", "findings", "coverage"}
            or result["status"] not in ("complete", "partial", "refused")
            or not isinstance(result["findings"], list) or len(result["findings"]) > 10):
        raise RuntimeErrorClosed(RunCode.INVALID)
    _text(result["summary"])
    _text(result["coverage"])
    if not criteria and (result["findings"] or result["status"] == "complete"):
        raise RuntimeErrorClosed(RunCode.COVERAGE)
    for finding in result["findings"]:
        if not isinstance(finding, dict) or set(finding) != {
                "criterion", "path", "sha", "start", "end", "quote", "impact", "check"}:
            raise RuntimeErrorClosed(RunCode.INVALID)
        if finding["criterion"] not in criteria:
            raise RuntimeErrorClosed(RunCode.INVALID)
        for field in ("quote", "impact", "check", "path", "sha"):
            _text(finding[field])
        start, end = finding["start"], finding["end"]
        if type(start) is not int or type(end) is not int or not 1 <= start <= end <= start + 99:
            raise RuntimeErrorClosed(RunCode.INVALID)
        if not any(s["path"] == finding["path"] and s["sha"] == finding["sha"]
                   and s["start"] <= start <= end <= s["end"] for s in checkout.sources):
            raise RuntimeErrorClosed(RunCode.INVALID)
        lines = checkout.text(finding["path"], finding["sha"]).splitlines()[start - 1:end]
        if finding["quote"] != "\n".join(lines):
            raise RuntimeErrorClosed(RunCode.INVALID)
    return result


def _md(value):
    # Le modèle ne fournit ni HTML actif, ni lien/image dans le rapport.
    return re.sub(r"([\\`*{}\[\]()#+!<>|])", r"\\\1", " ".join(value.splitlines()))


def markdown_report(result, revision, criteria):
    lines = [
        "# Revue locale", "", f"Révision : `{revision.head}`",
        f"Cible : {_md(revision.name)}", "",
        "**Tests non exécutés.** Analyse statique ; aucun code du dépôt n'a été lancé.",
        "Références vérifiées par le contrôleur ; déductions du modèle non certifiées.",
        "", "## Synthèse", _md(result["summary"]), "", "## Couverture",
        _md(result["coverage"]), "", "## Constats",
    ]
    if not result["findings"]:
        lines.append("Aucun constat étayé retenu ; cela ne prouve pas l'absence de défaut.")
    for index, finding in enumerate(result["findings"], 1):
        url = (revision.web_url + "/-/blob/" + finding["sha"] + "/" +
               quote(finding["path"], safe="/") + f"#L{finding['start']}-{finding['end']}")
        lines.extend([
            "", f"### {index}. {_md(criteria[finding['criterion']])}",
            f"Source : [{_md(finding['path'])}:{finding['start']}-{finding['end']}]({url})",
            "", *("> " + _md(line) for line in finding["quote"].splitlines()),
            "", "**Impact proposé :** " + _md(finding["impact"]),
            "**Vérification proposée, non exécutée :** " + _md(finding["check"]),
        ])
    return "\n".join(lines) + "\n"


def review_trial(env_path, work, *, http=None, mr=None, branch=None, tag=None,
                 repository=False, criteria=(), budget_usd="1", workdir=None,
                 fetcher=None, cancelled=lambda: False, checkout_limits=CheckoutLimits()):
    env, config, configured_mr = load_env(env_path, require_mr=False)
    if repository and any(v is not None for v in (mr, branch, tag)):
        raise LiveError("Sélecteurs incompatibles.")
    selected_mr = (configured_mr if mr is None and branch is None and tag is None
                   and not repository else mr)
    selection = Selection(selected_mr, branch, tag)
    if not isinstance(criteria, tuple) or len(criteria) > 20:
        raise LiveError("Critères métier invalides.")
    business = {f"C{i}": _text(c, 2000) for i, c in enumerate(criteria, 1)}
    work = private_directory(work)
    for name in ("reservation.json", "result.json"):
        if (work / name).exists() or (work / name).is_symlink():
            raise LiveError("Ancien essai unique présent ; aucune migration implicite.")
    workdir = Path(workdir) if workdir is not None else APP / "workdir"
    instance = hashlib.sha256(config.url.encode()).hexdigest()
    key = ConversationKey(instance, config.projects[0],
                          Kind.MR_MAIN if selection.mr is not None else Kind.REPOSITORY,
                          selection.mr if selection.mr is not None else 1)
    http = http or HTTPS()
    limits = ReadLimits(100, 5, 100, 40, 131072, 262144, 10, 40)
    reader = RevisionReader(config, selection, http, limits)
    with Store(work / "state", max_conversations=1) as store:
        store.create(key)
        budget = InferenceBudget(store, key, env["OPENROUTER_API_KEY"],
                                 env["OPENROUTER_MODEL"], budget_usd)
        session = Message("checkout:session", "tool", _json({
            "schema": 1, "selection": asdict(selection), "criteria": business,
            "checkout_limits": asdict(checkout_limits), "turns": MAX_TURNS, "tools": MAX_TOOLS,
            "workdir": str(workdir.absolute())}))
        # Un changement de critères/cible ne transforme pas un résultat acquitté en nouvelle revue.
        store.record_input(key, session)
        batch = poll_once(config, reader, store, JobLimits(180, MAX_TURNS, MAX_TOOLS),
                          prompt_loader=load_review_prompt)[0]
        admission = batch.admissions[0]
        if admission.job_id is None:
            if admission.decision.action is Action.WAIT and admission.decision.reason != "inactive":
                return {"code": "no_change", "simulated": False, "gitlab_writes": 0}
            raise LiveError("Cible non admissible ou récupération requise.")
        job = next(j for j in store.load(key).jobs if j.id == admission.job_id)
        result_source = "checkout:result:" + job.id
        previous = next((m for m in store.load(key).messages if m.source == result_source), None)
        if previous is not None:
            result = json.loads(previous.body)
            _export(work, result)
            if job.status is JobStatus.READY:
                store.complete_prepared(key, job.id)
            return result
        if job.status is not JobStatus.PENDING:
            raise LiveError("Calcul déjà engagé sans résultat exportable ; aucun rejeu.")
        revision = reader.revision
        prompt = load_review_prompt(job.action)
        profile = Message(f"runtime:{job.id}:profile", "user", _json({
            "schema": 2, "mode": "checkout-readonly", "model": env["OPENROUTER_MODEL"],
            "prompt": prompt.version, "revision": asdict(revision), "criteria": business,
            "tools": Checkout.tools, "response_bytes": 8192, "tool_bytes": 8192}))
        store.bind_runtime(key, job.id, profile=profile, output_limit=131072)
        store.start(key, job.id)
        checkout = Checkout(workdir, job.id, revision, limits=checkout_limits, cancelled=cancelled)
        provider = OpenRouter(env["OPENROUTER_API_KEY"], env["OPENROUTER_MODEL"], http,
                              work / "unused-reservation.json", budget=budget,
                              job_id=job.id, read_tools=True)
        code, body, report = RunCode.READY, None, None

        def check_source():
            if cancelled():
                raise RuntimeErrorClosed(RunCode.CANCELLED)
            if store.now() >= job.expires_at:
                raise RuntimeErrorClosed(RunCode.TIMEOUT)
            current = reader.current(instance)
            if reader.revision != revision or current.digest != job.input_digest:
                raise RuntimeErrorClosed(RunCode.OBSOLETE)
            if load_review_prompt(job.action).version != job.prompt_version:
                raise RuntimeErrorClosed(RunCode.OBSOLETE)
            checkout.verify()

        try:
            checkout.prepare(config.token, fetcher=fetcher)
            snapshot = next(m for m in store.load(key).messages
                            if m.source == "gitlab:snapshot:" + job.input_digest)
            content = {
                "schema": 2, "snapshot": json.loads(snapshot.body),
                "explicit_criteria": business, "action": job.action.value,
                "target": {"name": revision.name, "head": revision.head, "refs": revision.refs,
                           "approved_shas": revision.approved_shas},
                "changed_files": checkout.changed_files(),
                "history": _history(store.load(key), job, 3),
                "tools": Checkout.tools, "tests": "not_executed",
                "coverage": "checkout_available_not_exhaustively_reviewed",
            }
            _no_secrets(content)
            context = _json(content)
            store.record_input(key, Message("checkout:context:" + job.id, "user", context))
            while True:
                check_source()
                current_job = next(j for j in store.load(key).jobs if j.id == job.id)
                if current_job.turns >= job.turn_limit:
                    raise RuntimeErrorClosed(RunCode.BUDGET)
                transcript = tuple(m for m in store.load(key).messages
                                   if m.source.startswith("checkout:tool:" + job.id + ":"))
                request = GenerationRequest(prompt, "fr", provider.model, context, transcript, Checkout.tools)
                if request.size > 60000:
                    raise RuntimeErrorClosed(RunCode.CONTEXT)
                store.reserve_call(key, job.id, "turns", max_bytes=8192)
                reply = provider.generate(request, timeout=30, max_bytes=8192, cancelled=cancelled)
                if (not isinstance(reply, ProviderReply) or reply.model != provider.model
                        or not isinstance(reply.usage, Usage) or len(reply.payload) > 8192):
                    raise RuntimeErrorClosed(RunCode.INVALID)
                data = _decode(reply.payload)
                if data.get("type") == "refusal":
                    raise RuntimeErrorClosed(RunCode.REFUSED)
                if data.get("type") == "final" and set(data) == {"type", "result"}:
                    report = validate_findings(data["result"], checkout, business)
                    body = markdown_report(report, revision, business)
                    check_source()
                    code = {"complete": RunCode.READY, "partial": RunCode.PARTIAL,
                            "refused": RunCode.REFUSED}[report["status"]]
                    break
                if (set(data) != {"type", "name", "arguments"} or data["type"] != "tool"
                        or data["name"] not in Checkout.tools):
                    raise RuntimeErrorClosed(RunCode.CAPABILITY)
                check_source()
                current_job = next(j for j in store.load(key).jobs if j.id == job.id)
                if current_job.commands >= job.command_limit:
                    raise RuntimeErrorClosed(RunCode.BUDGET)
                reserved = store.reserve_call(key, job.id, "commands", max_bytes=8192)
                source = f"checkout:tool:{job.id}:{reserved.commands}"
                store.record_input(key, Message(source + ":intent", "assistant", _json(data)))
                output = checkout.call(data["name"], data["arguments"])
                store.record_input(key, Message(source + ":receipt", "tool", _json(output)))
        except RuntimeErrorClosed as exc:
            code, body, report = exc.code, None, None
        except KeyboardInterrupt:
            code, body, report = RunCode.CANCELLED, None, None
        except TimeoutError:
            code, body, report = RunCode.TIMEOUT, None, None
        except CollectionError:
            code, body, report = RunCode.OBSOLETE, None, None
        except CheckoutError:
            code, body, report = (RunCode.CANCELLED if cancelled() else RunCode.TOOL), None, None
        except (ValueError, KeyError, TypeError, OSError):
            code, body, report = RunCode.INVALID, None, None
        finally:
            try:
                checkout.close()
            except (CheckoutError, OSError):
                code, body, report = RunCode.CLEANUP, None, None
        state = (JobStatus.READY if code is RunCode.READY else
                 JobStatus.OBSOLETE if code is RunCode.OBSOLETE else
                 JobStatus.INTERRUPTED if code in (RunCode.CANCELLED, RunCode.TIMEOUT, RunCode.PROVIDER)
                 else JobStatus.FAILED)
        result = {
            "code": code.value, "simulated": False, "job_id": job.id, "action": job.action.value,
            "sha": revision.head, "refs": list(revision.refs) if revision.refs else None,
            "selection": asdict(selection),
            "input_digest": job.input_digest, "prompt_version": prompt.version,
            "body": body, "report": report, "gitlab_writes": 0, "tests": "not_executed",
            "publication": "not_published",
            "criteria": business,
            "sources": checkout.sources, "checkout_retained": checkout.owner is not None,
            "coverage": "supplied_excerpts_only",
        }
        # Statut, corps et résultat exportable dans le même commit TOML.
        store.finish_run(key, job.id, status=state, body=body,
                         message=Message(result_source, "tool", _json(result)))
        _export(work, result)
        if state is JobStatus.READY:
            store.complete_prepared(key, job.id)
        return result


def _export(work, result):
    path = work / "results" / result["job_id"]
    export_result(path.with_suffix(".json"), result)
    if result["body"] is not None:
        export_bytes(path.with_suffix(".md"), result["body"].encode())
