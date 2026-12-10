"""Boucle séquentielle sur doubles explicites ; ni fournisseur réel ni shell hôte."""

from dataclasses import asdict, dataclass
from enum import Enum
import hashlib
import json
import re
import time
from typing import Callable, Protocol

from gitlab_config import AgentIdentity
from gitlab_policy import Action, PolicyError, render_comment
from gitlab_prompts import Prompt, PromptError, ResultStatus, load_prompt, parse_result
from gitlab_store import ConversationKey, JobStatus, Message, Store, StoreError
from gitlab_context import ContextError, PreparedContext


class RunCode(str, Enum):
    READY = "result_ready"
    PARTIAL = "partial"
    REFUSED = "refused"
    INVALID = "invalid_response"
    PROVIDER = "provider_error"
    TOOL = "tool_error"
    CAPABILITY = "tool_not_allowed"
    BUDGET = "budget_exhausted"
    CONTEXT = "context_limit"
    OUTPUT = "output_limit"
    NO_PROGRESS = "no_progress"
    TIMEOUT = "timeout"
    CANCELLED = "cancelled"
    OBSOLETE = "obsolete_input"
    CLEANUP = "cleanup_failed"
    COVERAGE = "incomplete_review_context"


class RuntimeErrorClosed(RuntimeError):
    def __init__(self, code):
        self.code = RunCode(code)
        super().__init__(f"Traitement arrêté : {self.code.value}.")


def _integer(value, minimum=0):
    if type(value) is not int or not minimum <= value <= 2**63 - 1:
        raise RuntimeErrorClosed(RunCode.INVALID)


def _text(value):
    if not isinstance(value, str) or not value.strip() or "\x00" in value:
        raise RuntimeErrorClosed(RunCode.INVALID)
    try:
        value.encode("utf-8")
    except UnicodeError:
        raise RuntimeErrorClosed(RunCode.INVALID) from None
    return value


def _json(value):
    return json.dumps(value, ensure_ascii=True, sort_keys=True, separators=(",", ":"))


def _object(pairs):
    result = {}
    for name, value in pairs:
        if name in result:
            raise RuntimeErrorClosed(RunCode.INVALID)
        result[name] = value
    return result


def _decode(raw):
    try:
        value = json.loads(raw.decode("utf-8"), object_pairs_hook=_object)
        if not isinstance(value, dict):
            raise ValueError
        return value
    except (ValueError, TypeError, UnicodeError, RecursionError):
        raise RuntimeErrorClosed(RunCode.INVALID) from None


@dataclass(frozen=True)
class RunLimits:
    context_bytes: int
    response_bytes: int
    tool_output_bytes: int
    output_bytes: int
    command_bytes: int
    provider_seconds: int
    tool_seconds: int
    repeated_commands: int

    def __post_init__(self):
        for value in asdict(self).values():
            _integer(value, 1)


@dataclass(frozen=True)
class Usage:
    input_tokens: int | None = None
    output_tokens: int | None = None

    def __post_init__(self):
        for value in (self.input_tokens, self.output_tokens):
            if value is not None:
                _integer(value)


@dataclass(frozen=True)
class ProviderReply:
    model: str
    payload: bytes
    usage: Usage = Usage()


@dataclass(frozen=True)
class GenerationRequest:
    prompt: Prompt
    language: str
    model: str
    context: str
    transcript: tuple[Message, ...]
    tools: tuple[str, ...]

    @property
    def size(self):
        return len(_json({
            "system": self.prompt.text, "language": self.language, "model": self.model,
            "context": self.context, "messages": [asdict(m) for m in self.transcript],
            "tools": self.tools,
        }).encode())


class Provider(Protocol):
    simulated: bool
    name: str
    model: str

    def generate(self, request: GenerationRequest, *, timeout: float,
                 max_bytes: int, cancelled: Callable) -> ProviderReply: ...


@dataclass(frozen=True)
class ExecutionTarget:
    key: ConversationKey
    job_id: str
    input_digest: str
    revision: str


@dataclass(frozen=True)
class ToolReply:
    exit_code: int
    output: bytes
    truncated: bool = False


class Executor(Protocol):
    simulated: bool
    target: ExecutionTarget

    def run(self, command: str, *, timeout: float, max_bytes: int,
            cancelled: Callable) -> ToolReply: ...

    def close(self) -> None: ...


class ExecutorFactory(Protocol):
    simulated: bool
    profile: str

    def open(self, target: ExecutionTarget, *, timeout: float,
             cancelled: Callable) -> Executor: ...


@dataclass(frozen=True)
class RunOutcome:
    code: RunCode
    job_id: str
    body: str | None
    simulated: bool = True


def _snapshot(record, job):
    snapshots = [m for m in record.messages if m.source.startswith("gitlab:snapshot:")]
    if (not snapshots or job.input_digest is None
            or snapshots[-1].source != f"gitlab:snapshot:{job.input_digest}"
            or hashlib.sha256(snapshots[-1].body.encode()).hexdigest() != job.input_digest):
        raise RuntimeErrorClosed(RunCode.OBSOLETE)
    data = _decode(snapshots[-1].body.encode())
    key = record.key
    if (data.get("schema") != 1 or data.get("instance") != key.instance
            or data.get("project") != key.project or data.get("iid") != key.iid
            or data.get("kind") != key.kind.value or data.get("status") != "opened"):
        raise RuntimeErrorClosed(RunCode.OBSOLETE)
    if job.action is Action.AUDIT:
        refs = data.get("refs")
        if not isinstance(refs, list) or len(refs) != 3 or refs[2] != job.revision:
            raise RuntimeErrorClosed(RunCode.OBSOLETE)
    # Le contexte E3-05 n'est pas un diff de code : ne jamais annoncer sa couverture complète.
    return _json({"snapshot": data, "code_coverage": "metadata_only_no_diff"})


def _profile(job, provider, language, limits, factory, context=None):
    for value in (provider.name, provider.model):
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.:/-]{0,127}", _text(value)):
            raise RuntimeErrorClosed(RunCode.INVALID)
    if not isinstance(language, str) or not re.fullmatch(r"[A-Za-z][A-Za-z0-9-]{1,31}", language):
        raise RuntimeErrorClosed(RunCode.INVALID)
    values = {
        "schema": 1, "provider": provider.name, "model": provider.model,
        "simulated": getattr(provider, "simulated", None) is True,
        "language": language, "limits": asdict(limits), "prompt_version": job.prompt_version,
        "executor": _text(factory.profile) if factory else None,
    }
    if context is not None:
        values["context_digest"] = context.digest
    return Message(f"runtime:{job.id}:profile", "user", _json(values))


def run_job(store, key, job_id, provider, limits, *, identity, language,
             executor_factory=None, resume=False, cancelled=lambda: False,
            monotonic=time.monotonic, prepared_context=None, context_source=None,
            live_readonly=False):
    """Calcule un résultat prêt, sans acquittement, POST, retry ou reprise implicites."""
    if (not isinstance(store, Store) or not isinstance(key, ConversationKey)
            or not isinstance(identity, AgentIdentity) or not isinstance(limits, RunLimits)
            or type(resume) is not bool or type(live_readonly) is not bool
            or (not live_readonly and getattr(provider, "simulated", None) is not True)
            or (live_readonly and (executor_factory is not None or resume
                                  or getattr(provider, "readonly_live", None) is not True))
            or (executor_factory is not None
                and getattr(executor_factory, "simulated", None) is not True)):
        raise RuntimeErrorClosed(RunCode.CAPABILITY)
    record = store.load(key)
    job = next((j for j in record.jobs if j.id == job_id), None)
    if job is None or job.status not in (JobStatus.PENDING, JobStatus.INTERRUPTED):
        raise StoreError("Job non relançable ; récupération/rapprochement explicite requis.")
    if live_readonly and (job.turn_limit != 1 or job.command_limit != 0
                          or job.status is not JobStatus.PENDING
                          or prepared_context is None or not prepared_context.full_review
                          or getattr(context_source, "readonly_live", None) is not True):
        raise RuntimeErrorClosed(RunCode.CAPABILITY)
    if job.status is JobStatus.INTERRUPTED and not resume:
        raise StoreError("Reprise explicite requise.")
    if job.commands:
        # Sans l'exécuteur E3-07, ni preuve de son espace ni rejeu d'une commande après crash.
        raise StoreError("Revue de l'exécution précédente requise ; aucun rejeu shell.")
    prompt = load_prompt(job.action)
    if prompt.version != job.prompt_version or job.signature != identity.signature:
        raise StoreError("Identité ou prompt changé ; revue explicite requise.")
    context = _snapshot(record, job)
    if prepared_context is not None:
        if not isinstance(prepared_context, PreparedContext) or context_source is None:
            raise RuntimeErrorClosed(RunCode.CAPABILITY)
        prepared_context.validate(record, job)
        context = prepared_context.body
    profile = _profile(job, provider, language, limits, executor_factory, prepared_context)
    job = store.bind_runtime(key, job_id, profile=profile, output_limit=limits.output_bytes)
    simulated = not live_readonly
    model = provider.model
    provider_name = _decode(profile.body.encode())["provider"]
    deadline = monotonic() + max(0, (job.expires_at - store.now()).total_seconds())
    store.start(key, job_id)
    executor = None
    code, body = RunCode.READY, None
    prefix = f"runtime:{job_id}:"

    def check():
        if cancelled():
            raise RuntimeErrorClosed(RunCode.CANCELLED)
        if monotonic() >= deadline or store.now() >= job.expires_at:
            raise RuntimeErrorClosed(RunCode.TIMEOUT)
        current = store.load(key)
        _snapshot(current, job)
        if prepared_context is not None:
            try:
                prepared_context.validate(current, job)
            except ContextError:
                raise RuntimeErrorClosed(RunCode.OBSOLETE) from None
        if load_prompt(job.action).version != prompt.version:
            raise RuntimeErrorClosed(RunCode.OBSOLETE)

    def remaining(seconds):
        check()
        value = min(seconds, deadline - monotonic(),
                    (job.expires_at - store.now()).total_seconds())
        if value <= 0:
            raise RuntimeErrorClosed(RunCode.TIMEOUT)
        return value

    def reserve(resource, maximum):
        check()
        current = next(j for j in store.load(key).jobs if j.id == job_id)
        limit = current.turn_limit if resource == "turns" else current.command_limit
        cap = min(maximum, current.runtime.output_limit - current.runtime.output_reserved)
        if getattr(current, resource) >= limit or cap <= 0:
            raise RuntimeErrorClosed(RunCode.BUDGET)
        updated = store.reserve_call(key, job_id, resource, max_bytes=cap)
        return updated, cap

    def event(suffix, role, data):
        store.append_message(key, Message(prefix + suffix, role, _json(data)))

    def verify_source():
        if prepared_context is not None:
            try:
                prepared_context.revalidate(
                    context_source, timeout=remaining(prepared_context.limits.source_seconds),
                    cancelled=cancelled)
            except ContextError as exc:
                code = {"obsolete": RunCode.OBSOLETE, "timeout": RunCode.TIMEOUT,
                        "cancelled": RunCode.CANCELLED}.get(exc.reason, RunCode.PROVIDER)
                raise RuntimeErrorClosed(code) from None
            check()

    try:
        verify_source()
        while True:
            check()
            record = store.load(key)
            transcript = tuple(m for m in record.messages if m.source.startswith(prefix)
                               and (m.source.endswith(":intent") or m.source.endswith(":receipt")))
            request = GenerationRequest(prompt, language, model, context, transcript,
                                        ("shell",) if executor_factory else ())
            if request.size > limits.context_bytes:
                raise RuntimeErrorClosed(RunCode.CONTEXT)
            reserved, cap = reserve("turns", limits.response_bytes)
            try:
                reply = provider.generate(request, timeout=remaining(limits.provider_seconds),
                                          max_bytes=cap, cancelled=cancelled)
            except TimeoutError:
                raise RuntimeErrorClosed(RunCode.TIMEOUT) from None
            except RuntimeErrorClosed:
                raise
            except Exception:
                raise RuntimeErrorClosed(RunCode.PROVIDER) from None
            check()
            if (not isinstance(reply, ProviderReply) or reply.model != model
                    or not isinstance(reply.usage, Usage) or not isinstance(reply.payload, bytes)):
                raise RuntimeErrorClosed(RunCode.INVALID)
            if len(reply.payload) > cap:
                raise RuntimeErrorClosed(RunCode.OUTPUT)
            response = _decode(reply.payload)
            event(f"turn:{reserved.turns}", "assistant", {
                "type": "provider_receipt", "model": reply.model, "provider": provider_name,
                "simulated": simulated, "usage_reported": asdict(reply.usage),
            })
            kind = response.get("type")
            if kind == "refusal" and set(response) == {"type", "reason"}:
                body = render_comment("Status: refused\n\n" + _text(response["reason"]), identity)
                code = RunCode.REFUSED
                break
            if kind == "final" and set(response) == {"type", "result"}:
                try:
                    # Ne pas gonfler émojis/accents en escapes ASCII après le contrôle UTF-8.
                    raw_result = json.dumps(response["result"], ensure_ascii=False,
                                            separators=(",", ":")).encode("utf-8")
                except UnicodeError:
                    raise RuntimeErrorClosed(RunCode.INVALID) from None
                result = parse_result(prompt, raw_result, max_bytes=cap)
                if (result.status is ResultStatus.COMPLETE and job.action is Action.AUDIT
                        and (prepared_context is None or not prepared_context.full_review)):
                    raise RuntimeErrorClosed(RunCode.COVERAGE)
                body = render_comment(result.body, identity)
                code = {ResultStatus.COMPLETE: RunCode.READY, ResultStatus.PARTIAL: RunCode.PARTIAL,
                        ResultStatus.REFUSED: RunCode.REFUSED}[result.status]
                break
            if kind != "tool" or set(response) != {"type", "name", "arguments"}:
                raise RuntimeErrorClosed(RunCode.INVALID)
            arguments = response["arguments"]
            if (response["name"] != "shell" or executor_factory is None
                    or not isinstance(arguments, dict) or set(arguments) != {"command"}):
                raise RuntimeErrorClosed(RunCode.CAPABILITY)
            command = _text(arguments["command"])
            if len(command.encode()) > limits.command_bytes:
                raise RuntimeErrorClosed(RunCode.OUTPUT)
            previous = [_decode(m.body.encode())["command"] for m in transcript
                        if m.source.endswith(":intent")]
            if (len(previous) >= limits.repeated_commands
                    and all(c == command for c in previous[-limits.repeated_commands:])):
                raise RuntimeErrorClosed(RunCode.NO_PROGRESS)
            reserved, tool_cap = reserve("commands", limits.tool_output_bytes)
            event(f"command:{reserved.commands}:intent", "assistant",
                  {"type": "tool_intent", "name": "shell", "command": command})
            check()
            verify_source()
            try:
                if executor is None:
                    target = ExecutionTarget(key, job_id, job.input_digest, job.revision)
                    candidate = executor_factory.open(
                        target, timeout=remaining(limits.tool_seconds), cancelled=cancelled)
                    if (getattr(candidate, "simulated", None) is not True
                            or getattr(candidate, "target", None) != target):
                        raise RuntimeErrorClosed(RunCode.CAPABILITY)
                    # Ne ni utiliser ni nettoyer un handle appartenant à un autre job.
                    executor = candidate
                output = executor.run(command, timeout=remaining(limits.tool_seconds),
                                      max_bytes=tool_cap, cancelled=cancelled)
            except TimeoutError:
                raise RuntimeErrorClosed(RunCode.TIMEOUT) from None
            except RuntimeErrorClosed:
                raise
            except Exception:
                raise RuntimeErrorClosed(RunCode.TOOL) from None
            check()
            if (not isinstance(output, ToolReply) or type(output.exit_code) is not int
                    or not -255 <= output.exit_code <= 255
                    or type(output.truncated) is not bool or not isinstance(output.output, bytes)):
                raise RuntimeErrorClosed(RunCode.INVALID)
            if len(output.output) > tool_cap:
                raise RuntimeErrorClosed(RunCode.OUTPUT)
            event(f"command:{reserved.commands}:receipt", "tool", {
                "type": "tool_result", "exit_code": output.exit_code,
                "output": output.output.decode("utf-8", errors="replace"),
                "truncated": output.truncated, "simulated": True,
            })
    except (PromptError, PolicyError):
        code, body = RunCode.INVALID, None
    except RuntimeErrorClosed as exc:
        code, body = exc.code, None
    except KeyboardInterrupt:
        code, body = RunCode.CANCELLED, None
    finally:
        if executor is not None:
            try:
                executor.close()
            except Exception:
                code, body = RunCode.CLEANUP, None
    # Aucun succès durable avant fermeture de l'exécuteur puis dernière revalidation.
    if body is not None:
        try:
            check()
            verify_source()
        except RuntimeErrorClosed as exc:
            code, body = exc.code, None
    state = (JobStatus.READY if code is RunCode.READY else
             JobStatus.INTERRUPTED if code in (
                 RunCode.CANCELLED, RunCode.TIMEOUT, RunCode.PROVIDER, RunCode.TOOL) else
             JobStatus.OBSOLETE if code is RunCode.OBSOLETE else JobStatus.FAILED)
    if live_readonly and body is not None:
        unsigned = body.rsplit("\n" + identity.signature, 1)[0]
        body = render_comment(
            "Vérification du contrôleur : Tests non exécutés. Analyse statique uniquement.\n"
            "Le texte généré ci-dessous n'est pas une preuve de vérification.\n\n" + unsigned,
            identity)
    latest = next(j for j in store.load(key).jobs if j.id == job_id)
    diagnostic = Message(prefix + f"end:{latest.attempts}", "tool",
                          _json({"code": code.value, "simulated": simulated}))
    store.finish_run(key, job_id, status=state, body=body, message=diagnostic)
    return RunOutcome(code, job_id, body, simulated=simulated)
