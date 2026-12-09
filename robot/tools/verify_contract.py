#!/usr/bin/env python3
"""Static contract checks for the files shipped to the Pi."""
from pathlib import Path

root = Path(__file__).resolve().parents[1]
docs_root = root.parent / 'docs'
checks = {
    'api': root/'elo_core/api.py',
    'backend': root/'elo_core/backend.py',
    'audio': root/'elo_core/audio.py',
    'core': root/'elo_core/core.py',
    'contract': docs_root/'protocols/pi-dashboard-v2.md',
    'voice_v2': root/'elo_voice/protocol_v2.py',
    'voice_worker': root/'elo_voice/worker.py',
    'backend_v2_contract': docs_root/'protocols/pi-backend-v2.md',
}
required = {
    checks['api']: ['/health', '/status', '/targets', '/camera/status', '/camera/frame', '/camera/stream', '/api/reports'],
    checks['backend']: ['audio_start', 'audio_end', 'transcript_final', 'response_start', 'response_end'],
    checks['contract']: ['GET /health', 'POST /target', 'GET /targets', 'GET /camera/status', 'GET /camera/frame', 'GET /camera/stream', 'GET /api/reports?limit=15', 'POST /api/robot/events', '/ws/robot/v2'],
    checks['voice_v2']: ['Authorization', 'Bearer', 'turn_started', 'INPUT_FRAME_BYTES = 640',
                         'OUTPUT_PCM_HEADER', 'turn_end', 'cancel', 'session_id', 'epoch'],
    checks['voice_worker']: ['NetworkLink', 'PCMDevice', 'PlaybackQueue', 'StereoProcessor'],
    checks['backend_v2_contract']: ['640 bytes', '52-byte', '/ws/robot/v2', 'turn_started'],
}
for path, needles in required.items():
    text = path.read_text()
    for needle in needles:
        assert needle in text, f'{needle!r} missing from {path}'
print('All static integration contract checks passed.')
