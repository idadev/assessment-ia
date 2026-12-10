"""Service web local unique, assets Svelte et API de support."""

import asyncio
from copy import deepcopy
import hashlib
import json
import re
from pathlib import Path

from aiohttp import web

from api_bench import BoundaryError
from openrouter_provider import ProviderError, make_client
from support_config import ConfigError, Settings, load_settings
from support_domain import SupportStore
from support_mail import MailError
from support_mail_process import MailProcess, STOP_TIMEOUT
from support_provider import SupportProvider
from support_workflow import SupportService
from support_priority import estimate
from support_storage import StateDB, StorageError, restore_store


ROOT = Path(__file__).resolve().parent
STATE = web.AppKey('support', object)


class State:
    def __init__(self, settings, store, collector, provider, assets, database=None):
        self.settings = settings
        self.store = store
        self.collector = collector
        self.provider = provider
        self.assets = assets
        self.active = 0
        self.mail_task = None
        self.errors = 0
        self.service = None
        self.stopping = False
        self.database = database
        self.storage_failed = False
        self.saved_inference = dict(calls=0, outcomes={})
        self.saved_service = dict(sequence=0, previous=None, journal=[])
        self.mail_account = hashlib.sha256(json.dumps([
            settings.imap_local_test, settings.imap_host, settings.imap_port,
            settings.imap_user, settings.imap_mailbox,
        ]).encode()).hexdigest()
        if database is not None:
            self.restore(database.load())

    def restore(self, data):
        if data is None:
            return
        try:
            if not isinstance(data, dict) or set(data) != {'store', 'mail', 'inference', 'service', 'errors'}:
                raise StorageError()
            mail, inference, service = data['mail'], data['inference'], data['service']
            if (not isinstance(mail, dict) or set(mail) != {'account', 'cursor', 'validity'}
                    or not isinstance(mail['account'], str) or len(mail['account']) != 64
                    or type(mail['cursor']) is not int or not 0 <= mail['cursor'] <= 4294967295
                    or (mail['validity'] is not None and (
                        type(mail['validity']) is not int or not 1 <= mail['validity'] <= 4294967295))
                    or not isinstance(inference, dict) or set(inference) != {'calls', 'outcomes'}
                    or type(inference['calls']) is not int or not 0 <= inference['calls'] <= 4
                    or not isinstance(inference['outcomes'], dict) or len(inference['outcomes']) > 4
                    or not isinstance(service, dict) or set(service) != {'sequence', 'previous', 'journal'}
                    or type(service['sequence']) is not int or service['sequence'] < 0
                    or not isinstance(service['journal'], list) or len(service['journal']) > 4
                    or type(data['errors']) is not int or data['errors'] < 0):
                raise StorageError()
            previous = service['previous']
            if previous is not None:
                if (not isinstance(previous, dict) or set(previous) != {'email', 'summary'}
                        or previous['email'] not in data['store']['clients']
                        or not isinstance(previous['summary'], dict)
                        or set(previous['summary']) != {'id', 'subject', 'date', 'text'}
                        or any(not isinstance(value, str) for value in previous['summary'].values())):
                    raise StorageError()
            self.store = restore_store(data['store'])
            self.saved_inference = deepcopy(inference)
            # Une requête interrompue ne doit jamais être rejouée au démarrage.
            for reference, outcome in self.saved_inference['outcomes'].items():
                if not isinstance(outcome, dict):
                    raise StorageError()
                if outcome.get('status') == 'en_attente':
                    self.saved_inference['outcomes'][reference] = dict(status='interrompu', output=None)
            self.saved_service = deepcopy(service)
            self.errors = data['errors']
            if mail['account'] == self.mail_account:
                self.collector.cursor, self.collector.validity = mail['cursor'], mail['validity']
        except (ValueError, TypeError, KeyError, BoundaryError):
            raise StorageError() from None

    def checkpoint(self):
        if self.database is None:
            return
        if self.storage_failed:
            raise StorageError()
        inference = (dict(calls=self.provider.calls, outcomes=self.provider.outcomes)
                     if self.provider is not None else self.saved_inference)
        service = (dict(sequence=self.service.sequence, previous=self.service.previous,
                        journal=self.service.journal) if self.service is not None else self.saved_service)
        try:
            self.database.save(dict(
                store=self.store.snapshot(), mail=dict(account=self.mail_account,
                    cursor=getattr(self.collector, 'cursor', 0), validity=getattr(self.collector, 'validity', None)),
                inference=inference, service=service, errors=self.errors))
        except StorageError:
            # Aucun succès HTTP ni nouvelle mutation sur un état non durable.
            self.storage_failed = True
            raise


def fail(code, status=400):
    return web.json_response({'error': code}, status=status)


@web.middleware
async def boundary(request, handler):
    state = request.app[STATE]
    port = request.transport.get_extra_info('sockname')[1]
    if request.host not in (f'127.0.0.1:{port}', f'localhost:{port}'):
        return fail('host_refused', 403)
    if request.method not in ('GET', 'HEAD'):
        if request.headers.get('Origin') != f'http://{request.host}':
            return fail('origin_refused', 403)
        if request.content_type != 'application/json':
            return fail('json_required', 400)
    if state.active >= 4:
        return fail('api_busy', 429)
    if state.storage_failed:
        return fail('storage_failed', 503)
    state.active += 1
    try:
        response = await handler(request)
    except web.HTTPRequestEntityTooLarge:
        response = fail('request_size', 413)
    except (json.JSONDecodeError, UnicodeError, RecursionError):
        response = fail('json_invalid')
    except BoundaryError:
        response = fail('domain_contract', 409)
    except StorageError:
        response = fail('storage_failed', 503)
    except MailError as error:
        response = web.json_response(error.diagnostic(), status=502)
    except ProviderError as error:
        response = fail(str(error), 429 if str(error) == 'request_budget' else 502)
    except TimeoutError:
        response = fail('inference_deadline', 503)
    except web.HTTPException as error:
        response = fail('route_error', error.status)
    except Exception:
        state.errors += 1
        response = fail('internal_error', 500)
    finally:
        if request.method not in ('GET', 'HEAD') and not state.storage_failed:
            try:
                state.checkpoint()
            except StorageError:
                response = fail('storage_failed', 503)
        state.active -= 1
    response.headers.update({
        'X-Content-Type-Options': 'nosniff',
        'Cache-Control': 'no-store',
        'Content-Security-Policy': "default-src 'self'; script-src 'self'; style-src 'self'; "
                                   "img-src 'none'; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'",
    })
    return response


async def payload(request, required, optional=()):
    # Le contrôle est aussi effectué sur le flux décodé par aiohttp.
    data = await request.json()
    if not isinstance(data, dict) or set(data) - set(required) - set(optional) or set(required) - set(data):
        raise web.HTTPBadRequest()
    return data


async def index(request):
    path = request.app[STATE].assets / 'index.html'
    if not path.is_file() or path.is_symlink():
        return fail('frontend_build_missing', 503)
    return web.FileResponse(path)


async def asset(request):
    name = request.match_info['name']
    # Seulement les fichiers plats hachés produits par la construction, jamais le dépôt.
    if not re.fullmatch(r'[A-Za-z0-9_-]+-[A-Za-z0-9_-]+\.(js|css)', name):
        return fail('asset_unknown', 404)
    path = request.app[STATE].assets / 'assets' / name
    if (path.parent.is_symlink() or not path.is_file() or path.is_symlink()
            or path.stat().st_size > 2097152):
        return fail('asset_unknown', 404)
    return web.FileResponse(path)


async def snapshot(request):
    state = request.app[STATE]
    result = state.store.snapshot()
    result['priorities'] = [estimate(message) for message in result['messages']]
    result['runtime'] = dict(
        memory_only=state.database is None, imap_enabled=state.settings.imap_enabled,
        llm_enabled=state.settings.openrouter_enabled,
        calls=state.provider.calls if state.provider is not None else state.saved_inference['calls'],
        max_calls=4, imap_busy=state.mail_task is not None and not state.mail_task.done(),
        errors=state.errors,
    )
    return web.json_response(result)


async def classification(request):
    data = await payload(request, ('message_id',))
    return web.json_response(estimate(request.app[STATE].store.message(data['message_id'])))


async def synchronize(request):
    await payload(request, ())
    state = request.app[STATE]
    if state.stopping:
        return fail('service_stopping', 503)
    if not state.settings.imap_enabled:
        return fail('imap_disabled', 503)
    if state.mail_task is not None and not state.mail_task.done():
        return fail('imap_busy', 429)
    capacity = state.store.MAX_MESSAGES - len(state.store.snapshot()['messages'])
    if capacity <= 0:
        return fail('message_budget', 429)

    async def receive():
        result = await state.collector.collect(min(8, capacity))
        existing = len(state.store.snapshot()['messages'])
        for message in result['messages']:
            state.store.receive(**message)
        state.checkpoint()
        return dict(imported=len(state.store.snapshot()['messages']) - existing,
                    rejected=result['rejected'], scanned=result['scanned'])

    state.mail_task = asyncio.create_task(receive())
    # Une déconnexion navigateur ne tue pas le travailleur et ne libère pas sa place.
    state.mail_task.add_done_callback(lambda task: task.exception() if not task.cancelled() else None)
    try:
        result = await asyncio.wait_for(asyncio.shield(state.mail_task), timeout=32)
    except TimeoutError:
        return fail('imap_still_running', 503)
    return web.json_response(result)


async def propose(request):
    data = await payload(request, ('message_id', 'mode'), ('ticket_id',))
    state = request.app[STATE]
    message = state.store.message(data['message_id'])
    if data['mode'] == 'manuel':
        action = 'complement' if data.get('ticket_id') else 'nouveau'
        proposal = state.store.propose(message['id'], {
            'titre': message['subject'], 'resume': '', 'application': '',
            'symptome': '', 'impact': '', 'categorie': 'autre ou à préciser',
            'priorite': 'a_preciser', 'questions': [], 'sources': [],
        }, action, data.get('ticket_id'))
        return web.json_response(proposal, status=201)
    if data['mode'] == 'llm':
        if not state.settings.openrouter_enabled or state.provider is None:
            return fail('llm_disabled', 503)
        async with asyncio.timeout(90):
            proposal = await state.service.prepare(message['id'], data.get('ticket_id'))
        return web.json_response(proposal, status=201)
    return fail('mode_unknown')


async def revise(request):
    data = await payload(request, ('version', 'fields', 'action'))
    return web.json_response(request.app[STATE].store.revise(
        request.match_info['pid'], data['version'], data['fields'], data['action']))


async def apply(request):
    data = await payload(request, ('version', 'action_id'))
    result = request.app[STATE].service.apply(
        request.match_info['pid'], data['version'], data['action_id'])
    return web.json_response(result)


async def batch_apply(request):
    data = await payload(request, ('items',))
    return web.json_response({'results': request.app[STATE].service.batch(data['items'])})


def create_app(settings=None, *, store=None, collector=None, provider=None, assets=None, database=None):
    settings = settings if settings is not None else Settings()
    state = State(settings, store if store is not None else SupportStore(),
                  collector if collector is not None else MailProcess(settings),
                  provider, Path(assets) if assets is not None else ROOT / 'frontend' / 'dist', database)
    app = web.Application(client_max_size=32768, middlewares=[boundary],
                          handler_args={'max_line_size': 8192, 'max_field_size': 8192,
                                        'max_headers': 32, 'auto_decompress': False})
    app[STATE] = state

    async def resources(app):
        async with make_client() as client:
            if state.provider is None and settings.openrouter_enabled:
                state.provider = SupportProvider(client, settings.openrouter_key)
            if state.provider is not None and state.database is not None:
                state.provider.calls = state.saved_inference['calls']
                state.provider.outcomes = deepcopy(state.saved_inference['outcomes'])
                state.provider.on_reserved = state.checkpoint
            state.service = SupportService(state.store, state.provider)
            state.service.sequence = state.saved_service['sequence']
            state.service.previous = deepcopy(state.saved_service['previous'])
            state.service.journal = deepcopy(state.saved_service['journal'])
            state.checkpoint()
            try:
                yield
            finally:
                if not state.stopping:
                    await stop_mail(app)
                if not state.storage_failed:
                    state.checkpoint()

    async def stop_mail(app):
        state.stopping = True
        task = state.mail_task
        if task is not None and not task.done():
            if not task.cancelling():
                task.cancel()
            # Aucune attente illimitée pendant l'arrêt, même en cas de défaut
            # d'un collecteur de test injecté. Le processus normal est tué/récolté.
            _, pending = await asyncio.wait({task}, timeout=STOP_TIMEOUT)
            if pending:
                state.errors += 1

    app.cleanup_ctx.append(resources)
    app.on_shutdown.append(stop_mail)
    app.add_routes([
        web.get('/', index), web.get('/assets/{name}', asset),
        web.get('/api/state', snapshot), web.post('/api/sync', synchronize),
        web.post('/api/classification', classification),
        web.post('/api/proposals', propose),
        web.patch('/api/proposals/{pid}', revise),
        web.post('/api/proposals/{pid}/apply', apply),
        web.post('/api/batch/apply', batch_apply),
    ])
    return app


def main(*, database_path=ROOT / 'tmp' / 'state.sqlite3'):
    database = None
    try:
        settings = load_settings()
        if database_path is not None:
            database = StateDB(database_path)
        app = create_app(settings, database=database)
    except (ConfigError, OSError, StorageError):
        if database is not None:
            database.close()
        print('Configuration ou stockage local invalide/inaccessible ; valeurs non affichées.')
        return 2
    try:
        web.run_app(app, host='127.0.0.1', port=settings.port,
                    access_log=None, shutdown_timeout=35)
    finally:
        if database is not None:
            database.close()
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
