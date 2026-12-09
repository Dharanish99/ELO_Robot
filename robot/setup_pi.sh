#!/usr/bin/env bash
set -euo pipefail

ELO_ROOT="$(cd "$(dirname "$0")" && pwd)"
ELO_INSTALL_USER="$(id -un)"
cd "$ELO_ROOT"

python3 - <<'PY'
import sys
if sys.version_info < (3, 11):
    raise SystemExit('ELO V2 requires Python 3.11 or newer. Keep the working hardware configuration; use a compatible Python environment.')
PY

if [[ "$(uname -m)" != "aarch64" ]]; then
  echo "WARNING: ELO V2 is intended for 64-bit Raspberry Pi OS (aarch64); found $(uname -m)." >&2
fi

sudo apt update
sudo apt install -y \
  python3-venv python3-picamera2 python3-opencv python3-lgpio python3-serial \
  alsa-utils libasound2 curl unzip

python3 -m venv --system-site-packages "$ELO_ROOT/.venv"
source "$ELO_ROOT/.venv/bin/activate"
python -m pip install --upgrade pip
# Picamera2, OpenCV, lgpio and pyserial come from the Pi OS packages above.
python -m pip install --upgrade 'ai-edge-litert>=1.0.0' 'websockets>=14.0' 'numpy>=1.26'

if [[ ! -f "$ELO_ROOT/models/detect.tflite" ]]; then
  "$ELO_ROOT/download_model.sh"
fi

for ELO_GROUP in gpio dialout; do
  if getent group "$ELO_GROUP" >/dev/null 2>&1; then
    sudo usermod -aG "$ELO_GROUP" "$ELO_INSTALL_USER" || true
  fi
done

mkdir -p "$ELO_ROOT/data"
cp -n "$ELO_ROOT/.env.example" "$ELO_ROOT/.env" 2>/dev/null || true

python -B -m compileall -q \
  "$ELO_ROOT/elo_core" "$ELO_ROOT/elo_follow" "$ELO_ROOT/elo_hal" \
  "$ELO_ROOT/elo_brain" "$ELO_ROOT/elo_vision" "$ELO_ROOT/elo_voice" \
  "$ELO_ROOT/elo_runtime" "$ELO_ROOT/tools"

python - <<'PY'
import sys
print("Python:", sys.version)
failed = []
for name in ("cv2", "lgpio", "serial", "websockets", "picamera2", "ai_edge_litert"):
    try:
        module = __import__(name)
        print(f"{name}: OK {getattr(module, '__version__', '')}")
    except Exception as exc:
        print(f"{name}: FAILED {exc}")
        failed.append(name)
if failed:
    raise SystemExit('Setup incomplete; failed imports: ' + ', '.join(failed))
PY

python -B "$ELO_ROOT/tools/verify_hardware.py" --json

cat <<'MSG'

Setup complete.

Before powering the motors:
  1. Edit .env and set BACKEND_HTTP_URL, BACKEND_WS_URL, and ROBOT_DEVICE_TOKEN.
  2. Keep ELO_MOTION_ENABLED=0.
  3. With the motor battery disconnected, run:
       source .venv/bin/activate
       python -B tools/verify_hardware.py --probe --json
  4. Follow docs/HARDWARE_VALIDATION_RUNBOOK.md in order.

Start ELO after the non-motion checks:
  ./start.sh

REST API:          http://<PI-IP>:8090
Dashboard WebSocket ws://<PI-IP>:8091/v2/ws
MSG
