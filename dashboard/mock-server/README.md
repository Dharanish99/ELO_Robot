# ELO Mock Pi Core Server (`dashboard/mock-server/`)

Lightweight, zero-dependency Node.js HTTP server (`server.js`) simulating the Raspberry Pi 5 `elo_core` REST API on port `8090` (`0.0.0.0`) for offline Dashboard testing.

## Usage

```bash
cd dashboard
npm run mock
# Optional custom port or unlocked follow simulation:
PORT=8090 ELO_MOTION_ENABLED=1 node mock-server/server.js
```

> By default, the mock server starts with `motion.enabled = false` to mirror the Pi's uncommissioned safety gate (`FOLLOW` stays rejected unless `ELO_MOTION_ENABLED=1` is set on the mock process).

## Implemented Endpoints

- **Health & State:** `GET /health`, `GET /status`, `GET /v2/state`
- **Vision & Targets:** `GET /targets`, `POST /v2/target/select`, `POST /v2/target/clear`, `POST /target` (legacy rejection check), `/camera/status`, `/camera/frame`
- **Motion & Mode:** `POST /mode` (`FOLLOW` / `INTERACT` / `STOP`), `POST /stop`, `POST /v2/demo-mode`
- **Audio & Interaction:** `GET /audio/status`, `POST /audio/start`, `POST /audio/stop`, `POST /interaction/start`, `POST /interaction/end`
- **Reports, Limits & Privacy:** `GET /api/session/current`, `GET /api/reports?limit=10`, `GET /api/reports/:id`, `GET /api/restrictions`, `POST /api/restrictions`, `POST /api/privacy/visibility`, `POST /api/privacy/mute`
- **Test Triggers:** `POST /api/test/toggle-obstacle`, `POST /api/test/toggle-ai`, `POST /api/test/toggle-audio`
