"""Fixture historique d'essai ciblé ; hors interface et imports du daemon."""

import argparse
import hashlib
import json
import os
from pathlib import Path
import secrets
import signal
import stat
import sys

from gitlab_config import ConfigError
from gitlab_checkout import CheckoutError
from gitlab_collect import CollectionError, ReadLimits
from gitlab_context import ContextError, ContextLimits, prepare_context
from gitlab_live import (
    HTTPS, GitLabGET, GitLabSource, InferenceBudget, LiveError, OpenRouter,
    TargetReader, load_env, private_bytes,
)
from gitlab_policy import Action, Kind
from gitlab_poll import JobLimits, poll_once
from gitlab_runtime import RunLimits, RuntimeErrorClosed, run_job
from gitlab_store import ConversationKey, Message, Store, StoreError, JobStatus


def export_result(path, result):
    """Publication locale complète, privée et sans écrasement ; aucun appel IA."""
    raw = json.dumps(result, ensure_ascii=False, sort_keys=True, indent=2).encode()
    export_bytes(path, raw)


def export_bytes(path, raw):
    """Écriture locale bornée, sans écrasement, pour JSON et Markdown."""
    if not isinstance(raw, bytes) or len(raw) > 65536:
        raise LiveError("Export trop volumineux.")
    path.parent.mkdir(mode=0o700, exist_ok=True)
    info = path.parent.lstat()
    if (not stat.S_ISDIR(info.st_mode) or info.st_uid != os.geteuid()
            or stat.S_IMODE(info.st_mode) != 0o700):
        raise LiveError("Dossier de résultats privé requis.")
    if path.exists() or path.is_symlink():
        if private_bytes(path) != raw:
            raise LiveError("Résultat local différent ; inspection manuelle requise.")
        return
    temporary = path.parent / (".pending-" + secrets.token_hex(16))
    created = False
    try:
        fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
        created = True
        with os.fdopen(fd, "wb") as stream:
            stream.write(raw)
            stream.flush()
            os.fsync(stream.fileno())
        os.link(temporary, path)
        parent = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            os.fsync(parent)
        finally:
            os.close(parent)
    finally:
        if created:
            temporary.unlink(missing_ok=True)


def local_result(store, key, job):
    """Reconstruit un export depuis le journal, jamais depuis une nouvelle inférence."""
    record = store.load(key)
    source = "live:result:" + job.id
    saved = next((m for m in record.messages if m.source == source), None)
    if saved is not None:
        return json.loads(saved.body)
    context = next((m for m in record.messages
                    if m.source.startswith("context:" + job.id + ":")), None)
    diagnostic = next((m for m in reversed(record.messages)
                       if m.source.startswith(f"runtime:{job.id}:end:")), None)
    if context is None or diagnostic is None:
        raise LiveError("Traitement interrompu sans résultat durable ; revue manuelle requise.")
    data = json.loads(context.body)
    inference = next((json.loads(m.body) for m in record.messages
                      if m.source == "live:inference:" + job.id), None)
    code = json.loads(diagnostic.body)["code"]
    result = {
        "code": code, "simulated": False, "job_id": job.id, "action": job.action.value,
        "sha": job.revision, "body": job.result, "inference": inference, "gitlab_writes": 0,
        "input_digest": job.input_digest, "context_digest": context.source.split(":")[-1],
        "prompt_version": job.prompt_version,
        "publication": "not_published",
        "verification": {
            "tests": "not_executed", "analysis": "static_only",
            "coverage": data["code"]["coverage"], "limitations": data["code"]["reasons"],
            "refs": data["code"]["request"]["refs"],
            "files": [{k: f[k] for k in ("old_path", "new_path", "omitted")}
                      for f in data["code"]["files"]],
            "main_note_ids": data["main_note_ids_in_order"],
            "history_job_ids": [r["job_id"] for r in data["history"]["results"]],
            "omitted_history_job_ids": data["history"]["omitted_job_ids"],
            "claims_are_unverified": True,
        },
    }
    store.record_input(key, Message(source, "tool", json.dumps(result, ensure_ascii=False)))
    return result


def trial(env_path, work, *, http=None, budget_usd="1"):
    env, config, iid = load_env(env_path)  # Validation avant création du client.
    http = http or HTTPS()
    work.mkdir(mode=0o700, parents=True, exist_ok=True)
    if work.is_symlink() or work.stat().st_mode & 0o077:
        raise LiveError("Le dossier d'essai doit être privé (0700).")
    if any((work / name).exists() or (work / name).is_symlink()
           for name in ("reservation.json", "result.json")):
        raise LiveError("Ancien essai unique présent ; inspection/migration manuelle requise.")
    transport = GitLabGET(config, iid, http)
    reads = ReadLimits(100, 5, 100, 40, 131072, 262144, 10, 40)
    source = GitLabSource(transport, reads, hashlib.sha256(config.url.encode()).hexdigest())
    key = ConversationKey(source.instance, config.projects[0], Kind.MR_MAIN, iid)
    # Un dossier de suivi par MR : un changement de cible ne recrée pas un budget.
    with Store(work / "state", max_conversations=1) as store:
        store.create(key)
        budget = InferenceBudget(store, key, env["OPENROUTER_API_KEY"],
                                 env["OPENROUTER_MODEL"], budget_usd)
        batches = poll_once(config, TargetReader(transport, reads), store, JobLimits(120, 1, 0))
        admission = batches[0].admissions[0]
        if admission.job_id is None:
            if admission.decision.action is Action.WAIT and admission.decision.reason != "inactive":
                return {"code": "no_change", "simulated": False, "gitlab_writes": 0}
            raise LiveError("MR non admissible ou récupération requise ; aucun appel IA.")
        job = next(j for j in store.load(admission.key).jobs if j.id == admission.job_id)
        if job.action not in (Action.AUDIT, Action.REPLY):
            raise LiveError("Seules revue et réponse de MR sont admises.")
        if job.status is JobStatus.PENDING:
            context = prepare_context(store, admission.key, job.id, source,
                                      ContextLimits(8, 8192, 300, 3, 60000, 30))
            if not context.full_review:
                raise LiveError("Diff incomplet ; aucun appel IA.")
            provider = OpenRouter(env["OPENROUTER_API_KEY"], env["OPENROUTER_MODEL"], http,
                                  work / "reservation.json", budget=budget, job_id=job.id)
            run_job(store, admission.key, job.id, provider,
                    RunLimits(80000, 24000, 1024, 24000, 512, 45, 2, 1),
                    identity=config.identity, language="fr", prepared_context=context,
                    context_source=source, live_readonly=True)
            job = next(j for j in store.load(key).jobs if j.id == job.id)
        # READY après interruption de l'export : reprise locale sans régénération.
        result = local_result(store, key, job)
        export_result(work / "results" / (job.id + ".json"), result)
        if job.status is JobStatus.READY:
            # Le runtime a déjà revalidé notes/révision avant de sauvegarder READY.
            # En cas de reprise, poll_once a vérifié le même digest d'entrée.
            store.complete_prepared(key, job.id)
        return result


def main(argv=None):
    parser = argparse.ArgumentParser(description="Essai réel borné, sans publication ni shell")
    parser.add_argument("--live-readonly", action="store_true", required=True)
    parser.add_argument("--env", type=Path, default=Path(__file__).with_name(".env"))
    parser.add_argument("--work", type=Path, default=Path(__file__).parent / "tmp/live-readonly")
    parser.add_argument("--budget-usd", default="1", help="plafond cumulé immuable, <= 1 USD")
    targets = parser.add_mutually_exclusive_group()
    targets.add_argument("--mr", type=int, help="MR ciblée ; sinon GITLAB_MR_IID si renseigné")
    targets.add_argument("--branch", help="branche explicite")
    targets.add_argument("--tag", help="tag explicite")
    targets.add_argument("--repository", action="store_true", help="branche par défaut GitLab")
    parser.add_argument("--criterion", action="append", default=[], help="critère métier explicite (répétable)")
    args = parser.parse_args(argv)
    stopping = False

    def stop(_signum, _frame):
        nonlocal stopping
        stopping = True

    previous_term = signal.signal(signal.SIGTERM, stop)
    try:
        from gitlab_review import review_trial
        result = review_trial(
            args.env, args.work, budget_usd=args.budget_usd, mr=args.mr,
            branch=args.branch, tag=args.tag, repository=args.repository, criteria=tuple(args.criterion),
            cancelled=lambda: stopping)
    except (LiveError, ConfigError, CollectionError, ContextError,
            StoreError, RuntimeErrorClosed, CheckoutError, OSError):
        # Pas d'exception fournisseur ni de valeur de configuration dans stdout/stderr.
        print("Essai refusé ou interrompu ; vérifier configuration/cible/budget et état local.",
               file=sys.stderr)
        return 2
    finally:
        signal.signal(signal.SIGTERM, previous_term)
    print(json.dumps({k: result[k] for k in ("code", "simulated", "gitlab_writes")}))
    if result["code"] == "no_change":
        print("Aucune nouvelle entrée admissible ; aucun appel IA.")
    else:
        print("Résultat et coût dans le dossier privé d'essai.")
    return 0 if result["code"] in ("result_ready", "no_change") else 2


if __name__ == "__main__":
    raise SystemExit(main())
