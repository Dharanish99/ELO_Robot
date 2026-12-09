# Raspberry Pi 5 Wiring, Pinout & Power Architecture

Single source of hardware truth in code: [`robot/hardware.toml`](../../robot/hardware.toml) (validated at startup by `elo_hal/config.py`).

---

## 1. Raspberry Pi 5 GPIO Map (`gpiochip4`)

| Subsystem | Function | BCM GPIO | Physical Pin | Notes |
| :--- | :--- | ---: | ---: | :--- |
| **Motor Driver (TB6612FNG)** | `STBY` | `7` | `26` | Must stay `GPIO7` (never collide with I2S) |
| | Left `IN1` / `IN2` / `PWM` | `17` / `27` / `22` | `11` / `13` / `15` | `invert_left = true`, `800 Hz` PWM |
| | Right `IN1` / `IN2` / `PWM` | `23` / `24` / `25` | `16` / `18` / `22` | `invert_right = false`, `800 Hz` PWM |
| **Ultrasonic (HC-SR04)** | Front `TRIG` / `ECHO` | `5` / `6` | `29` / `31` | Requires `5 V -> 3.3 V` level shift on Echo |
| | Left `TRIG` / `ECHO` | `12` / `13` | `32` / `33` | Requires `5 V -> 3.3 V` level shift on Echo |
| | Right `TRIG` / `ECHO` | `16` / `26` | `36` / `37` | Requires `5 V -> 3.3 V` level shift on Echo |
| **ESP32-S3 Display UART** | `UART TX` (`Pi -> ESP32 RX`) | `14` | `8` | `/dev/ttyAMA0` @ `460800` baud |
| | `UART RX` (`Pi <- ESP32 TX`) | `15` | `10` | Permanently reserved |
| **I2S Audio (`ELOAUDIO`)** | `BCLK` / `LRCLK` | `18` / `19` | `12` / `35` | Permanently reserved for I2S |
| | `INMP441` Mic `DATA` | `20` | `38` | Stereo `S32_LE` @ `48 kHz` (`plughw:ELOAUDIO,0`) |
| | `MAX98357A` Speaker `DIN` | `21` | `40` | Stereo `S16_LE` @ `48 kHz` (`plughw:ELOAUDIO,1`) |

### Camera (`Picamera2` / `OV5647`)
- Stream resolution: `640 × 480` (4:3), configured up to `30 fps` (`15 fps` runtime target)
- Detector: Quantized `SSD-MobileNet V1` (`robot/models/detect.tflite`)

---

## 2. Electrical Safety & Hardware Caveats

1. **Ultrasonic Echo Level Shifting (Mandatory):**
   Never wire a `5 V` HC-SR04 `ECHO` output directly to a `3.3 V` Raspberry Pi GPIO pin. Use a level shifter or resistor divider per channel:
   ```text
   ECHO (5 V) ---> [ 1 kOhm ] ---> Pi GPIO (~3.33 V) ---> [ 2 kOhm ] ---> GND
   ```
   Sensors are triggered sequentially (`100 ms` spacing) to avoid ultrasonic cross-talk.

2. **TB6612FNG Current & Thermal Limit:**
   A single `TB6612FNG` driver currently drives two paralleled motors per channel (`Channel A` left pair, `Channel B` right pair). Measure stall current and driver temperature before sustained autonomous floor operation.

3. **Power Distribution:**
   - **Motor Rail (`VM`):** 3S Li-ion pack + BMS (~`11.1 V` nominal, `12.6–12.7 V` charged) directly to `TB6612FNG VM`.
   - **5 V Logic Rail:** 5 V buck converter supplying `TB6612FNG VCC`, HC-SR04 sensors, and display logic.
   - **Pi Compute Rail:** Dedicated USB-C power bank for the Raspberry Pi 5.
   - **Common Ground:** Tie grounds together across Pi, motor driver, ultrasonic modules, and ESP32-S3 UART.

4. **Physical E-Stop / Battery Disconnect:**
   The current wiring diagram includes no dedicated GPIO E-stop input. Always keep an immediately reachable physical motor-battery disconnect inline during any powered motor test.
