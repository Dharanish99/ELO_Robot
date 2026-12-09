#!/usr/bin/env bash
set -u

echo '=== ELO AUDIO STATE DIAGNOSTIC ==='
echo

echo '--- ELO/systemd processes ---'
pgrep -af 'elo_core.main|elo-core.service' || true

echo

echo '--- audio child processes ---'
pgrep -af 'arecord|aplay|ffmpeg' || true

echo

echo '--- /dev/snd handles ---'
sudo fuser -v /dev/snd/* 2>/dev/null || true

echo

echo '--- ALSA cards ---'
cat /proc/asound/cards 2>/dev/null || true

echo

echo '--- playback devices ---'
aplay -l 2>/dev/null || true

echo

echo '--- capture devices ---'
arecord -l 2>/dev/null || true

echo

echo '--- GPIO21 (I2S speaker DIN) ---'
GPIOINFO=$(command -v gpioinfo || true)
if [[ -n "$GPIOINFO" ]]; then
  gpioinfo 2>/dev/null | grep -E 'line +21:|GPIO21|line +7:' || true
else
  echo 'gpioinfo not installed'
fi

echo

echo '--- GPIO7 (TB6612 STBY) ---'
if [[ -n "$GPIOINFO" ]]; then
  gpioinfo 2>/dev/null | grep -E 'line +7:|GPIO7' || true
fi

echo

echo '=== END DIAGNOSTIC ==='
