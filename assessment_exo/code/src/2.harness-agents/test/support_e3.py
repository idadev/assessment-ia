"""Chemins des tests applicatifs E3 ; aucun chargement d'E2 ou des audits privés."""

from pathlib import Path
import sys

APP = Path(__file__).resolve().parents[1]
ROOT = APP.parent
sys.path.insert(0, str(APP))
sys.path.insert(0, str(APP / "test/legacy"))
