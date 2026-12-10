"""Plafond partagé du daemon : journal TOML verrouillé, toutes conversations."""
from dataclasses import asdict
from decimal import Decimal
import hashlib
import json
import re

from gitlab_live import LiveError, money
from gitlab_policy import Kind
from gitlab_runtime import RunCode, RuntimeErrorClosed
from gitlab_store import ConversationKey, JobStatus, Message, Store


class SharedBudgetExhausted(RuntimeErrorClosed):
    """Le plafond financier commun, distinct des limites d'un seul job."""
    def __init__(self):
        super().__init__(RunCode.BUDGET)


class SharedBudget:
    """Le Store de conversations est verrouillé avant ce second Store financier.

    Une écriture financière échouée interdit tout POST. Aucun remboursement,
    reset, migration, ou reprise de génération n'est effectué à la réouverture.
    """
    def __init__(self, settings, conversations):
        self.settings, self.conversations = settings, conversations
        self.store = None
        self.key = ConversationKey(hashlib.sha256(settings.gitlab.url.encode()).hexdigest(),
                                   1, Kind.REPOSITORY, 1)

    def __enter__(self):
        root = self.settings.data_dir / "budget"
        if not root.exists() and self.conversations.keys():
            raise LiveError("Budget partagé absent d'un état existant ; aucun reset.")
        self.store = Store(root, max_conversations=1).__enter__()
        try:
            existing = self.store.create(self.key)
            profile = {
                "schema": 1, "instance": self.key.instance, "projects": list(self.settings.gitlab.projects),
                "identity": asdict(self.settings.gitlab.identity),
                "model": self.settings.model, "ceiling": str(money(self.settings.ceiling).normalize()),
                "key_sha256": hashlib.sha256(self.settings.api_key.encode()).hexdigest(),
                "language": self.settings.language, "criteria": list(self.settings.criteria),
                "turns": self.settings.turns, "tool_calls": self.settings.tool_calls,
                "job_seconds": self.settings.job_seconds,
                "checkout_limits": asdict(self.settings.checkout_limits),
                "checkout_dir": str(self.settings.checkout_dir),
                "output_dir": str(self.settings.output_dir),
            }
            message = Message("daemon:budget:profile", "tool", json.dumps(profile, sort_keys=True))
            if not existing.messages:
                # Un journal supprimé ne doit pas réinitialiser un historique existant.
                if self.conversations.keys():
                    raise LiveError("Profil financier manquant ; revue requise.")
            self.store.record_input(self.key, message)
            self.reserved()
            return self
        except BaseException:
            self.store.close()
            raise

    def __exit__(self, *_):
        if self.store is not None:
            self.store.close()

    def reserved(self):
        reservations, receipts, total = {}, set(), Decimal(0)
        for message in self.store.load(self.key).messages:
            if message.source == "daemon:budget:profile":
                continue
            try:
                kind, identity = message.source.split(":", 1)
                report = json.loads(message.body)
                if not re.fullmatch(r"[0-9a-f]{64}:[1-9][0-9]*", identity):
                    raise ValueError
                if kind == "reservation":
                    if identity in reservations or set(report) != {"conversation", "report"}:
                        raise ValueError
                    key = ConversationKey(
                        report["conversation"]["instance"], report["conversation"]["project"],
                        Kind(report["conversation"]["kind"]), report["conversation"]["iid"])
                    if key.instance != self.key.instance or key.project not in self.settings.gitlab.projects:
                        raise ValueError
                    job = next(j for j in self.conversations.load(key).jobs if j.id == identity.split(":")[0])
                    if int(identity.split(":")[1]) > job.turns:
                        raise ValueError
                    amount = money(report["report"]["reserved_usd"])
                    reservations[identity] = amount
                    total += amount
                elif kind == "receipt":
                    if identity not in reservations or identity in receipts:
                        raise ValueError
                    cost = report["cost"]
                    if cost is not None and money(cost) > reservations[identity]:
                        raise ValueError
                    receipts.add(identity)
                else:
                    raise ValueError
            except (ValueError, KeyError, TypeError, StopIteration):
                raise LiveError("Journal financier incohérent ; revue requise.") from None
        if total > money(self.settings.ceiling):
            raise LiveError("Plafond financier partagé dépassé.")
        return total

    def bind(self, key):
        if (key.instance != self.key.instance or key.project not in self.settings.gitlab.projects
                or key.kind not in (Kind.ISSUE, Kind.MR_MAIN)):
            raise LiveError("Conversation hors du périmètre financier.")
        return ConversationBudget(self, key)


class ConversationBudget:
    """Façade compatible OpenRouter, jamais un nouveau plafond par conversation."""
    def __init__(self, shared, key):
        self.shared, self.key = shared, key

    def reserved(self):
        return self.shared.reserved()

    def reserve(self, job_id, report, *, turn=None):
        record = self.shared.conversations.load(self.key)
        job = next((j for j in record.jobs if j.id == job_id), None)
        turn = 1 if turn is None else turn
        if (job is None or job.status is not JobStatus.RUNNING or job.turns != turn
                or self.shared.conversations._active != (self.key, job_id)):
            raise LiveError("Réservation hors du job actif.")
        amount = money(report["reserved_usd"])
        if self.reserved() + amount > money(self.shared.settings.ceiling):
            raise SharedBudgetExhausted()
        identity = f"{job_id}:{turn}"
        if any(m.source == "reservation:" + identity for m in self.shared.store.load(self.shared.key).messages):
            raise LiveError("Appel déjà réservé ; aucun rejeu.")
        self.shared.store.append_message(self.shared.key, Message(
            "reservation:" + identity, "tool", json.dumps({
                "conversation": {**asdict(self.key), "kind": self.key.kind.value},
                "report": report}, sort_keys=True)))

    def receipt(self, job_id, report, *, turn=None):
        identity = f"{job_id}:{1 if turn is None else turn}"
        messages = self.shared.store.load(self.shared.key).messages
        if not any(m.source == "reservation:" + identity for m in messages):
            raise LiveError("Reçu financier sans réservation.")
        self.shared.store.record_input(self.shared.key, Message(
            "receipt:" + identity, "tool", json.dumps(report, sort_keys=True)))
        self.reserved()
