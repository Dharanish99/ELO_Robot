# Pi ↔ Backend Protocol 2.0 (`/ws/robot/v2`)

**Status:** Frozen WebSocket streaming protocol implemented identically by `backend/app/v2/` and `robot/elo_voice/protocol_v2.py`. Legacy batch clients may continue using `/ws/robot`.

## 1. Connection & Handshake

- **Endpoint:** `ws(s)://<backend-host>:8000/ws/robot/v2`
- **Authentication:** `Authorization: Bearer <ROBOT_DEVICE_TOKEN>` header (query-string tokens are rejected on V2).

Client opens socket and sends `hello`:

```json
{"type":"hello","protocol":"2.0","robot_id":"elo-01"}
```

Server replies with `ready` containing a server-issued UUID `session_id`, `"simulated"` flag (`true` in `DEV_MODE`), audio specs, allowlisted emotions/actions, and limits. Reconnects always create a fresh session and never replay old audio. Idle clients must send `{"type":"ping"}` within `60` seconds (`pong` reply).

## 2. Turn Input Lifecycle (Pi → Backend)

1. **`turn_start`:**
   ```json
   {
     "type": "turn_start",
     "session_id": "<ready UUID>",
     "turn_id": "<new UUID>",
     "encoding": "pcm_s16le",
     "sample_rate": 16000,
     "channels": 1,
     "state": {
       "mood": "valence +0.4 arousal 0.7",
       "seeing": "one person 1.3 m ahead",
       "doing": "idle",
       "session": "fourth turn",
       "last_event": "target reacquired",
       "can": ["look:left", "nod"]
     }
   }
   ```
   Wait for `turn_started` (`seq=0`) before streaming audio.
2. **Binary PCM Input Frames:** Each binary WebSocket message must contain **exactly 640 bytes** (`320` samples = `20 ms` of `16 kHz` mono signed 16-bit little-endian PCM). Maximum turn audio defaults to `30` seconds; input queue holds `100` frames (`2 s`).
3. **`turn_end` / `cancel`:**
   ```json
   {"type":"turn_end","session_id":"<UUID>","turn_id":"<UUID>"}
   {"type":"cancel","session_id":"<UUID>","turn_id":"<UUID>","reason":"barge_in"}
   ```

## 3. Sequenced Turn Output (Backend → Pi)

Every turn-scoped JSON event and binary audio packet shares a single monotonically increasing `seq` (`uint32`, starting at `0`) and turn `epoch` (`uint64`):

| JSON Event | Fields & Semantics |
| :--- | :--- |
| `turn_started` | Input accepted (`seq=0`) |
| `transcript_partial` | `text`, `engine`, `fallback_used`, `provisional=true` |
| `transcript_final` | `text`, `engine`, `fallback_used`, `confidence` (nullable) |
| `emotion` | `emotion` (sent before first audio clause; defaults to `neutral`) |
| `clause` | `text`, `clause_index` (0-based speech text approved by safety engine) |
| `action` | `action`, `request_only=true` (at most one allowlisted hint; Pi arbiter decides) |
| `turn_done` | Terminal event: `status` (`ok` / `safety_response` / `error`), optional `code` |
| `cancelled` | Terminal event on cancellation (`reason`) |

**Emotion Vocabulary:** `neutral`, `happy`, `excited`, `curious`, `thinking`, `confused`, `surprised`, `sad`, `playful`, `sleepy`, `angry`, `scared`.  
**Action Hints:** `look:left`, `look:right`, `look:center`, `nod`, `spin_happy`, `approach`, `back_off` (forwarded only if present in `state.can`).

## 4. Binary PCM Output Packet (`52-byte` Header)

Every binary TTS packet carries a **52-byte** network-order header followed by `1–960` stereo PCM frames (`4–3840` bytes):

| Offset | Length | Type / Value |
| ---: | ---: | :--- |
| `0` | `4` | Magic ASCII `ELO2` |
| `4` | `16` | `session_id` (UUID bytes) |
| `20` | `16` | `turn_id` (UUID bytes) |
| `36` | `8` | `epoch` (`uint64` big-endian) |
| `44` | `4` | Shared `seq` (`uint32` big-endian) |
| `48` | `4` | `clause_index` (`uint32` big-endian) |
| `52` | `4–3840` | Interleaved L/R `48 kHz` signed 16-bit **little-endian** PCM (`PCM_16`) |

On barge-in, `turn_done(error)`, or disconnect, the Pi immediately flushes its playback ring, discards packets with mismatched session/turn/epoch or out-of-order `seq`, and sends `cancel`.
