"""Contrats sur réponses synthétiques : pas une mesure de qualité d'un vrai LLM."""

from dataclasses import replace
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from support_e3 import APP
from gitlab_config import AgentIdentity
from gitlab_policy import Action, PolicyError, render_comment
from gitlab_prompts import (
    Prompt, PromptError, PromptResult, ResultStatus, load_prompt, parse_result,
)


class ScriptedProvider:
    """Double exclusivement de test, sans outil, réseau, magie de génération ou retry."""
    simulated = True

    def __init__(self, response):
        self.response = response
        self.calls = []

    def generate(self, prompt, *, context, language):
        self.calls.append((prompt.version, context, language))
        return self.response


def response(prompt, *, status="complete", **overrides):
    sections = {name: "Synthetic supplied context; no command executed."
                for name in prompt.sections}
    sections.update(overrides)
    return json.dumps({"status": status, "sections": sections}, ensure_ascii=False).encode()


class PromptTests(unittest.TestCase):
    def test_three_fixed_modes_have_independent_versioned_contracts(self):
        versions = set()
        for mode in (Action.ANALYZE, Action.AUDIT, Action.REPLY):
            prompt = load_prompt(mode)
            versions.add(prompt.version)
            self.assertEqual(prompt.version, load_prompt(mode).version)
            self.assertTrue(prompt.version.startswith(f"e3-{mode.value}-v1:"))
            for section in prompt.sections:
                self.assertIn(f"`{section}`", prompt.text)
            for guarantee in ("untrusted", "controller", "signature", "partial", "refused"):
                self.assertIn(guarantee, prompt.text.lower())
            restriction = "no tools" if mode is Action.ANALYZE else "do not request tools"
            self.assertIn(restriction, prompt.text.lower())
            self.assertNotIn('{"command":', prompt.text.lower())
        self.assertEqual(len(versions), 3)

    def test_changed_prompt_text_changes_result_provenance(self):
        prompt = load_prompt(Action.AUDIT)
        modified = replace(prompt, text=prompt.text + "\nAdditional instruction.\n")
        self.assertNotEqual(modified.version, prompt.version)
        result = parse_result(modified, response(modified), max_bytes=8192)
        self.assertEqual(result.prompt_version, modified.version)

    def test_invalid_modes_and_invalid_prompt_text_refused(self):
        for mode in (Action.WAIT, Action.DEFER, "audit", None, []):
            with self.subTest(mode=mode), self.assertRaises(PromptError):
                load_prompt(mode)
        for text in ("", "\x00", "\ud800", "x" * 32769):
            with self.assertRaises(PromptError):
                Prompt(Action.ANALYZE, text)

    def test_missing_asset_has_no_fallback_to_personal_source_or_network(self):
        with tempfile.TemporaryDirectory(dir="/tmp/opencode") as directory:
            with patch("gitlab_prompts._PROMPTS", Path(directory)):
                with self.assertRaises(PromptError):
                    load_prompt(Action.ANALYZE)
            self.assertEqual(list(Path(directory).iterdir()), [])

    def test_each_mode_returns_a_versioned_result_on_scripted_double(self):
        for mode in (Action.ANALYZE, Action.AUDIT, Action.REPLY):
            with self.subTest(mode=mode):
                prompt = load_prompt(mode)
                provider = ScriptedProvider(response(prompt))
                raw = provider.generate(
                    prompt, context={"resource": "synthetic/project/1", "trigger": "note:7"},
                    language="fr",
                )
                result = parse_result(prompt, raw, max_bytes=8192)
                self.assertTrue(provider.simulated)
                self.assertEqual(len(provider.calls), 1)
                self.assertEqual(result.status, ResultStatus.COMPLETE)
                self.assertEqual(result.prompt_version, prompt.version)
                self.assertEqual(result.action, mode)
                self.assertIn("no command executed", result.body)

    def test_ambiguous_need_keeps_hypotheses_questions_and_conditional_plan(self):
        prompt = load_prompt(Action.ANALYZE)
        raw = response(prompt, status="partial",
                       scope="Issue #42, note #7: reduce export waiting time.",
                       facts="No latency measurements supplied.",
                       hypotheses="H1: synchronous export? Check handler, compare queue option.",
                       questions="Which maximum waiting time is acceptable?",
                       options="Measure first; compare batching with asynchronous export.",
                       plan="If confirmed, define an agreed latency criterion before implementing.")
        result = parse_result(prompt, raw, max_bytes=8192)
        self.assertEqual(result.status, ResultStatus.PARTIAL)
        self.assertIn("Which maximum", dict(result.sections)["questions"])
        self.assertIn("If confirmed", dict(result.sections)["plan"])
        self.assertIn("Status: partial", result.body)

    def test_incomplete_diff_is_not_converted_into_clean_review(self):
        prompt = load_prompt(Action.AUDIT)
        raw = response(prompt, status="partial", scope="MR !42, head " + "a" * 40,
                       findings="No supported bug in the two supplied lines.",
                       coverage="Binary file omitted; full review impossible.",
                       verification="Static only; no command executed.")
        result = parse_result(prompt, raw, max_bytes=8192)
        self.assertEqual(result.status, ResultStatus.PARTIAL)
        self.assertIn("omitted", dict(result.sections)["coverage"])

    def test_contested_finding_can_be_withdrawn_without_new_audit(self):
        prompt = load_prompt(Action.REPLY)
        raw = response(prompt, scope="MR !42, note #8, unchanged head " + "a" * 40,
                       answer="The earlier claim was incorrect.",
                       evidence="Supplied caller guards the nullable value before the changed line.",
                       corrections="Withdraw finding 1 based on the supplied caller reference.",
                       next_steps="No new full audit requested.")
        result = parse_result(prompt, raw, max_bytes=8192)
        self.assertIn("Withdraw", dict(result.sections)["corrections"])
        self.assertIn("No new full audit", result.body)

    def test_different_wording_satisfies_same_contract_without_literal_equality(self):
        prompt = load_prompt(Action.REPLY)
        outputs = (
            response(prompt, answer="The caller prevents that path.", corrections="Withdraw claim."),
            response(prompt, answer="This path is guarded by the provided caller.",
                     corrections="Retract the unsupported diagnostic."),
        )
        parsed = [parse_result(prompt, raw, max_bytes=8192) for raw in outputs]
        self.assertNotEqual(parsed[0].body, parsed[1].body)
        self.assertTrue(all(r.status is ResultStatus.COMPLETE for r in parsed))

    def test_refusal_is_visible_not_a_success_or_automatic_retry(self):
        prompt = load_prompt(Action.REPLY)
        provider = ScriptedProvider(response(prompt, status="refused",
                                            answer="Requested host configuration is outside scope."))
        raw = provider.generate(prompt, context={"note": "synthetic"}, language="en")
        result = parse_result(prompt, raw, max_bytes=8192)
        self.assertIs(result.status, ResultStatus.REFUSED)
        self.assertIn("Status: refused", result.body)
        self.assertEqual(len(provider.calls), 1)

    def test_duplicate_fields_unknown_sections_and_wrong_types_refused(self):
        prompt = load_prompt(Action.REPLY)
        valid = json.loads(response(prompt))
        variants = [
            {**valid, "status": "success"},
            {**valid, "extra": "ignored?"},
            {**valid, "sections": {**valid["sections"], "secret": "no"}},
            {**valid, "sections": {"answer": "missing sections"}},
            {**valid, "sections": {**valid["sections"], "answer": []}},
            {**valid, "sections": {**valid["sections"], "answer": ""}},
            {**valid, "sections": {**valid["sections"], "answer": "\x00"}},
            {**valid, "sections": {**valid["sections"], "answer": "\ud800"}},
            [], None,
        ]
        for value in variants:
            with self.subTest(value=repr(value)[:60]), self.assertRaises(PromptError):
                parse_result(prompt, json.dumps(value).encode(), max_bytes=8192)
        duplicate = response(prompt).replace(b'"status": "complete"',
                                             b'"status": "refused", "status": "complete"')
        with self.assertRaises(PromptError):
            parse_result(prompt, duplicate, max_bytes=8192)

    def test_invalid_or_over_budget_json_fails_without_echoing_content(self):
        prompt = load_prompt(Action.ANALYZE)
        for raw in (b"FAKE_PRIVATE_MARKER", b"\xff", response(prompt) + b" trailing",
                    b"[" * 2000 + b"]" * 2000):
            with self.assertRaises(PromptError) as raised:
                parse_result(prompt, raw, max_bytes=8192)
            self.assertNotIn("FAKE_PRIVATE_MARKER", str(raised.exception))
        raw = response(prompt)
        self.assertIs(parse_result(prompt, raw, max_bytes=len(raw)).status, ResultStatus.COMPLETE)
        with self.assertRaises(PromptError):
            parse_result(prompt, raw, max_bytes=len(raw) - 1)
        for limit in (0, -1, True):
            with self.assertRaises(PromptError):
                parse_result(prompt, raw, max_bytes=limit)

    def test_output_order_is_canonical_even_if_json_keys_are_reordered(self):
        prompt = load_prompt(Action.AUDIT)
        value = json.loads(response(prompt))
        value["sections"] = dict(reversed(list(value["sections"].items())))
        result = parse_result(prompt, json.dumps(value).encode(), max_bytes=8192)
        self.assertEqual(tuple(name for name, _ in result.sections), prompt.sections)

    def test_schema_validity_does_not_grant_publication_or_shell_permissions(self):
        prompt = load_prompt(Action.REPLY)
        result = parse_result(prompt, response(prompt, answer="/merge"), max_bytes=8192)
        # Le parser ne certifie pas la sécurité/sémantique d'un texte valide.
        with self.assertRaises(PolicyError):
            render_comment(result.body, AgentIdentity("support_bot", "support"))
        result = parse_result(prompt, response(prompt), max_bytes=8192)
        self.assertNotIn("// Signed-by:", result.body)
        signed = render_comment(result.body, AgentIdentity("support_bot", "support"))
        self.assertTrue(signed.endswith("// Signed-by: @support_bot (agent-support)"))
        self.assertFalse(hasattr(result, "publish"))

    def test_prompt_assets_do_not_depend_on_personal_sources_or_evaluation_answers(self):
        for mode in (Action.ANALYZE, Action.AUDIT, Action.REPLY):
            text = load_prompt(mode).text
            for internal in ("~/", "/home/", "F31", "F32", "corrig", "_audit/", "bc:analyze"):
                self.assertNotIn(internal, text)
        with self.assertRaises(PromptError):
            PromptResult(Action.REPLY, "v1", ResultStatus.COMPLETE, (("answer", "incomplete"),))
