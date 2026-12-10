"""Admission et rendu purs ; aucune publication et aucun modèle requis."""

from dataclasses import replace
from datetime import datetime, timezone
import unittest

from support_e3 import APP
from gitlab_config import AgentIdentity
from gitlab_policy import (
    Action, Comment, History, Kind, PolicyError, Snapshot, Status,
    decide, is_mentioned, is_signed, render_comment,
)


IDENTITY = AgentIdentity("support_bot", "support")
SHA = "a" * 40
NEW_SHA = "b" * 40


def note(number, body):
    return Comment(number, datetime(2026, 11, 17, 12, number, tzinfo=timezone.utc), body)


def mr(*comments):
    return Snapshot(Kind.MR_MAIN, Status.OPENED, tuple(comments), SHA)


def completed(history, snapshot, decision):
    return replace(
        history, handled=history.handled | decision.completed_keys,
        last_audit_revision=(snapshot.revision if decision.action is Action.AUDIT
                             else history.last_audit_revision),
    )


class SignatureTests(unittest.TestCase):
    def test_render_signature_exactly_at_end(self):
        result = render_comment("Rapport", IDENTITY)
        self.assertTrue(result.endswith("// Signed-by: @support_bot (agent-support)"))
        self.assertTrue(is_signed(result, IDENTITY))
        self.assertEqual(render_comment(result, IDENTITY), result)

    def test_only_final_exact_signature(self):
        for body in (IDENTITY.signature + "\nTexte", IDENTITY.signature + " ",
                     "> " + IDENTITY.signature, IDENTITY.signature + "\n\n",
                     "// Signed-by: agent-support", "// Signed-by: @other (agent-support)"):
            with self.subTest(body=body):
                self.assertFalse(is_signed(body, IDENTITY))
        for ending in ("", "\n", "\r\n"):
            self.assertTrue(is_signed("Rapport\n" + IDENTITY.signature + ending, IDENTITY))

    def test_other_identity_or_ambiguous_footer_refused(self):
        for body in ("", " \n", "Rapport\n// Signed-by: @other (agent-other)",
                     IDENTITY.signature + "\nAutre texte", "Texte\x00"):
            with self.subTest(body=body):
                with self.assertRaises(PolicyError):
                    render_comment(body, IDENTITY)

    def test_quick_actions_refused_not_comments(self):
        for body in ("/merge", "Rapport\n /close", "\t/approve", "\n/reopen"):
            with self.subTest(body=body):
                with self.assertRaises(PolicyError):
                    render_comment(body, IDENTITY)
        self.assertTrue(is_signed(render_comment("// commentaire", IDENTITY), IDENTITY))

    def test_mention_boundaries(self):
        for body in ("@support_bot peux-tu préciser ?", "Bonjour (@support_bot)."):
            self.assertTrue(is_mentioned(body, IDENTITY))
        for body in ("@support_bot_other", "@support_bot.extra", "mail@support_bot",
                     r"\@support_bot", "@@support_bot"):
            self.assertFalse(is_mentioned(body, IDENTITY), body)


class AdmissionTests(unittest.TestCase):
    def test_initial_mr_audit(self):
        self.assertEqual(decide(mr(), IDENTITY, History()).action, Action.AUDIT)

    def test_existing_mr_is_also_audited_without_start_date_filter(self):
        self.assertEqual(decide(mr(note(1, "Ancienne question")), IDENTITY, History()).action,
                         Action.AUDIT)

    def test_issue_without_comment_deferred_not_invented(self):
        snapshot = Snapshot(Kind.ISSUE, Status.OPENED)
        self.assertEqual(decide(snapshot, IDENTITY, History()).action, Action.DEFER)

    def test_issue_with_external_last_analyzes(self):
        snapshot = Snapshot(Kind.ISSUE, Status.OPENED, (note(1, "Besoin"),))
        self.assertEqual(decide(snapshot, IDENTITY, History()).action, Action.ANALYZE)

    def test_issue_deleted_response_does_not_turn_into_a_reply(self):
        history = History(previous_last_id=2, last_response_id=2)
        snapshot = Snapshot(Kind.ISSUE, Status.OPENED, (note(1, "Besoin"),))
        result = decide(snapshot, IDENTITY, history)
        self.assertEqual((result.action, result.reason), (Action.ANALYZE, "deleted_last_response"))
        result = decide(replace(snapshot, comments=()), IDENTITY, history)
        self.assertEqual((result.action, result.reason), (Action.DEFER, "empty_issue_policy_pending"))

    def test_agent_last_does_not_audit_new_commit_or_self_mention(self):
        snapshot = replace(mr(note(1, render_comment("Rapport", IDENTITY))), revision=NEW_SHA)
        result = decide(snapshot, IDENTITY, History(last_audit_revision=SHA))
        self.assertEqual((result.action, result.reason), (Action.WAIT, "agent_last"))

    def test_unchanged_code_external_comment_gets_chat_not_audit(self):
        result = decide(mr(note(2, "Pourquoi ?")), IDENTITY, History(last_audit_revision=SHA))
        self.assertEqual(result.action, Action.REPLY)

    def test_new_code_external_last_audited(self):
        snapshot = replace(mr(note(2, "Vérifie")), revision=NEW_SHA)
        self.assertEqual(decide(snapshot, IDENTITY, History(last_audit_revision=SHA)).action,
                         Action.AUDIT)

    def test_mentions_override_agent_last_and_do_not_loop(self):
        snapshot = mr(note(1, "@support_bot explique"),
                      note(2, render_comment("Réponse", IDENTITY)))
        history = History(last_audit_revision=SHA)
        decision = decide(snapshot, IDENTITY, history)
        self.assertEqual(decision.action, Action.REPLY)
        updated = completed(history, snapshot, decision)
        self.assertEqual(decide(snapshot, IDENTITY, updated).action, Action.WAIT)

    def test_preparation_only_deduplicates_mentions_and_plain_comments(self):
        for body in ("Pourquoi ?", "@support_bot pourquoi ?"):
            snapshot = mr(note(1, body))
            history = History()
            decision = decide(snapshot, IDENTITY, history)
            updated = completed(history, snapshot, decision)
            self.assertEqual(decide(snapshot, IDENTITY, updated).action, Action.WAIT)

    def test_other_bot_is_not_excluded_by_author(self):
        snapshot = mr(note(1, "Autre bot\n// Signed-by: @other (agent-other)"))
        self.assertEqual(decide(snapshot, IDENTITY, History(last_audit_revision=SHA)).action,
                         Action.REPLY)

    def test_states_and_native_discussions_do_not_intervene_even_if_mentioned(self):
        for status in (Status.CLOSED, Status.MERGED, Status.RESOLVED):
            snapshot = replace(mr(note(1, "@support_bot")), status=status)
            self.assertEqual(decide(snapshot, IDENTITY, History()).action, Action.WAIT)
        snapshot = replace(mr(note(1, "@support_bot")), kind=Kind.MR_DISCUSSION)
        self.assertEqual(decide(snapshot, IDENTITY, History()).action, Action.WAIT)

    def test_partial_pagination_defers(self):
        snapshot = replace(mr(note(1, "@support_bot")), complete=False)
        self.assertEqual(decide(snapshot, IDENTITY, History()).action, Action.DEFER)

    def test_order_is_chronological_not_api_page_order(self):
        first = note(1, "Question")
        last = note(2, render_comment("Réponse", IDENTITY))
        self.assertEqual(decide(mr(last, first), IDENTITY, History()).action, Action.WAIT)

    def test_timestamp_tie_uses_id(self):
        first = note(1, "Question")
        last = replace(note(2, render_comment("Réponse", IDENTITY)), created_at=first.created_at)
        self.assertEqual(decide(mr(last, first), IDENTITY, History()).action, Action.WAIT)

    def test_deleted_latest_bot_response_reenters_even_when_previous_is_signed(self):
        snapshot = mr(note(1, render_comment("Premier rapport", IDENTITY)))
        history = History(last_audit_revision=SHA, previous_last_id=2, last_response_id=2)
        decision = decide(snapshot, IDENTITY, history)
        self.assertEqual((decision.action, decision.reason),
                         (Action.REPLY, "deleted_last_response"))
        self.assertEqual(decide(snapshot, IDENTITY, completed(history, snapshot, decision)).action,
                         Action.WAIT)

    def test_delete_only_comment_does_not_repeat_unchanged_audit(self):
        history = History(last_audit_revision=SHA, previous_last_id=2, last_response_id=2)
        self.assertEqual(decide(mr(), IDENTITY, history).action, Action.REPLY)

    def test_identical_text_new_note_is_new_event(self):
        history = History(last_audit_revision=SHA)
        original = mr(note(1, "Question"))
        history = completed(history, original, decide(original, IDENTITY, history))
        self.assertEqual(decide(mr(note(2, "Question")), IDENTITY, history).action, Action.REPLY)

    def test_edited_processed_comment_defers_until_policy_decided(self):
        for body in ("Question modifiée", "@support_bot autre question"):
            original = mr(note(1, "Question"))
            history = History(last_audit_revision=SHA)
            history = completed(history, original, decide(original, IDENTITY, history))
            result = decide(mr(note(1, body)), IDENTITY, history)
            self.assertEqual((result.action, result.reason),
                             (Action.DEFER, "comment_edit_policy_pending"))

    def test_diff_conversation_histories_are_separate_values(self):
        snapshot = mr(note(1, "Question"))
        history = History(last_audit_revision=SHA)
        used = completed(history, snapshot, decide(snapshot, IDENTITY, history))
        self.assertEqual(decide(snapshot, IDENTITY, used).action, Action.WAIT)
        self.assertEqual(decide(snapshot, IDENTITY, history).action, Action.REPLY)

    def test_invalid_states_and_duplicate_notes_refused(self):
        for build in (
            lambda: Snapshot(Kind.ISSUE, Status.MERGED),
            lambda: mr(note(1, "x"), note(1, "y")),
            lambda: Snapshot(Kind.MR_MAIN, Status.OPENED),
            lambda: Comment(1, datetime(2026, 1, 1), "x"),
            lambda: Comment(True, datetime.now(timezone.utc), "x"),
            lambda: History(last_audit_revision="branch"),
        ):
            with self.subTest(build=build):
                with self.assertRaises(PolicyError):
                    build()
