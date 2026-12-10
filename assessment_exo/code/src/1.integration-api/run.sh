#!/bin/sh
set -eu

cd -- "$(dirname -- "$0")"

for command in python3 node npm; do
    if ! command -v "$command" >/dev/null 2>&1; then
        printf 'Prérequis absent du PATH : %s\n' "$command" >&2
        exit 1
    fi
done

python3 -B ensure_localmail.py

python3 -m venv .venv
. .venv/bin/activate
python -m pip install -r requirements.txt
cd frontend
npm ci --ignore-scripts --no-audit --no-fund
npm run build
cd ..

# Le script installé peut conserver le shebang du dossier avant renommage.
exec .venv/bin/python .venv/bin/honcho -e /dev/null start
