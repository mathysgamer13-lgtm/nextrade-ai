#!/usr/bin/env bash
# Installation locale (macOS, Linux) : ./scripts/install.sh
set -euo pipefail
cd "$(dirname "$0")/.."
PY=$(command -v python3.13 || command -v python3.12 || command -v python3)
"$PY" -c 'import sys; sys.exit(sys.version_info < (3, 12))' || { echo "Python 3.12 ou plus récent est nécessaire."; exit 1; }
command -v npm >/dev/null || { echo "Node.js 22 est nécessaire : https://nodejs.org"; exit 1; }
"$PY" -m venv backend/.venv
backend/.venv/bin/pip install -q -r backend/requirements-dev.txt
(cd frontend && npm ci --no-audit --no-fund && npm run build)
cd backend
if [ ! -f .env ]; then
  grep -v -E '^# (SECRET_KEY|SETUP_TOKEN|ENGINE_TOKEN|BACKUP_KEY|VAPID_P)' .env.example > .env
  .venv/bin/python -m app.cli secrets >> .env
  chmod 600 .env
fi
.venv/bin/alembic upgrade head
echo; echo "Installation terminée. Code d'installation à saisir dans l'application :"; grep '^SETUP_TOKEN=' .env | cut -d= -f2-
echo "Démarrez avec : ./scripts/start.sh, puis ouvrez http://localhost:8000"
