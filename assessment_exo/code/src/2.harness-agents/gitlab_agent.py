"""Unique entrée applicative : daemon GitLab ou GitHub en lecture seule."""

import argparse
from pathlib import Path
import signal
import sys

from gitlab_checkout import CheckoutError
from gitlab_config import ConfigError
from gitlab_daemon_config import load_daemon_config
from gitlab_live import LiveError
from gitlab_output import ExportRootError
from gitlab_store import StoreError


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="Agent GitLab ou GitHub : découverte des tickets et MR/PR, rapports locaux",
        allow_abbrev=False)
    parser.add_argument("--config", type=Path, default=Path("gitlab.toml"))
    parser.add_argument("--init", action="store_true",
                        help="initialiser hors réseau un périmètre neuf, puis quitter")
    args = parser.parse_args(argv)
    stopping = False

    def stop(_signum, _frame):
        nonlocal stopping
        stopping = True

    previous = {}
    try:
        settings = load_daemon_config(args.config)
        if args.init:
            from gitlab_queue import InitAsRoot, NoveltyProofError, SQLiteQueue
            try:
                SQLiteQueue.initialize_new_scope(settings)
            except InitAsRoot:
                print("Agent arrêté : --init sous root refusé ; utiliser le compte de service.", file=sys.stderr)
                return 2
            except NoveltyProofError:
                print("Agent arrêté : attestation de nouveauté absente ou invalide.", file=sys.stderr)
                return 2
            print("File SQLite initialisée pour le nouveau périmètre.")
            return 0
        from gitlab_daemon import serve_daemon
        for signum in (signal.SIGTERM, signal.SIGINT):
            previous[signum] = signal.signal(signum, stop)
        forge = "GitHub.com" if settings.github is not None else "GitLab"
        print(f"Forge sélectionnée : {forge}.", flush=True)
        reason = serve_daemon(settings, cancelled=lambda: stopping)
        print("Agent arrêté : " + reason)
        return 0 if reason == "cancelled" else 2
    except ExportRootError:
        print("Agent arrêté : provisionner la racine privée des exports.", file=sys.stderr)
        return 2
    except (ConfigError, LiveError, StoreError, CheckoutError, OSError):
        print("Agent arrêté : configuration, stockage ou budget à vérifier.", file=sys.stderr)
        return 2
    finally:
        for signum, handler in previous.items():
            signal.signal(signum, handler)


if __name__ == "__main__":
    raise SystemExit(main())
