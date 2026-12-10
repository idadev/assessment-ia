"""Boucle unique de découverte et traitement ; résultats locaux, aucun POST GitLab."""
from contextlib import ExitStack
import logging
import time

from forge_quota import ForgeReads
from github_reader import GitHubGET, GitHubReader, GitHubSource
from gitlab_collect import CollectionError, GitLabReader, ReadCode
from gitlab_daemon_config import DaemonConfig
from gitlab_discovery import ProjectGET, ProjectSource
from gitlab_jobs import export_saved, load_daemon_prompt, process_job
from gitlab_jobs_api import serve_jobs_api
from gitlab_live import HTTPS, LiveError
from gitlab_output import require_export_root
from gitlab_queue import SQLiteQueue
from gitlab_queue_admission import admit_project, incompatible_job
from gitlab_store import ConversationKey, StoreError


_LOG = logging.getLogger(__name__)


def _warn_deferred(key: ConversationKey) -> None:
    _LOG.warning("Job différé (%s, projet %d, IID %d) : "
                 "configuration ou version du prompt incompatible.",
                 key.kind.value, key.project, key.iid)


class RequestHTTP:
    """Les bornes de transport sont par requête, pas une expiration du daemon.

    La collecte et les jobs imposent leurs plafonds de durée/appels. Aucun client
    ne reste périmé après les 180 s du transport historique d'essai.
    """
    def request(self, *args, **kwargs):
        return HTTPS().request(*args, **kwargs)


def readers_for(settings, http, clock, cancelled):
    kwargs = {"monotonic": clock, "cancelled": cancelled}
    limits = settings.read_limits
    if settings.github is not None:
        return {
            repo.id: (GitHubReader(repo, transport, limits, **kwargs),
                      GitHubSource(repo, transport, limits, **kwargs))
            for repo in settings.github.repositories
            for transport in (GitHubGET(repo, http.for_project(repo.id), settings.github.token),)
        }
    config = settings.gitlab
    return {
        project: (GitLabReader(ProjectGET(config, connection), limits, **kwargs),
                  ProjectSource(config, connection, limits, **kwargs))
        for project in config.projects
        for connection in (http.for_project(project),)
    }


def serve_daemon(settings, *, http=None, fetcher=None, cancelled=lambda: False,
                 clock=time.monotonic, wait=None, max_cycles=None, on_cycle=None, now=None):
    """max_cycles, horloge, attente et transport sont des injections de test, pas des CLI."""
    if not isinstance(settings, DaemonConfig):
        raise StoreError("Configuration de daemon requise.")
    if max_cycles is not None and (type(max_cycles) is not int or max_cycles <= 0):
        raise StoreError("Limite de test invalide.")
    http = http or RequestHTTP()
    if wait is None:
        def wait(seconds, *, cancelled):
            end = time.monotonic() + seconds
            while not cancelled() and time.monotonic() < end:
                time.sleep(min(0.1, max(0, end - time.monotonic())))
    backoff = 0
    with SQLiteQueue(settings, now=now) as store, ExitStack() as resources:
        if cancelled():
            return "cancelled"
        store.recover()
        require_export_root(settings.output_dir)
        for key in store.keys():
            if cancelled():
                return "cancelled"
            for job in store.load(key).jobs:
                export_saved(store, key, job.id, settings.output_dir)
        if not cancelled():
            resources.enter_context(serve_jobs_api(store))
        forge = ForgeReads(http, store, clock, settings.backoff_initial, settings.backoff_max,
                           github=settings.github is not None)

        def observed_fetch(checkout, ref, expected):
            metric = "checkout:git-fetch"
            forge.counts[metric] = forge.counts.get(metric, 0) + 1
            if fetcher is None:
                return checkout.fetch(ref, expected, settings.forge.token)
            return fetcher(checkout, ref, expected)

        def wait_until(due):
            while not cancelled() and clock() < due:
                before = clock()
                wait(min(0.25, due - before), cancelled=cancelled)
                if clock() <= before and not cancelled():
                    raise LiveError("Attente du daemon sans progression.")

        # Après redémarrage, ne pas dépasser la première demande compatible
        # si son projet est encore suspendu. Sans demande, un projet sain avance.
        due = forge.next_cycle(settings.forge.projects)
        for key, job_id in store.pending():
            if not incompatible_job(store.job(key, job_id), settings.forge.identity, load_daemon_prompt):
                due = max(due, forge.blocked_until(key.project))
                break
        wait_until(due)
        number = 0
        while not cancelled():
            number += 1
            started = clock()
            event = {"code": "ok", "generated": 0, "blocked": 0}
            retry, fatal = False, False
            forge.phase = "inventory"
            forge.throttled.clear()
            forge.counts.clear()
            readers = readers_for(settings, forge, clock, cancelled)
            confirmed = set()
            deferred = set()
            for project, (reader, _) in readers.items():
                try:
                    checkpoint = store.now()
                    conversations = reader.collect_project(store.instance, project)
                    if cancelled():
                        return "cancelled"
                    blocked, incompatible = admit_project(
                        store, project, conversations, checkpoint, load_daemon_prompt)
                    event["blocked"] += blocked
                    deferred.update(incompatible)
                    for key in incompatible:
                        _warn_deferred(key)
                    confirmed.update(c.key for c in conversations)
                except CollectionError as exc:
                    event["code"] = "read:" + exc.code.value
                    if exc.code is ReadCode.CANCELLED:
                        return "cancelled"
                    if exc.code is ReadCode.RATE_LIMIT:
                        retry = True
                        if clock() < forge.blocked_until(0):
                            break
                        continue
                    project_retry = exc.code in (
                        ReadCode.TIMEOUT, ReadCode.TRANSPORT, ReadCode.RATE_LIMIT,
                        ReadCode.CHANGED, ReadCode.INCOMPLETE)
                    retry = retry or project_retry
                    fatal = not project_retry
                    if fatal:
                        break
            if not fatal and clock() >= forge.blocked_until(0):
                forge.phase = "recheck"
                for key, job_id in store.pending():
                    if cancelled():
                        return "cancelled"
                    if key in deferred:
                        continue
                    if key not in confirmed:
                        if incompatible_job(store.job(key, job_id), settings.forge.identity, load_daemon_prompt):
                            # L'incompatibilité est vérifiable sans collecte distante.
                            event["blocked"] += 1
                            _warn_deferred(key)
                            continue
                        # Une collecte manquante ne permet pas de dépasser ce job.
                        break
                    try:
                        result = process_job(
                            settings, store, key, job_id, readers[key.project][1], http,
                            cancelled=cancelled, fetcher=observed_fetch)
                    except CollectionError as exc:
                        event["code"] = "read:" + exc.code.value
                        fatal = True
                        break
                    event["generated"] += 1
                    if result.get("budget_scope") == "shared_financial":
                        return "budget_exhausted"
                    if result["code"] == "cancelled":
                        return "cancelled"
                    event["blocked"] += result["code"] != "result_ready"
                    if 0 in forge.throttled or key.project in forge.throttled:
                        event["code"] = "read:rate_limit"
                        retry = True
                        break
            if not retry and not fatal:
                forge.capped_delay.clear()
            _LOG.debug("Lectures forge par phase/catégorie : %s ; durée du cycle : %.3f s.",
                       forge.counts, clock() - started)
            if on_cycle is not None:
                on_cycle(number, dict(event))
            if cancelled():
                return "cancelled"
            if fatal:
                return "stopped:" + event["code"]
            if max_cycles is not None and number >= max_cycles:
                return "cycle_limit"
            backoff = min(settings.backoff_max, backoff * 2 if backoff else
                          settings.backoff_initial) if retry else 0
            due = clock() + backoff if retry else max(clock(), started + settings.interval_seconds)
            wait_until(max(due, forge.next_cycle(settings.forge.projects)))
        return "cancelled"
