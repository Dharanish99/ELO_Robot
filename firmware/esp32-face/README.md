# ELO Face V3 Firmware (`firmware/esp32-face/`)

Dedicated **ESP32-S3-WROOM-1 N8R8** firmware (`esp32_face.ino`) that renders ELO's dual expressive eyes on an **800×480 ST7265 RGB565** parallel display with **GT911** capacitive touch support.

Instead of streaming heavy video frames over serial, the Raspberry Pi computes eye geometry and emotional transitions (`robot/elo_core/face/`) and transmits compact JSON state vectors over UART at `460800` baud. The ESP32-S3 locally rasterizes each frame into dual PSRAM framebuffers (`Arduino_Canvas` + ESP-IDF RGB panel driver bounce buffers) for tear-free animation.

---

## Hardware Configuration (`esp32_face.ino`)

### UART Link (Raspberry Pi 5 ↔ ESP32-S3)

| Pi 5 Pin | ESP32-S3 GPIO | Signal | Baud / Format |
| :--- | :--- | :--- | :--- |
| `GPIO14` (`TXD0`, Pin 8) | `GPIO48` (`PI_UART_RX`) | Pi → ESP32 | `460800` baud, 8N1 (`FRAME <seq> <JSON>\n`) |
| `GPIO15` (`RXD0`, Pin 10) | `GPIO47` (`PI_UART_TX`) | ESP32 → Pi | `460800` baud, 8N1 (`ACK <seq> RENDER_MS=<ms>\n`) |
| `GND` | `GND` | Common Ground | Mandatory shared reference |

### Display & Touch Pinout (800×480 ST7265 RGB565 + GT911)

| Function | ESP32-S3 GPIO |
| :--- | :--- |
| Control (`DE`, `VSYNC`, `HSYNC`, `PCLK`, `BL`) | `7`, `8`, `9`, `10`, `1` |
| Red (`R0`–`R4`) | `11`, `12`, `13`, `14`, `15` |
| Green (`G0`–`G5`) | `16`, `17`, `18`, `21`, `38`, `39` |
| Blue (`B0`–`B4`) | `40`, `41`, `45`, `46`, `42` |
| Touch (`SDA`, `SCL`, `IRQ`, `RST`) | `2`, `4`, `5`, `6` (I2C addr `0x5D` / `0x14`) |

---

## Dependencies & Flashing

1. Open `firmware/esp32-face/esp32_face.ino` in Arduino IDE (or PlatformIO) targeting **ESP32S3 Dev Module** with **N8R8** (8 MB Flash, 8 MB Octal PSRAM) enabled.
2. Install libraries:
   - `Arduino_GFX_Library`
   - `ArduinoJson`
3. Flash `esp32_face.ino` via USB, then connect UART pins (`GPIO47`/`GPIO48`) to Pi `GPIO14`/`GPIO15` (`/dev/ttyAMA0`).

See [`../../docs/protocols/esp32-uart-face.md`](../../docs/protocols/esp32-uart-face.md) for the complete UART framing specification and the 22 rendered face emotions.
