#!/usr/bin/env bash
set -euo pipefail

cd "$(dirname "$0")"

if ! command -v python3 >/dev/null 2>&1; then
    echo "Python 3.12+ est requis. Installez python3 puis relancez ./lancer.sh."
    exit 1
fi

if [ ! -d ".venv" ]; then
    echo "Création de l'environnement virtuel (.venv)…"
    python3 -m venv .venv
fi

source .venv/bin/activate

if ! python -c "import PySide6, piper" >/dev/null 2>&1; then
    echo "Installation des dépendances…"
    pip install --upgrade pip
    pip install -r requirements.txt
fi

exec python main.py
