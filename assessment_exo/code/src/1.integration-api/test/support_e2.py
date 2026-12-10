"""Chemins des tests applicatifs E2 ; aucun chargement des vérifications privées."""

from pathlib import Path
import sys

TESTS = Path(__file__).resolve().parent
APP = TESTS.parent
ROOT = APP.parent
sys.path.insert(0, str(APP))
