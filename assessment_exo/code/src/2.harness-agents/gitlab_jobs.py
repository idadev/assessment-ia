"""Traitements du daemon : issue ou MR, résultat local durable, aucun POST GitLab."""

from collections.abc import Callable
from dataclasses import asdict
import hashlib
import json
from pathlib import Path
import re
import time

from gitlab_checkout import Checkout, CheckoutError
from gitlab_collect import CollectedConversation, CollectionError, ReadCode
from gitlab_context import _history
from gitlab_live import LiveError, OpenRouter
from gitlab_output import (
    ExportTooLarge, check_export_size, encode_result, export_pair,
)
from gitlab_policy import Action, Kind, PolicyError, Status, is_mentioned, is_signed, render_comment
from gitlab_prompts import (
    Prompt, PromptError, ResultStatus, load_issue_reply_prompt, load_prompt, parse_result,
)
from gitlab_queue import SQLiteQueue
from gitlab_queue_types import DurableResult, Failed, Finished, Interrupted, Obsolete, ReplyToIssue, ResultReady
from gitlab_review import (
    _md, _no_secrets, _text, load_review_prompt, markdown_report, validate_findings,
)
from gitlab_revision import Revision, Selection
from gitlab_runtime import (
    GenerationRequest, ProviderReply, RunCode, RuntimeErrorClosed, Usage, _decode,
)
from gitlab_store import ConversationKey, JobStatus, Message, StoreError


CONTEXT_BYTES = 60000
RESPONSE_BYTES = 8192
TOOL_BYTES = 8192
SOURCE_BYTES = 262144


def load_daemon_prompt(kind, action) -> Prompt:
    """Même version pour l'admission et l'exécution, sans nouveau prompt implicite."""
    if kind is Kind.ISSUE and action is Action.REPLY:
        return load_issue_reply_prompt()
    return load_prompt(action) if action is Action.ANALYZE else load_review_prompt(action)


def _json(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True)


def _safe(value):
    # Le helper de revue parcourt les valeurs ; contrôler aussi les clés JSON.
    _no_secrets(value)
    _no_secrets(_json(value))


def _identity(key):
    return {"instance": key.instance, "project": key.project,
            "kind": key.kind.value, "iid": key.iid}


def _result(key, job, code, *, body=None, report=None, refs=None, criteria=None,
            sources=(), checkout_retained=False, coverage="supplied_context_only"):
    head = (job.revision if key.kind is Kind.MR_MAIN
            and re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}", job.revision) else None)
    return {
        "code": code.value, "simulated": False, "job_id": job.id,
        "action": job.action.value, "conversation": _identity(key),
        "sha": refs[2] if refs else head, "refs": list(refs) if refs else None,
        "input_digest": job.input_digest, "prompt_version": job.prompt_version,
        "body": body, "report": report, "tests": "not_executed",
        "gitlab_writes": 0, "publication": "not_published",
        "criteria": criteria or {}, "sources": list(sources),
        "checkout_retained": checkout_retained, "coverage": coverage,
    }


def _export_payloads(result):
    raw_json = encode_result(result)
    body = result["body"]
    if body is None:
        body = ("# Traitement local\n\nStatut : `" + result["code"] + "`.\n\n"
                "Tests non exécutés. Aucune publication GitLab.\n")
    raw_markdown = body.encode("utf-8")
    check_export_size(raw_json)
    check_export_size(raw_markdown)
    return raw_json, raw_markdown


def export_saved(store, key, job_id, output_dir):
    """Termine un export interrompu, sans collecte, checkout ou nouvelle inférence."""
    job = store.job(key, job_id)
    if job.durable is None:
        return None
    result = _decode(job.durable.encoded.encode())
    try:
        code = RunCode(result["code"])
        ready = job.status in (JobStatus.READY, JobStatus.PREPARED)
        if (job.status in (JobStatus.PENDING, JobStatus.RUNNING, JobStatus.PUBLISHING,
                           JobStatus.UNCERTAIN, JobStatus.PUBLISHED)
                or result["job_id"] != job.id or result["action"] != job.action.value
                or result["input_digest"] != job.input_digest
                or result["prompt_version"] != job.prompt_version
                or result.get("conversation", _identity(key)) != _identity(key)
                or result["body"] != job.result or result["tests"] != "not_executed"
                or result["gitlab_writes"] != 0 or result["publication"] != "not_published"
                or ready != (code is RunCode.READY)):
            raise ValueError
        if ready and isinstance(job.work, ReplyToIssue):
            if result["trigger_note"] != asdict(job.work.note):
                raise ValueError
        _safe(result)
    except (ValueError, KeyError, TypeError, RuntimeErrorClosed):
        raise LiveError("Résultat durable incohérent ; revue manuelle requise.") from None
    # Ne pas utiliser key.parts : ses noms historiques diffèrent de kind.value.
    parts = (key.instance, str(key.project), key.kind.value, str(key.iid))
    with export_pair(output_dir, parts, job.id, _export_payloads(result)):
        if job.status is JobStatus.READY:
            store.complete_prepared(key, job.id)
    return result


def _read_code(exc):
    return {
        ReadCode.CANCELLED: RunCode.CANCELLED, ReadCode.TIMEOUT: RunCode.TIMEOUT,
        ReadCode.NOT_FOUND: RunCode.OBSOLETE, ReadCode.CHANGED: RunCode.OBSOLETE,
    }.get(exc.code, RunCode.PROVIDER)


def _issue_reply_target(current, target, identity):
    for note in current.main_notes:
        comment = note.comment
        if (comment.id == target.id and comment.version == target.version and not note.system
                and not is_signed(comment.body, identity) and is_mentioned(comment.body, identity)):
            return asdict(target)
    raise RuntimeErrorClosed(RunCode.INVALID)


def _issue_report(parsed, key, digest, trigger_note):
    lines = [
        "# Réponse locale au ticket" if trigger_note else "# Analyse locale de l'issue", "",
        "**Tests non exécutés.** Aucun outil ni code du dépôt n'a été exécuté.",
        f"Faits fournis : issue #{key.iid}, instantané `{digest}`.",
    ]
    if trigger_note:
        lines.append(f"Note déclenchante : #{trigger_note['id']}, version `{trigger_note['version']}`.")
    lines.extend([
        "Les sections suivantes sont les propositions et déductions du modèle, "
        "pas des faits ou vérifications certifiés par le contrôleur.", "",
        "Statut : " + parsed.status.value,
    ])
    for name, text in parsed.sections:
        label = "facts — interprétation des faits fournis" if name == "facts" else name
        lines.extend(["", "## " + label, _md(text)])
    return "\n".join(lines) + "\n"


class _BoundedHTTP:
    """Borne aussi les GET de tarification effectués à l'intérieur du fournisseur."""

    def __init__(self, http, remaining):
        self.http, self.remaining = http, remaining

    def request(self, method, url, headers, *, timeout, max_bytes, body=None):
        response = self.http.request(method, url, headers, timeout=self.remaining(timeout),
                                     max_bytes=max_bytes, body=body)
        # Pour le POST, OpenRouter vérifie l'échéance après la lecture du coût.
        if method == "GET":
            self.remaining(timeout)
        return response


class _InferenceBudget:
    """Après tarification, revalide la source puis réserve le tour et le coût."""
    def __init__(self, store: SQLiteQueue, key: ConversationKey, job_id: str,
                 verify_source: Callable[[], CollectedConversation]):
        self.store, self.key, self.job_id = store, key, job_id
        self.verify_source = verify_source

    def reserved(self):
        return self.store.reserved()

    def reserve(self, job_id, report, *, turn=None):
        if job_id != self.job_id:
            raise LiveError("Réservation hors du job actif.")
        self.verify_source()  # Hors transaction SQLite.
        if not self.store.reserve_inference(self.key, job_id, turn or 1, RESPONSE_BYTES, report):
            raise _FinancialLimit(RunCode.BUDGET)

    def receipt(self, job_id, report, *, turn=None):
        if job_id != self.job_id:
            raise LiveError("Reçu hors du job actif.")
        self.store.receipt(self.key, job_id, turn or 1, report)

    def begin_settlement(self, turn: int) -> None:
        self.store.begin_settlement(self.key, self.job_id, turn)


class _FinancialLimit(RuntimeErrorClosed):
    pass


def process_job(settings, store: SQLiteQueue, key, job_id, source, http, *,
                 cancelled=lambda: False, fetcher=None) -> dict:
    """Prend un pending ; les résultats durables relèvent de la reprise d'export."""
    job = store.job(key, job_id)
    if job.status is not JobStatus.PENDING:
        raise LiveError("Calcul déjà engagé sans résultat exportable ; aucun rejeu.")
    if (not isinstance(key, ConversationKey)
            or key.kind not in (Kind.ISSUE, Kind.MR_MAIN)
            or key.project not in settings.forge.projects
            or key.instance != settings.instance
            or job.signature != settings.forge.identity.signature
            or job.action not in ((Action.ANALYZE, Action.REPLY) if key.kind is Kind.ISSUE
                                  else (Action.AUDIT, Action.REPLY))):
        raise RuntimeErrorClosed(RunCode.CAPABILITY)
    issue_reply = isinstance(job.work, ReplyToIssue)
    prompt = load_daemon_prompt(key.kind, job.action)
    if prompt.version != job.prompt_version:
        raise RuntimeErrorClosed(RunCode.OBSOLETE)
    if (not isinstance(settings.criteria, tuple) or len(settings.criteria) > 20
            or any(type(v) is not int or v <= 0 for v in (
                settings.job_seconds, settings.turns))
            or type(settings.tool_calls) is not int or not 0 <= settings.tool_calls <= 8):
        raise RuntimeErrorClosed(RunCode.INVALID)
    criteria = ({} if issue_reply else
                {f"C{i}": _text(text, 2000) for i, text in enumerate(settings.criteria, 1)})
    _safe(criteria)
    turns = min(job.turn_limit, settings.turns)
    commands = min(job.command_limit, settings.tool_calls) if key.kind is Kind.MR_MAIN else 0
    profile = Message(f"runtime:{job.id}:profile", "user", _json({
        "schema": 3, "mode": "daemon-readonly", "model": settings.model,
        "language": settings.language, "prompt_version": prompt.version,
        "criteria": criteria, "input_digest": job.input_digest,
        "tools": Checkout.tools if key.kind is Kind.MR_MAIN else (),
        "context_bytes": CONTEXT_BYTES, "response_bytes": RESPONSE_BYTES,
        "tool_bytes": TOOL_BYTES, "turns": turns, "commands": commands,
        "job_seconds": settings.job_seconds,
        "checkout_limits": asdict(settings.checkout_limits),
        "checkout_dir": str(Path(settings.checkout_dir).absolute()),
    }))
    _safe(profile.body)
    job = store.start(key, job.id, profile=profile,
                      output_limit=max(1, turns * RESPONSE_BYTES + commands * TOOL_BYTES))
    expires_at = job.running().deadline
    deadline = time.monotonic() + job.duration.total_seconds()
    checkout, revision, refs = None, None, None
    code, body, report = RunCode.READY, None, None
    budget_scope, fatal_read = None, None
    trigger_note = None

    def check():
        if cancelled():
            raise RuntimeErrorClosed(RunCode.CANCELLED)
        if time.monotonic() >= deadline or store.now() >= expires_at:
            raise RuntimeErrorClosed(RunCode.TIMEOUT)
        current = store.job(key, job.id)
        if (current.status is not JobStatus.RUNNING or current.input_digest != job.input_digest
                or current.runtime is None
                or current.runtime.profile_digest != hashlib.sha256(profile.body.encode()).hexdigest()):
            raise RuntimeErrorClosed(RunCode.OBSOLETE)
        snapshot = _decode(store.snapshot_body(job).encode())
        if load_daemon_prompt(key.kind, job.action).version != job.prompt_version:
            raise RuntimeErrorClosed(RunCode.OBSOLETE)
        return snapshot

    def remaining(maximum=30):
        check()
        value = min(maximum, deadline - time.monotonic(),
                    (expires_at - store.now()).total_seconds())
        if value <= 0:
            raise RuntimeErrorClosed(RunCode.TIMEOUT)
        return value

    def stopped():
        return (cancelled() or time.monotonic() >= deadline
                or store.now() >= expires_at)

    def verify_source():
        snapshot = check()
        current = source.current(key, timeout=remaining(), max_bytes=SOURCE_BYTES,
                                 cancelled=stopped)
        # payload.refs est un tuple, sa représentation JSON une liste.
        if (not isinstance(current, CollectedConversation) or current.key != key
                or current.status is not Status.OPENED or current.digest != job.input_digest
                or _json(current.payload) != _json(snapshot)):
            raise RuntimeErrorClosed(RunCode.OBSOLETE)
        if revision is not None:
            latest = source.revision(key, refs, timeout=remaining(), max_bytes=SOURCE_BYTES,
                                     cancelled=stopped)
            if latest != revision:
                raise RuntimeErrorClosed(RunCode.OBSOLETE)
        check()
        if checkout is not None:
            checkout.verify()
        return current

    def check_reserve(resource, maximum):
        check()
        current = store.job(key, job.id)
        limit = turns if resource == "turns" else commands
        if (getattr(current, resource) >= limit
                or current.runtime.output_reserved + maximum > current.runtime.output_limit):
            raise RuntimeErrorClosed(RunCode.BUDGET)

    try:
        snapshot = check()
        if key.kind is Kind.MR_MAIN:
            supplied = snapshot.get("refs")
            if (not isinstance(supplied, list) or len(supplied) != 3
                    or any(not isinstance(value, str)
                           or not re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}", value)
                           for value in supplied)
                    or supplied[2] != job.revision):
                raise RuntimeErrorClosed(RunCode.OBSOLETE)
            refs = tuple(supplied)
        _safe(snapshot)
        current = verify_source()
        if isinstance(job.work, ReplyToIssue):
            trigger_note = _issue_reply_target(current, job.work.note, settings.forge.identity)
        budget = _InferenceBudget(store, key, job.id, verify_source)
        budget.reserved()
        if key.kind is Kind.MR_MAIN:
            revision = source.revision(key, refs, timeout=remaining(), max_bytes=SOURCE_BYTES,
                                       cancelled=stopped)
            if (not isinstance(revision, Revision) or revision.project != key.project
                    or revision.selector != Selection(mr=key.iid)
                    or revision.refs != refs or revision.head != refs[2]):
                raise RuntimeErrorClosed(RunCode.OBSOLETE)
            checkout = Checkout(settings.checkout_dir, job.id, revision,
                                limits=settings.checkout_limits, cancelled=stopped)
            checkout.deadline = min(checkout.deadline, deadline)
            checkout.prepare(settings.forge.token, fetcher=fetcher)
        content = {
            "schema": 3, "snapshot": snapshot,
            "action": job.action.value,
            "tools": Checkout.tools if checkout else (),
            "tests": "not_executed", "publication": "not_published",
            "facts_are_supplied_sources_not_verified_truth": True,
            "model_deductions_are_unverified": True,
            "do_not_invent_controller_criteria": True,
            "coverage": "supplied_excerpts_only" if checkout else "issue_context_only_no_code",
        }
        if issue_reply:
            content["trigger_note"] = trigger_note
        else:
            content.update(
                explicit_criteria=criteria,
                history=_history(store.load(key), job, 0 if job.action is Action.REPLY else 3))
        if checkout:
            content.update(
                target={"name": revision.name, "head": revision.head,
                        "refs": revision.refs, "approved_shas": revision.approved_shas},
                changed_files=checkout.changed_files())
        _safe(content)
        context = _json(content)
        context_bytes = context.encode("utf-8")
        store.record_input(key, Message("daemon:context:" + job.id, "tool", _json({
            "bytes": len(context_bytes), "sha256": hashlib.sha256(context_bytes).hexdigest(),
        })))
        provider = OpenRouter(settings.api_key, settings.model, _BoundedHTTP(http, remaining),
                              Path(settings.output_dir) / "unused-reservation.json",
                              budget=budget, job_id=job.id, read_tools=checkout is not None,
                              before_post=budget.begin_settlement, after_cost=check)
        while True:
            transcript = tuple(m for m in store.load(key).messages
                               if m.source.startswith("daemon:tool:" + job.id + ":"))
            request = GenerationRequest(prompt, settings.language, settings.model, context,
                                        transcript, Checkout.tools if checkout else ())
            _safe({"prompt": prompt.text, "context": context,
                   "transcript": [asdict(m) for m in transcript]})
            if request.size > CONTEXT_BYTES:
                raise RuntimeErrorClosed(RunCode.CONTEXT)
            check_reserve("turns", RESPONSE_BYTES)
            try:
                reply = provider.generate(request, timeout=remaining(), max_bytes=RESPONSE_BYTES,
                                          cancelled=stopped)
            except (StoreError, LiveError, RuntimeErrorClosed, CollectionError, CheckoutError,
                    TimeoutError, KeyboardInterrupt):
                raise
            except Exception:
                raise RuntimeErrorClosed(RunCode.PROVIDER) from None
            check()
            if (not isinstance(reply, ProviderReply) or reply.model != settings.model
                    or not isinstance(reply.usage, Usage) or not isinstance(reply.payload, bytes)):
                raise RuntimeErrorClosed(RunCode.INVALID)
            if len(reply.payload) > RESPONSE_BYTES:
                raise RuntimeErrorClosed(RunCode.OUTPUT)
            data = _decode(reply.payload)
            _safe(data)
            reserved = store.job(key, job.id)
            store.record_input(key, Message(f"daemon:turn:{job.id}:{reserved.turns}", "tool",
                                            _json({"model": reply.model, "usage": asdict(reply.usage)})))
            if data.get("type") == "refusal" and set(data) == {"type", "reason"}:
                raise RuntimeErrorClosed(RunCode.REFUSED)
            if data.get("type") == "final" and set(data) == {"type", "result"}:
                verify_source()
                if checkout:
                    report = validate_findings(data["result"], checkout, criteria)
                    body = markdown_report(report, revision, criteria)
                    code = {"complete": RunCode.READY, "partial": RunCode.PARTIAL,
                            "refused": RunCode.REFUSED}[report["status"]]
                    if job.action is Action.AUDIT and code is RunCode.PARTIAL:
                        code = RunCode.READY
                else:
                    parsed = parse_result(prompt, _json(data["result"]).encode(),
                                          max_bytes=RESPONSE_BYTES)
                    # Conserver les protections de rendu même pour un résultat local.
                    render_comment(parsed.body, settings.forge.identity)
                    if re.search(r"(?m)^\s*// Signed-by:|<!--\s*icdc:", parsed.body):
                        raise RuntimeErrorClosed(RunCode.INVALID)
                    report = {"status": parsed.status.value, "sections": dict(parsed.sections)}
                    body = _issue_report(parsed, key, job.input_digest, trigger_note)
                    code = {ResultStatus.COMPLETE: RunCode.READY,
                            ResultStatus.PARTIAL: RunCode.PARTIAL,
                            ResultStatus.REFUSED: RunCode.REFUSED}[parsed.status]
                _safe(report)
                _safe(body)
                break
            if (not checkout or set(data) != {"type", "name", "arguments"}
                    or data["type"] != "tool" or data["name"] not in Checkout.tools):
                raise RuntimeErrorClosed(RunCode.CAPABILITY)
            verify_source()
            check_reserve("commands", TOOL_BYTES)
            reserved = store.reserve_tool(key, job.id, TOOL_BYTES, _json(data))
            prefix = f"daemon:tool:{job.id}:{reserved.commands}"
            output = checkout.call(data["name"], data["arguments"], max_bytes=TOOL_BYTES)
            check()
            _safe(output)
            store.record_input(key, Message(prefix + ":receipt", "tool", _json(output)))
    except _FinancialLimit as exc:
        code, body, report = exc.code, None, None
        budget_scope = "shared_financial"
    except RuntimeErrorClosed as exc:
        code, body, report = exc.code, None, None
        if code is RunCode.BUDGET:
            budget_scope = "job_resource"
    except KeyboardInterrupt:
        code, body, report = RunCode.CANCELLED, None, None
    except TimeoutError:
        code, body, report = RunCode.TIMEOUT, None, None
    except CollectionError as exc:
        code = _read_code(exc)
        body, report = None, None
        if exc.code in (ReadCode.AUTHENTICATION, ReadCode.FORBIDDEN):
            fatal_read = exc
    except CheckoutError:
        code = (RunCode.CANCELLED if cancelled() else
                RunCode.TIMEOUT if stopped() else RunCode.TOOL)
        body, report = None, None
    except LiveError:
        # Notamment un coût supérieur au pire cas réservé : arrêter le daemon,
        # pas convertir un journal financier incohérent en simple résultat invalide.
        raise
    except (PromptError, PolicyError, ValueError, KeyError, TypeError, OSError):
        code, body, report = RunCode.INVALID, None, None
    finally:
        if checkout is not None:
            try:
                checkout.close()
            except Exception:
                code, body, report = RunCode.CLEANUP, None, None
    if body is not None:
        try:
            verify_source()
        except RuntimeErrorClosed as exc:
            code, body, report = exc.code, None, None
        except CollectionError as exc:
            code = _read_code(exc)
            body, report = None, None
            if exc.code in (ReadCode.AUTHENTICATION, ReadCode.FORBIDDEN):
                fatal_read = exc
        except TimeoutError:
            code, body, report = RunCode.TIMEOUT, None, None
        except CheckoutError:
            code = RunCode.CANCELLED if cancelled() else RunCode.TIMEOUT if stopped() else RunCode.TOOL
            body, report = None, None
    result = _result(
        key, job, code, body=body, report=report, refs=refs, criteria=criteria,
        sources=checkout.sources if checkout else (),
        checkout_retained=checkout is not None and checkout.owner is not None,
        coverage="supplied_excerpts_only" if checkout else "issue_context_only_no_code")
    result["budget_scope"] = budget_scope
    result["read_failure"] = fatal_read.code.value if fatal_read else None
    if trigger_note is not None:
        result["trigger_note"] = trigger_note
    try:
        _safe(result)
    except RuntimeErrorClosed:
        code = RunCode.INVALID
        result.update(code=code.value, body=None, report=None, sources=[])
    try:
        _export_payloads(result)
    except ExportTooLarge:
        # Alléger un diagnostic ne doit pas masquer la cause de l'échec.
        if result["body"] is not None or result["report"] is not None:
            code = RunCode.OUTPUT
        result.update(code=code.value, body=None, report=None, criteria={}, sources=[])
        _export_payloads(result)
    durable = DurableResult(_json(result), result["body"])
    outcome: Finished
    if code is RunCode.READY:
        outcome = ResultReady(durable)
    elif code is RunCode.OBSOLETE:
        outcome = Obsolete(durable)
    elif code in (RunCode.CANCELLED, RunCode.TIMEOUT, RunCode.PROVIDER, RunCode.TOOL):
        outcome = Interrupted(durable)
    else:
        outcome = Failed(durable)
    store.finish_run(key, job.id, outcome)
    # Toute erreur d'export laisse le résultat durable non acquitté, sans reset.
    result = export_saved(store, key, job.id, settings.output_dir)
    if fatal_read is not None:
        raise fatal_read
    return result
