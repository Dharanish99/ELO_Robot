# ESP32-S3 UART Face Protocol & Emotion Reference

ELO's expressive eyes run as a split **Pi state-machine + ESP32 local vector rasterizer**:
- **Raspberry Pi (`robot/elo_core/face/`):** Runs `ExpressionDirector` and the 21-segment eye animation timeline (`animation.py`, `timeline.py`) in a `760×760` logical space (`FACE_SCALE = 0.86`).
- **ESP32-S3 (`firmware/esp32-face/esp32_face.ino`):** Receives compact JSON pose frames over UART and renders dual anti-aliased eye shapes onto an `800×480` ST7265 RGB565 panel using two PSRAM framebuffers (`Arduino_Canvas`) to prevent tearing.

## UART Transport Framing (`/dev/ttyAMA0` @ 460800 baud)

`elo_hal/display_uart.py` uses a bounded sliding window (`window_size = 4`, `ack_deadline_ms = 300`, `frame_fps = 30`) with stale-frame drop protection:

```text
Pi  -> ESP32:  FRAME <sequence> <JSON_PAYLOAD>\n
ESP32 -> Pi :  ACK <sequence> RENDER_MS=<ms>\n
```

- Every `ACK` provides deterministic back-pressure so the Pi never overflows the ESP32 `8192`-byte UART line buffer.
- Smooth look offsets, circle↔pill morph (`open_amount`), asymmetric eye geometry, scale breathing, and sleep Z particles are encoded directly in each state frame.

---

## Face V3 Emotion & Motion Gallery (22 Rendered States)

| State | Preview | State | Preview |
| :--- | :---: | :--- | :---: |
| `intro_hii` | ![intro_hii](../assets/face-emotions/intro_hii.png) | `intro_this_is_elo` | ![intro_this_is_elo](../assets/face-emotions/intro_this_is_elo.png) |
| `01_settle` | ![01_settle](../assets/face-emotions/01_settle.png) | `02_blink` | ![02_blink](../assets/face-emotions/02_blink.png) |
| `03_look_horizontal` | ![03_look_horizontal](../assets/face-emotions/03_look_horizontal.png) | `04_look_vertical` | ![04_look_vertical](../assets/face-emotions/04_look_vertical.png) |
| `05_curious` | ![05_curious](../assets/face-emotions/05_curious.png) | `06_confused` | ![06_confused](../assets/face-emotions/06_confused.png) |
| `07_surprise` | ![07_surprise](../assets/face-emotions/07_surprise.png) | `08_excited` | ![08_excited](../assets/face-emotions/08_excited.png) |
| `09_happy_bounce` | ![09_happy_bounce](../assets/face-emotions/09_happy_bounce.png) | `10_wink` | ![10_wink](../assets/face-emotions/10_wink.png) |
| `11_playful_double_wink` | ![11_playful_double_wink](../assets/face-emotions/11_playful_double_wink.png) | `12_shy` | ![12_shy](../assets/face-emotions/12_shy.png) |
| `13_cute_blush` | ![13_cute_blush](../assets/face-emotions/13_cute_blush.png) | `14_thinking` | ![14_thinking](../assets/face-emotions/14_thinking.png) |
| `15_suspicious` | ![15_suspicious](../assets/face-emotions/15_suspicious.png) | `16_angry` | ![16_angry](../assets/face-emotions/16_angry.png) |
| `17_scared_nervous` | ![17_scared_nervous](../assets/face-emotions/17_scared_nervous.png) | `18_sad` | ![18_sad](../assets/face-emotions/18_sad.png) |
| `19_drowsy` | ![19_drowsy](../assets/face-emotions/19_drowsy.png) | `20_sleep` | ![20_sleep](../assets/face-emotions/20_sleep.png) |

The complete Word design reference document is preserved at [`../assets/ELO_Face_V3_Emotion_Reference.docx`](../assets/ELO_Face_V3_Emotion_Reference.docx).
