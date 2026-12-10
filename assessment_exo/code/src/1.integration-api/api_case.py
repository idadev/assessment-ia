import argparse
import asyncio
import json
import os

from api_runtime import REQUEST, Service, TaskStore


MODEL = 'openai/gpt-5.6-sol'
CASES = {
    'courante': ('EXEMPLE FICTIF : merci de vérifier mon accès au portail.', None),
    'resolue': ('EXEMPLE FICTIF : mon accès fonctionne, vous pouvez fermer la demande.',
                'EXEMPLE FICTIF : accès vérifié par le demandeur.'),
    'incomplete': ('EXEMPLE FICTIF : cela ne fonctionne toujours pas.', None),
}


async def run_live(key, case='courante', lot=False, timeout=90, max_tokens=2048):
    from openrouter_provider import OpenRouterProvider, make_client

    text, proof = CASES[case]
    requests = [
        dict(REQUEST, reference=f'R-{i}', perimetre=[f'R-{i}'],
             texte=text, preuve_resolution=proof)
        for i in range(1, 5 if lot else 2)
    ]
    store = TaskStore()
    async with make_client() as client:
        provider = OpenRouterProvider(client, key, max_tokens=max_tokens)
        service = Service(provider, store)
        results = []
        deadline = False
        try:
            async with asyncio.timeout(timeout):
                results = await service.batch(requests)
        except TimeoutError:
            deadline = True
        complete = (not deadline and len(provider.outcomes) == len(requests)
                    and all(r['status'] == 'complet' for r in provider.outcomes.values()))
        return {
            'inference_source': 'openrouter', 'data_kind': 'synthetic',
            'effects_kind': 'memory', 'requested_model': MODEL,
            'integration_ok': complete, 'deadline_exceeded': deadline,
            'calls': provider.calls, 'peak_calls': provider.peak,
            'provider_outcomes': provider.outcomes,
            'results': results, 'tasks': store.snapshot(), 'journal': service.journal,
        }


def main():
    parser = argparse.ArgumentParser(description='Qualification de demandes synthétiques')
    parser.add_argument('--live', action='store_true', help='Autoriser un appel payant')
    parser.add_argument('--model', choices=[MODEL], default=MODEL)
    parser.add_argument('--case', choices=CASES, default='courante')
    parser.add_argument('--lot', action='store_true', help='Traiter quatre demandes synthétiques')
    parser.add_argument('--timeout', type=float, default=90)
    parser.add_argument('--max-tokens', type=int, default=2048)
    args = parser.parse_args()
    key = os.environ.get('OPENROUTER_API_KEY', '').strip()
    if not args.live:
        parser.error('--live est nécessaire ; aucun appel effectué')
    if not key or any(c.isspace() for c in key):
        parser.error('OPENROUTER_API_KEY absente ou invalide')
    if not 0 < args.timeout <= 300 or not 1 <= args.max_tokens <= 4096:
        parser.error('Délai ou plafond de sortie hors limites')
    result = asyncio.run(run_live(
        key, args.case, args.lot, args.timeout, args.max_tokens))
    print(json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False))
    return 0 if result['integration_ok'] else 1


if __name__ == '__main__':
    raise SystemExit(main())
