#!/usr/bin/env bash
# Start the library web app. Runs inside WSL (Ubuntu) or any Linux shell.
# The database must live on a Linux filesystem: SeekDB fails to open a
# database directory under /mnt/<drive> (mounts report seekdb_open code=-1).
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
VENV="${LIBRARY_VENV:-$HOME/.venvs/library}"
DB="${LIBRARY_DB:-$HOME/library-web-db}"
MODEL="${LIBRARY_SEARCH_MODEL:-$HOME/models/bge-small-zh-v1.5}"
PORT="${LIBRARY_PORT:-5000}"
LOG="${LIBRARY_LOG:-$HOME/library-web.log}"

PY="$VENV/bin/python"
if [ ! -x "$PY" ]; then
  echo "No virtualenv at $VENV. Create it first: python3 -m venv $VENV && $VENV/bin/pip install -r requirements.txt -r requirements-search.txt" >&2
  exit 1
fi

if [ ! -d "$DB" ]; then
  echo "Database $DB not found. Initialise it first:" >&2
  echo "  $PY web.py init --db $DB && $PY web.py password --db $DB --user 1" >&2
  exit 1
fi

if [ ! -d "$MODEL" ]; then
  echo "Model $MODEL not found. Semantic search needs BAAI/bge-small-zh-v1.5 locally," >&2
  echo "or unset LIBRARY_SEARCH_MODULE to run keyword search only." >&2
fi

# Keep one stable secret so sessions survive restarts.
SECRET_FILE="${LIBRARY_SECRET_FILE:-$HOME/.library-secret}"
[ -f "$SECRET_FILE" ] || "$PY" -c 'import secrets; print(secrets.token_hex(32))' > "$SECRET_FILE"
export LIBRARY_SECRET_KEY="$(cat "$SECRET_FILE")"

cd "$ROOT"
export LIBRARY_SEARCH_MODULE=search
export LIBRARY_SEARCH_MODEL="$MODEL"
export HF_HOME="${HF_HOME:-$HOME/.cache/huggingface}"
exec "$PY" web.py serve --db "$DB" --port "$PORT" >> "$LOG" 2>&1
