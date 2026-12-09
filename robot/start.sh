#!/usr/bin/env bash
set -euo pipefail
ROOT="$(cd "$(dirname "$0")" && pwd)"
if [[ ! -x "$ROOT/.venv/bin/python" ]]; then
  echo "[ELO] .venv not found. Run ./setup_pi.sh first." >&2
  exit 1
fi
exec "$ROOT/run.sh"
