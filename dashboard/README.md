# ELO Parent Dashboard (`dashboard/`)

React Native + Expo + TypeScript companion mobile/web application for supervising, configuring, and interacting with **ELO**.

Designed with a high-contrast dark monochromatic aesthetic ("Nothing OS"-inspired: pure `#000000` canvas, `#111111` / `#1A1A1A` surface hierarchy, and color reserved strictly for safety/state signals) so parents can verify robot status in under 500 ms.

---

## Core Capabilities

- **Live Control Cockpit (`ControlScreen`, `HomeMainScreen`):** Displays robot state (`Moving`, `Interacting`, `Stopped`), subsystem health (`AI Engine`, `Audio`), ultrasonic obstacle warnings, and primary `FOLLOW` / `INTERACT` / `STOP` controls.
- **Timestamped Camera Target Selection (`LiveCameraSelector`, `TargetSelector`):** Polls `GET /camera/frame` and `GET /targets` to overlay normalized bounding boxes and resolve taps through `POST /v2/target/select` against exact `frame_timestamp` history.
- **Safety Gate Enforcement:** Keeps `FOLLOW` locked whenever `/v2/state` reports `motion.enabled: false` and surfaces the Pi's rejection reason without bypassing physical safety.
- **Dual Voice Routing (`VoiceScreen`, `SettingsMainScreen`):** Switch voice capture/playback between **ELO Hardware** (Pi I2S mic/speaker) and **Laptop Mode** (`/api/laptop-audio/*` on the backend host).
- **Privacy & Parental Guardrails (`LimitsScreen`, `PrivacyCard`):** One-tap microphone hardware mute, transcript exclusion (`REPORT_VISIBILITY`), and daily time limits.
- **Pedagogical Session Reports (`ReportsScreen`, `ReportDetailScreen`):** Chronological session ledger with duration, obstacle avoidance counts, child questions, vocabulary pill cloud, and full dialogue transcripts.
- **Offline Zero-Dependency Mock Server (`mock-server/server.js`):** Full REST API simulator on port `8090` for hardware-free UI development.

---

## Tech Stack

- **Framework:** React Native `0.88.1` + Expo SDK `58` + TypeScript `~6.0`
- **Navigation:** `@react-navigation/native`, bottom tabs (`Home`, `Reports`, `Limits`, `Settings`), and native stacks
- **State & Persistence:** React Context (`src/context/ELOContext.tsx` with 1500 ms non-overlapping polling loop and 3-failure offline hysteresis) + `AsyncStorage`
- **Mock Server:** Zero-dependency Node.js `http` server

---

## Getting Started

### 1. Install Dependencies & Configure Endpoints

```bash
cd dashboard
npm install
cp .env.example .env
```

Edit `.env`:

```dotenv
# Raspberry Pi 5 ELO Core (or http://localhost:8090 for mock mode)
EXPO_PUBLIC_ELO_CORE_URL=http://192.168.1.100:8090

# Host running `backend/` (required for Laptop Mode voice routing)
EXPO_PUBLIC_ELO_BACKEND_URL=http://192.168.1.50:8000
```

### 2. Run Offline With the Mock Server (Optional)

```bash
# Terminal 1 — starts simulated Pi Core on :8090
npm run mock
```

### 3. Start Expo & Typecheck

```bash
# Terminal 2
npm start          # Press 'a' (Android), 'i' (iOS), or 'w' (Web)

# Verify TypeScript types
npm run typecheck
```

For full mock server endpoints and testing toggles, see [`mock-server/README.md`](mock-server/README.md) and [`../docs/protocols/pi-dashboard-v2.md`](../docs/protocols/pi-dashboard-v2.md).
