"""Prompts locaux versionnés et contrat de sortie ; aucun fournisseur ou effet."""

from dataclasses import dataclass
from enum import Enum
import hashlib
import json
from pathlib import Path

from gitlab_policy import Action


class PromptError(ValueError):
    """Diagnostic fermé, sans réponse fournisseur brute."""


class ResultStatus(str, Enum):
    COMPLETE = "complete"
    PARTIAL = "partial"
    REFUSED = "refused"


_SPECS = {
    Action.ANALYZE: ("analyse-besoin.md", (
        "scope", "facts", "hypotheses", "questions", "options", "plan", "verification")),
    Action.AUDIT: ("revue-bugs.md", (
        "scope", "intent", "findings", "verification", "coverage")),
    Action.REPLY: ("discussion-mr.md", (
        "scope", "answer", "evidence", "corrections", "next_steps")),
}
_PROMPTS = Path(__file__).resolve().parent / "prompts"
_MAX_PROMPT_BYTES = 32_768  # Borne des assets internes, pas un budget d'inférence.


@dataclass(frozen=True)
class Prompt:
    action: Action
    text: str

    def __post_init__(self):
        if not isinstance(self.action, Action) or self.action not in _SPECS:
            raise PromptError("Mode de prompt invalide.")
        if not isinstance(self.text, str) or not self.text.strip():
            raise PromptError("Prompt vide.")
        try:
            if len(self.text.encode("utf-8")) > _MAX_PROMPT_BYTES or "\x00" in self.text:
                raise PromptError("Prompt invalide ou trop volumineux.")
        except UnicodeError:
            raise PromptError("Prompt non UTF-8.") from None

    @property
    def sections(self):
        return _SPECS[self.action][1]

    @property
    def version(self):
        digest = hashlib.sha256(self.text.encode("utf-8")).hexdigest()
        return f"e3-{self.action.value}-v1:{digest}"


@dataclass(frozen=True)
class PromptResult:
    action: Action
    prompt_version: str
    status: ResultStatus
    sections: tuple[tuple[str, str], ...]

    def __post_init__(self):
        if not isinstance(self.action, Action) or self.action not in _SPECS:
            raise PromptError("Mode de résultat invalide.")
        if not isinstance(self.status, ResultStatus):
            raise PromptError("Statut de résultat invalide.")
        if not isinstance(self.prompt_version, str) or not self.prompt_version:
            raise PromptError("Version de résultat absente.")
        if (not isinstance(self.sections, tuple)
                or any(not isinstance(s, tuple) or len(s) != 2 for s in self.sections)
                or tuple(name for name, _ in self.sections) != _SPECS[self.action][1]):
            raise PromptError("Sections de résultat invalides.")
        for _, value in self.sections:
            if not isinstance(value, str) or not value.strip() or "\x00" in value:
                raise PromptError("Section vide ou invalide.")
            try:
                value.encode("utf-8")
            except UnicodeError:
                raise PromptError("Section non UTF-8.") from None

    @property
    def body(self):
        # Le statut non complet reste visible au futur rendu, sans signature ici.
        return f"Status: {self.status.value}\n\n" + "\n\n".join(
            f"## {name}\n{value}" for name, value in self.sections)


def load_prompt(action):
    if not isinstance(action, Action) or action not in _SPECS:
        raise PromptError("Mode de prompt invalide.")
    return _load_prompt(action, _SPECS[action][0])


def load_issue_reply_prompt():
    return _load_prompt(Action.REPLY, "discussion-ticket.md")


def _load_prompt(action, filename):
    try:
        with (_PROMPTS / filename).open("rb") as source:
            raw = source.read(_MAX_PROMPT_BYTES + 1)
        if len(raw) > _MAX_PROMPT_BYTES:
            raise PromptError("Prompt trop volumineux.")
        return Prompt(action, raw.decode("utf-8"))
    except (OSError, UnicodeError):
        raise PromptError("Prompt local indisponible ou illisible.") from None


def _unique_object(pairs):
    result = {}
    for name, value in pairs:
        if name in result:
            raise PromptError("Champ JSON dupliqué.")
        result[name] = value
    return result


def parse_result(prompt, raw, *, max_bytes):
    """Valide la structure, pas la vérité du texte ; aucun repli ou nouvelle tentative."""
    if (not isinstance(prompt, Prompt) or type(max_bytes) is not int or max_bytes <= 0
            or not isinstance(raw, bytes) or len(raw) > max_bytes):
        raise PromptError("Sortie absente, invalide ou trop volumineuse.")
    try:
        data = json.loads(raw.decode("utf-8"), object_pairs_hook=_unique_object)
        if not isinstance(data, dict) or set(data) != {"status", "sections"}:
            raise PromptError("Enveloppe de résultat invalide.")
        sections = data["sections"]
        if not isinstance(sections, dict) or set(sections) != set(prompt.sections):
            raise PromptError("Sections de résultat absentes ou inconnues.")
        return PromptResult(
            prompt.action, prompt.version, ResultStatus(data["status"]),
            tuple((name, sections[name]) for name in prompt.sections),
        )
    except (ValueError, TypeError, UnicodeError, RecursionError):
        raise PromptError("Sortie fournisseur non conforme.") from None
