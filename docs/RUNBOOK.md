# BB84 QKD Hardware Demo — Setup & Run Book

> **Alice · Bob · Eve — Intercept-Resend Demonstration**
>
> This runbook covers the complete setup, wiring, calibration, and operation of the
> physical BB84 quantum key distribution demo that uses:
> - **Alice** — manual polarizer + laser (no dedicated hardware node)
> - **Bob** — Raspberry Pi + ADS7830 I²C ADC + two BPW34 photodiodes
> - **Eve** — ESP32 + two BPW34 photodiodes (data streamed over BLE)

---

## Table of Contents

1. [Hardware Overview](#1-hardware-overview)
2. [Components & Part List](#2-components--part-list)
3. [Wiring — Bob (Raspberry Pi + ADS7830)](#3-wiring--bob-raspberry-pi--ads7830)
4. [Wiring — Eve (ESP32)](#4-wiring--eve-esp32)
5. [Optical Bench Layout](#5-optical-bench-layout)
6. [Software Prerequisites](#6-software-prerequisites)
7. [Deploying Firmware to Eve's ESP32](#7-deploying-firmware-to-eves-esp32)
8. [Running the Flask Server (Bob's Raspberry Pi)](#8-running-the-flask-server-bobs-raspberry-pi)
9. [Operating the Demo — Step by Step](#9-operating-the-demo--step-by-step)
10. [Threshold Calibration](#10-threshold-calibration)
11. [Hardware / Simulation Fallback Modes](#11-hardware--simulation-fallback-modes)
12. [Protocol Constants Reference](#12-protocol-constants-reference)
13. [API Endpoints Reference](#13-api-endpoints-reference)
14. [Troubleshooting](#14-troubleshooting)
15. [Known Limitations & Future Work](#15-known-limitations--future-work)

---

## 1. Hardware Overview

```
OPTICAL PATH (light only)

  ALICE                  EVE: intercept         EVE: re-send            BOB: measure
  ┌────────────────┐     ┌────────────────┐     ┌────────────────┐      ┌────────────────┐
  │ Laser          │     │ HWP + PBS      │     │ Eve's own      │      │ HWP + PBS      │
  │ + linear       │────►│ PD0 (GPIO34)   │     │ laser          │─────►│ PD0 (CH0)      │
  │   polarizer    │     │ PD1 (GPIO35)   │     │ + polarizer    │      │ PD1 (CH1)      │
  └────────────────┘     └────────────────┘     └────────────────┘      └────────────────┘
  (manual basis)           Alice's beam           new beam, polarizer set by hand
                           (intercepted)          from Eve's reading


DATA PATH (electrical / software)

  EVE's PD0/PD1 ─ analog ─► ┌───────────────┐                    ┌────────────────────────────────┐
                            │ ESP32 (Eve)   │                    │ Raspberry Pi (shared in this   │
                            │ ADC GPIO34/35 │                    │ setup; ideally Eve has her own)│
                            │ BLE notify    │                    ├────────────────────────────────┤
                            │               │ ──── BLE ────────► │ bleak daemon thread            │
                            └───────────────┘                    │   (Eve's readings)             │
                                                                 ├────────────────────────────────┤
  BOB's PD0/PD1 ─ analog ─────────────────────────────── I²C ──► │ ADS7830 via smbus2             │
                                                                 │   (Bob's readings)             │
                                                                 ├────────────────────────────────┤
                                                                 │ Flask :5003 (dashboard + API)  │
                                                                 └────────────────────────────────┘
```

*Eve's readings reach the Pi only over BLE for display and QBER bookkeeping; they never travel to Bob optically. When Eve is OFF, Alice's beam goes directly to Bob's PBS and Eve's station is bypassed.*

*HWP = half-wave plate. Each PBS is fixed in the H/V (+) basis, so Eve and Bob use a HWP in front of the PBS to measure in the diagonal (×) basis — see Section 5.*

**Signal chain per bit:**

| Phase | Eve OFF | Eve ON |
|-------|---------|--------|
| Alice encodes | Sets polarizer to H/V (+) or D/A (×) | Same |
| Eve intercepts | — | Intercepts Alice's full beam; reads PDs via ESP32 BLE; decides bit & basis; re-sends a **new beam** from her own laser through her own polarizer |
| Bob measures | Reads PDs via RPi I²C ADS7830 | Same (Bob sees Eve's re-sent beam, not Alice's) |

The web dashboard runs at `http://<pi-ip>:5003` and drives both hardware channels
through a single-page step-by-step UI.

---

## 2. Components & Part List

### Alice's Station
| Item | Qty | Notes |
|------|-----|-------|
| Visible laser pointer or diode module (≤ 5 mW, 650 nm typical) | 1 | Any collimated single-mode source works |
| Linear polarizer film / sheet | 1 | Mounted in a rotation holder |
| Polarization rotation holder (manual) | 1 | 0 °, 45 °, 90 °, 135 ° marked |

### Bob's Station (Raspberry Pi node)
| Item | Qty | Notes |
|------|-----|-------|
| Raspberry Pi (3B+ / 4 / 5) | 1 | Must have I²C enabled |
| ADS7830 ADC breakout board | 1 | 8-channel, 8-bit, I²C; address 0x4B |
| BPW34 NPN photodiode | 2 | PD0 = CH0 (reflected), PD1 = CH1 (transmitted) |
| Polarising beam splitter (PBS) cube | 1 | Fixed H/V basis; one arm per photodiode |
| Half-wave plate (HWP) in a rotation mount | 1 | Placed in front of the PBS; θ = 0° for + basis, θ = 22.5° for × basis |
| 4.7 mΩ resistors | 2 | Pull-down for each PD |
| Breadboard + jumper wires | 1 | |
| 5 V power supply / Pi USB-C supply | 1 | |

### Eve's Station (ESP32 node)
| Item | Qty | Notes |
|------|-----|-------|
| ESP32 development board (WROOM-32 or WROVER) | 1 | Any board with GPIO34 & GPIO35 |
| BPW34 NPN photodiode | 2 | PD0 = GPIO34 (reflected), PD1 = GPIO35 (transmitted) |
| Polarising beam splitter (PBS) cube | 1 | Same type as Bob's (fixed H/V basis) |
| Half-wave plate (HWP) in a rotation mount | 1 | Placed in front of Eve's PBS; θ = 0° for + basis, θ = 22.5° for × basis |
| 4.7 mΩ resistors | 2 | Pull-down for each PD |
| Breadboard + jumper wires | 1 | |
| USB cable + host PC | 1 | For initial firmware flash |
| Visible laser pointer or diode module (≤ 5 mW, 650 nm typical) | 1 | Eve's own source for the re-sent beam |
| Linear polarizer film / sheet | 1 | For Eve's re-send beam (manual rotation) |

### Shared / Misc
| Item | Qty | Notes |
|------|-----|-------|
| Optical rail or dark cardboard channel | 1 m | Keeps stray light out |
| Black foam / card aperture stops | several | Block stray reflections |
| Multimeter | 1 | For threshold calibration |

---

## 3. Wiring — Bob (Raspberry Pi + ADS7830)

### I²C Enable (Raspberry Pi OS)
```bash
sudo raspi-config
# → Interface Options → I2C → Enable
sudo reboot
```

Verify:
```bash
i2cdetect -y 1
# Should show "4b" in the address grid
```

### ADS7830 Connections

| ADS7830 Pin | Raspberry Pi Pin | Notes |
|-------------|-----------------|-------|
| VDD | 3.3 V (pin 1) | |
| GND | GND (pin 6) | |
| SDA | GPIO2 / SDA1 (pin 3) | |
| SCL | GPIO3 / SCL1 (pin 5) | |
| A0 | GND | Sets I²C address to 0x4B | 
| A1 | GND | |
| CH0 (IN0) | PD0 signal wire | Reflected arm photodiode |
| CH1 (IN1) | PD1 signal wire | Transmitted arm photodiode |

> **Address note:** The code uses `DEVICE_ADDRESS = 0x4B`.
> If your ADS7830 is at a different address (0x48–0x4F depending on A0/A1),
> update the constant at the top of `bb84_steps_hw_eve_qber_app_v2.py`.

### BPW34 Photodiode Circuit (per channel, repeat for CH0 and CH1)

```
  5 V ─────┬──────────── ADS7830 CHx
           │
          PD (BPW34, cathode to 5V, anode to junction)
           │
           ├──────────── ADS7830 CHx  (same junction)
           │
         10 kΩ
           │
          GND
```

Cathode (shorter lead / flat side of BPW34) → 5 V rail  
Anode (longer lead) → junction → 10 kΩ → GND  
ADC input taps the anode junction.

The ADS7830 converts 0–5 V → 0–255 raw.
Code converts: `voltage = (raw / 255) × 5.0 V`

### ADS7830 Command Bytes Used

| Channel | Command Byte |
|---------|-------------|
| CH0 (PD0 reflected) | `0x84` |
| CH1 (PD1 transmitted) | `0xC4` |

---

## 4. Wiring — Eve (ESP32)

### ESP32 ADC Connections

> GPIO34 and GPIO35 are **input-only** pins on ESP32; no pull-up/pull-down is
> available internally — the 10 kΩ external resistor is required.

| ESP32 Pin | Signal | Notes |
|-----------|--------|-------|
| GPIO34 | PD0 (reflected) | ADC1 channel 6 |
| GPIO35 | PD1 (transmitted) | ADC1 channel 7 |
| GND | Common ground | |
| 3.3 V | Photodiode supply | **Do not apply 5 V to ESP32 GPIO** |

### BPW34 Photodiode Circuit (ESP32, per channel)

```
  3.3 V ─────┬──────────── ESP32 GPIO3x
             │
            PD (BPW34, cathode to 3.3V, anode to junction)
             │
             ├──────────── ESP32 GPIO3x  (same junction)
             │
           10 kΩ
             │
            GND
```

The firmware samples at 12-bit resolution (0–4095) and scales:
`voltage = raw × 3.3 / 4095`

### ADC Attenuation
The firmware sets `ATTN_11DB` on both channels, giving a 0–3.9 V input range
(effectively the full 3.3 V rail for this circuit).

### BLE Advertisement
The ESP32 advertises as device name **`BPW34`** — this name is what the Raspberry Pi
scans for. Do not rename the device in the firmware unless you also update
`ESP32_DEVICE_NAME` in the Python server.

The characteristic UUID is `12345678-1234-5678-1234-56789abcdef1`.  
Data packet: `struct.pack("ff", pd0_reflected_V, pd1_transmitted_V)` — 8 bytes, little-endian.

---

## 5. Optical Bench Layout

```
  ALICE
  [Laser] → [Polarizer (manual)] ──► (full beam, intercepted by Eve)
                                                │
  EVE                                           ↓
                                     [Half-wave plate (HWP)]
                                 (θ = 0° for +,  θ = 22.5° for ×)
                                                ↓
                                          [EVE PBS]
                                            /      \
                                       [PD0]      [PD1]
                                    (reflected) (transmitted)
                                      GPIO34      GPIO35
                                         \          /
                                          [ESP32 ADC]
                                                │ BLE notify
                                                ↓
                                  [Raspberry Pi — bleak thread]  (shared Pi in this setup;
                                                │                 ideally Eve has her own)
                                                ↓
                                  Dashboard shows Eve's bit & basis
                                                │
                                   (Eve rotates her polarizer by hand)
                                                ↓
  [Eve's Laser] → [Eve's Polarizer (manual, set to Eve's reading)] ──► new beam to Bob
                                                │
  BOB                                           ↓
                                     [Half-wave plate (HWP)]
                                 (θ = 0° for +,  θ = 22.5° for ×)
                                                ↓
                                          [BOB PBS]
                                            /      \
                                       [PD0]      [PD1]
                                    (reflected) (transmitted)
                                      CH0(I²C)    CH1(I²C)
                                         \          /
                                        [ADS7830 ADC]
                                                │ I²C (smbus2)
                                                ↓
                                  [Raspberry Pi — Flask :5003]  (Bob's readings)
```

In the Eve-OFF case Eve's stage is bypassed and Alice's beam goes straight to Bob's PBS.

**Key alignment notes:**

1. **Collinearity** — Each beam segment (Alice → Eve's PBS, Eve's laser/polarizer → Bob's PBS) must be co-axial with its PBS cube.
   Use an optical rail or a ruled card channel.

2. **PBS orientation** — Rotate the PBS cube so that one of the two transmitted/reflected
   arms corresponds to the H polarization state (bit 0) and the other to V (bit 1).
   Label the arms. The PBS is then **fixed** in the H/V (+) basis and is never rotated
   during the experiment.

   **Measuring in the × (diagonal) basis — half-wave plate (HWP).**
   A PBS can only separate H from V. To measure a diagonal photon (45° / 135°), Eve
   and Bob each place a HWP in front of their PBS. A HWP with its fast axis at angle θ
   rotates the polarization by 2θ, so setting θ = 22.5° turns a diagonal photon into
   a rectilinear one (45° → H, 135° → V), which the PBS can then resolve:

   | Measurement basis | HWP angle θ | Effect on incoming photon | PBS / photodiode result |
   |-------------------|-------------|---------------------------|--------------------------|
   | + (rectilinear) | 0° | No rotation — H/V stay as they are | H → PD0 (bit 0), V → PD1 (bit 1) |
   | × (diagonal) | 22.5° | Rotated by 2θ = 45° — diagonal becomes rectilinear | 45° → H → PD0 (bit 0), 135° → V → PD1 (bit 1) |

   If the measurement basis matches the photon's preparation basis the result is
   deterministic; if not, the light splits ~50/50 between PD0 and PD1 and the bit is random.

3. **Dark environment** — Cover the optical path with a black cardboard tunnel or
   perform the demo in a dimmed room. BPW34 is broadband; ambient fluorescent
   light will raise both PD baselines.

4. **Intercept-resend path** — Alice's entire beam is intercepted by Eve's PBS
   (no beam splitter). Eve reads her photodiodes, then prepares a *new* beam from
   her own laser through her own polarizer, set manually to the bit/basis she
   measured, and aims it at Bob's PBS. Bob never receives Alice's original beam
   when Eve is active.

5. **Polarizer angles (manual)**

   | Basis | Bit 0 | Bit 1 |
   |-------|-------|-------|
   | + (rectilinear) | 0 ° (H) | 90 ° (V) |
   | × (diagonal) | 45 ° | 135 ° |

   Alice's polarizer must be rotated to the correct angle **before** clicking
   "Send Pulse" in the UI for each bit. (Alice *prepares* with a rotating polarizer;
   Eve and Bob *measure* with a HWP + fixed PBS.)

---

## 6. Software Prerequisites

### Raspberry Pi (Bob's host)

```bash
# Python 3.9+ required
python3 --version

# Install dependencies
pip3 install flask smbus2 bleak
```

| Package | Purpose |
|---------|---------|
| `flask` | Web server + API |
| `smbus2` | I²C communication with ADS7830 |
| `bleak` | BLE client — connects to Eve's ESP32 |

Verify I²C library:
```bash
python3 -c "import smbus2; b = smbus2.SMBus(1); print('I2C OK')"
```

Verify bleak:
```bash
python3 -c "import bleak; print(bleak.__version__)"
```

### Host PC for flashing ESP32 (one-time)

```bash
pip install mpremote   # or use Thonny IDE, can also use micropico in vscode using an extension
```

---

## 7. Deploying Firmware to Eve's ESP32

The firmware lives in `esp32_files/main.py`.

### Steps

1. **Flash MicroPython** onto the ESP32 if not already done:
   ```bash
   # Download MicroPython .bin from https://micropython.org/download/esp32/
   esptool.py --port /dev/ttyUSB0 erase_flash
   esptool.py --port /dev/ttyUSB0 write_flash -z 0x1000 esp32-vX.Y.Z.bin
   ```

2. **Copy firmware file:**
   ```bash
   mpremote connect /dev/ttyUSB0 cp esp32_files/main.py :main.py
   ```
   On macOS the port is typically `/dev/tty.usbserial-*`.

3. **Reset the ESP32** (press EN/RST button or power-cycle).

4. **Verify BLE advertisement:**
   Open a serial monitor (`mpremote connect /dev/ttyUSB0 repl`) and confirm output:
   ```
   BLE advertising: BPW34
   Voltage: 0.xxx 0.xxx
   ```
   The two voltage values update every 0.5 s — they should be near 0 V with no light
   hitting the photodiodes.

### Alternative: Flash MicroPython from the Browser

Instead of `esptool.py` (step 1 above), you can flash MicroPython directly from a
Chromium-based browser (Chrome or Edge) using a web tool.

**Before you begin — install the USB-to-serial driver**

Install the Silicon Labs CP210x driver so your computer can see the ESP32 as a serial
port (for example `COM3` on Windows):

| OS | Driver download | Install |
|----|-----------------|---------|
| Windows | [CP210x_Windows_Drivers.zip](https://www.silabs.com/documents/public/software/CP210x_Windows_Drivers.zip) | Extract the archive and run the 64-bit installer (`.exe`, x64). |
| macOS | [Mac_OSX_VCP_Driver.zip](https://www.silabs.com/documents/public/software/Mac_OSX_VCP_Driver.zip) | Extract the archive, open the `.dmg` file, and follow the on-screen instructions. |

**Flashing steps**

1. Go to <https://micropython.org/download/> and find the page for the ESP32 board
   you are using.
2. Download the latest firmware (`.bin`) and save it anywhere on your drive.
3. Open the [Adafruit WebSerial ESPTool](https://adafruit.github.io/Adafruit_WebSerial_ESPTool/)
   and click **Connect**. Select the ESP32's serial port when prompted.
4. In the offset row at the top of the file list (`0x0`), click **Choose a file** and
   select the `.bin` file you downloaded.
5. Click **Program** and wait for the flash to complete.

Once MicroPython is flashed, continue with step 2 (**Copy firmware file**) above.


### What the Firmware Does

- Reads GPIO34 (PD0 reflected) and GPIO35 (PD1 transmitted) at 12-bit resolution.
- Scales to volts: `v = raw × 3.3 / 4095`.
- Packs two 32-bit floats: `struct.pack("ff", v_pd0, v_pd1)`.
- Sends a BLE GATT notification on characteristic `12345678-1234-5678-1234-56789abcdef1`
  every 500 ms.
- Advertises under device name **`BPW34`** and re-advertises automatically on disconnect.

---

## 8. Running the Flask Server (Bob's Raspberry Pi)

```bash
cd bob_eve_separate_hw_evemeas
python3 bb84_steps_hw_eve_qber_app_v2.py
```

### Expected Startup Output

**Full hardware (both Bob I²C and Eve BLE connected):**
```
[BLE] Connected to ESP32 'BPW34' — streaming Eve PD voltages
[bb84] Bob: HARDWARE (I2C/ADS7830)
[bb84] Eve: HARDWARE (BLE/ESP32)
 * Running on http://0.0.0.0:5003
```

**Bob hardware only (Eve BLE not found within 10 s timeout):**
```
[BLE] 'BPW34' not found — Eve running in simulation mode
[bb84] Bob: HARDWARE (I2C/ADS7830)
[bb84] Eve: SIMULATION (connecting…)
 * Running on http://0.0.0.0:5003
```

**Simulation only (no I²C, no BLE):**
```
[BLE] bleak not installed — Eve running in simulation mode
[bb84] Bob: SIMULATION
[bb84] Eve: SIMULATION (connecting…)
 * Running on http://0.0.0.0:5003
```

### Accessing the Dashboard

Open a browser on any device on the same network:
```
http://<raspberry-pi-ip>:5003
```

The top bar of the dashboard shows the live hardware mode:
- **Bob: HARDWARE (I2C/ADS7830)** or **SIMULATION**
- **Eve: HARDWARE (BLE/ESP32)** or **SIMULATION**

---

## 9. Operating the Demo — Step by Step

The protocol runs as a **7-step wizard** driven by the web dashboard.
The steps must be executed in order; the API enforces sequencing.

### Step 1 — Alice Generates Random Bits
- Click **Step 1** in the UI.
- The server generates 8 random bits for Alice: `[0,1,0,1,…]`.
- **Action:** Alice sees her bit string displayed. No hardware action yet.

### Step 2 — Alice Chooses Bases
- Click **Step 2**.
- Server assigns a random basis (`+` or `×`) to each bit.
- **Action:** Alice notes which angle to set her polarizer for each pulse
  (see the basis/angle table in Section 5).

### Step 3 — Bob Chooses Bases
- Click **Step 3**.
- Server assigns Bob's random measurement bases independently.
- **Action:** Bob notes his basis sequence — he will set his half-wave plate
  (θ = 0° for `+`, θ = 22.5° for `×`) accordingly for each pulse. His PBS stays fixed.

> ℹ️ In the current hardware version **neither Alice's polarizer nor Bob's and Eve's
> half-wave plates rotate automatically**. The operator must physically rotate each
> one to the correct angle before each pulse. Automatic servo-driven rotation is
> planned as a future enhancement (see Section 15).

### Step 4 — Optical Transmission (8 pulses)

This is the main experimental loop. For each bit index 0–7:

#### Eve OFF path (single button per pulse)
1. Alice sets her polarizer to the angle for bit `i` (basis + value).
2. Bob sets his HWP to his basis for bit `i` (0° for `+`, 22.5° for `×`).
3. Click **Send Pulse** in the UI (calls `POST /api/optical/pulse`).
4. The server reads Bob's ADS7830 (5 averaged samples) and decides Bob's bit.
5. Results appear in the dashboard row for bit `i`.
6. Repeat for all 8 bits.

#### Eve ON path (two buttons per pulse)
Toggle **Eve Active** before starting (or between pulses).

1. Alice sets her polarizer (bit `i`, her basis).
2. Eve sets **her** HWP to a random basis (the server picks Eve's basis randomly —
   Eve must set her HWP to match what the server chose: 0° for `+`, 22.5° for `×`).
3. Click **Eve Intercept** (calls `POST /api/optical/eve_intercept`):
   - Server reads Eve's BLE voltages (5 samples from ESP32 buffer).
   - Eve's bit and basis are recorded and shown in the dashboard.
4. **Eve physically re-orients her re-injection polarizer** to match her
   measured bit in her basis.
5. Bob sets his HWP to his basis for pulse `i`.
6. Click **Bob Measure** (calls `POST /api/optical/bob_measure`):
   - Server reads Bob's ADS7830.
   - Bob's bit is decided and recorded.
7. Repeat for all 8 bits.

**Voltage displays** update live during Step 4:
- `PD0` = reflected arm voltage (bit 0 indicator)
- `PD1` = transmitted arm voltage (bit 1 indicator)

Bit decision rule (same for Bob and Eve):
```
diff = PD1 - PD0
|diff| < THRESH (0.02 V) → random bit  (basis mismatch / ambiguous)
diff > THRESH             → bit = 1    (transmitted arm stronger)
diff < -THRESH            → bit = 0    (reflected arm stronger)
```

### Step 5 — Basis Sifting
- Click **Step 5**.
- Server compares Alice's and Bob's basis lists. Bits where bases differ are
  discarded. Retained positions form the **sifted key**.
- The dashboard shows a table of kept/discarded positions.

### Step 6 — Verification (QBER Calculation)
- Click **Step 6**.
- Server randomly selects ~half the sifted key for public comparison.
- **QBER** (Quantum Bit Error Rate) is computed from real Alice/Bob mismatches:
  ```
  QBER = (errors in sample / sample size) × 100 %
  ```
- When Eve is active and mismatches exist, at least one mismatch is guaranteed
  in the sample for pedagogical visibility.
- Expected QBER:
  - Eve OFF, good alignment: ~0 %
  - Eve ON (intercept-resend): ~25 %

### Step 7 — Key Finalisation
- Click **Step 7**.
- If `QBER < 11 %` the key is **accepted** — the revealed verification bits
  are stripped and the remaining sifted bits become the final secret key.
- If `QBER ≥ 11 %` the key is **rejected** — Eve is detected.
- The dashboard shows the final key or a rejection banner.

### Resetting the Protocol
Click **Reset** (calls `POST /api/reset`) at any time to wipe all state and
return to Step 0 for a fresh run.

---

## 10. Threshold Calibration

Both `THRESH` (Bob) and `EVE_THRESH` (Eve) in the code default to `0.02 V`.
This is a differential threshold: `|PD1 - PD0|` must exceed this value for
a deterministic bit decision. Too low → noisy false decisions; too high → all
ambiguous.

### Calibration Procedure

1. With Bob's HWP at **θ = 0°**, shine the laser through a polarizer aligned to
   **0 ° (H, bit 0)** into Bob's PBS.
2. Bob's PBS should route all light to the reflected arm (PD0). Read both voltages:
   ```
   PD0 ≈ 2–4 V, PD1 ≈ 0 V
   diff ≈ −(2–4 V)   ← strongly negative → bit 0
   ```
3. Rotate to **90 ° (V, bit 1)**:
   ```
   PD0 ≈ 0 V, PD1 ≈ 2–4 V
   diff ≈ +(2–4 V)   ← strongly positive → bit 1
   ```
4. Optionally repeat steps 2–3 with the HWP at **θ = 22.5°** and the polarizer at
   45° / 135° (× basis); the readings should match steps 2–3.
   Set `THRESH` to about **10 % of the full differential** measured above.
   If the full differential is 2.5 V, a threshold of 0.25 V is reasonable.
5. Repeat for Eve's circuit using `EVE_THRESH` (3.3 V reference).

You can also monitor raw readings in the server console during Step 4:
```
[Bob HW] CH0: 3.210 V (164) | CH1: 0.041 V (2)
[pulse 0] BOB  pd0(refl)=3.210  pd1(trans)=0.041  diff=-3.169  hw=True
```

---

## 11. Hardware / Simulation Fallback Modes

The server has two independent hardware modes that engage automatically:

| Flag | True when | False (simulation) when |
|------|-----------|------------------------|
| `HW_MODE` | `smbus2` imports and `SMBus(1)` opens | I²C unavailable / no ADS7830 |
| `EVE_HW_MODE` | BLE connects to `BPW34` within 10 s | `bleak` missing or ESP32 not found |

Both can be true, false, or mixed independently. The dashboard header always
shows the live state.

**Simulation behaviour:**
- **Bob simulation:** Voltages are computed from Alice's bit/basis and Bob's basis
  using the quantum-mechanical rule (correct basis → strong signal; wrong basis →
  voltages within threshold forcing a random decision).
- **Eve simulation:** Same logic using Eve's randomly chosen basis vs Alice's.

---

## 12. Protocol Constants Reference

All constants are at the top of `bb84_steps_hw_eve_qber_app_v2.py`:

| Constant | Default | Meaning |
|----------|---------|---------|
| `N_BITS` | `8` | Number of raw bits per round |
| `PD_SAMPLES` | `5` | ADC readings averaged per pulse |
| `PULSE_DELAY` | `0.05 s` | Laser stabilisation / inter-phase pacing |
| `SAMPLE_DELAY` | `0.01 s` | Delay between samples within one average |
| `THRESH` | `0.02 V` | Bob's PD differential threshold |
| `EVE_THRESH` | `0.02 V` | Eve's PD differential threshold |
| `QBER_LIMIT` | `11 %` | QBER above which the key is rejected |
| `DEVICE_ADDRESS` | `0x4B` | ADS7830 I²C address |
| `ESP32_DEVICE_NAME` | `"BPW34"` | BLE advertisement name to scan for |
| `ESP32_CHAR_UUID` | `12345678-…def1` | BLE GATT characteristic UUID |

---

## 13. API Endpoints Reference

Base URL: `http://<pi-ip>:5003`

| Method | Endpoint | Description |
|--------|----------|-------------|
| `GET` | `/` | Dashboard HTML |
| `GET` | `/api/status` | Full protocol state snapshot (JSON) |
| `POST` | `/api/reset` | Reset all state to Step 0 |
| `POST` | `/api/toggle_eve` | Toggle Eve active/inactive |
| `POST` | `/api/step/1` | Alice generates bits |
| `POST` | `/api/step/2` | Alice chooses bases |
| `POST` | `/api/step/3` | Bob chooses bases |
| `POST` | `/api/step/4` | Prepare optical loop (clears pulse buffers) |
| `POST` | `/api/optical/pulse` | Single pulse (Eve OFF only) |
| `POST` | `/api/optical/eve_intercept` | Phase 1: Eve measures (Eve ON) |
| `POST` | `/api/optical/bob_measure` | Phase 2: Bob measures (Eve ON or OFF) |
| `POST` | `/api/step/5` | Basis sifting |
| `POST` | `/api/step/6` | Verification + QBER |
| `POST` | `/api/step/7` | Key finalisation |

Steps must be called in order; out-of-order calls return HTTP 400.
When Eve is ON, `eve_intercept` must be called before `bob_measure` for each pulse.

---

## 14. Troubleshooting

### BLE: ESP32 not found at startup
```
[BLE] 'BPW34' not found — Eve running in simulation mode
```
- Confirm the ESP32 is powered and `main.py` is running (check serial output).
- The scan timeout is 10 s — start the ESP32 **before** the Flask server.
- On Linux/RPi, Bluetooth must be enabled: `sudo systemctl enable --now bluetooth`.
- Check BLE permissions: `sudo python3 ...` or add your user to the `bluetooth` group.
- Verify the device name in firmware matches `ESP32_DEVICE_NAME = "BPW34"`.

### I²C: ADS7830 not detected
```
# i2cdetect -y 1 shows no device at 0x4B
```
- Check SDA/SCL wiring (Pi pins 3 and 5).
- Confirm A0 and A1 pins are tied to GND on the ADS7830.
- Ensure I²C is enabled in `raspi-config`.
- Try `sudo i2cdetect -y 1` — some Pi OS versions require root for initial detect.

### All voltages read ~0 V
- Check that the laser is on and aimed at the PBS.
- Verify photodiode polarity (cathode to supply, anode to ADC input).
- Confirm the 10 kΩ pull-down resistor is in place.
- Use a multimeter to probe the anode junction directly.

### QBER is 0 % even with Eve active
- Eve's re-injection path may not be reaching Bob's PBS. Check optical alignment.
- In **simulation mode** (`EVE_HW_MODE = False`) Eve's bit errors are injected
  mathematically and QBER should still reach ~25 % — if it does not, confirm
  the "Eve active" toggle is ON in the dashboard.

### QBER is high (> 20 %) without Eve
- Optical misalignment between Alice's polarizer and Bob's PBS axes.
- Stray ambient light saturating one photodiode arm.
- PD circuit wiring error (channels swapped).
- Recalibrate THRESH (Section 10).

### BLE drops mid-experiment
The BLE thread runs as a daemon and reconnects automatically on central disconnect.
Eve falls back to using the last buffered `_eve_pd` values. If the thread crashes
entirely, `EVE_HW_MODE` remains `True` but stale values will be read — restart
the server to force a fresh BLE scan.

### Dashboard stuck / API returns 400
Ensure you are calling steps in order (1 → 2 → 3 → 4 → optical loop → 5 → 6 → 7).
Click **Reset** to return to Step 0 and start fresh.

---

## 15. Known Limitations & Future Work

| Limitation | Status | Planned Enhancement |
|-----------|--------|---------------------|
| Alice's polarizer is rotated manually for each bit | Current | Servo-driven rotation mount with step commands from the Flask server |
| Bob's half-wave plate is rotated manually | Current | Same servo automation |
| Eve's half-wave plate and re-injection polarizer are rotated manually | Current | Same servo automation |
| 8-bit fixed key length | Current | Configurable `N_BITS` via UI slider |
| Single-round demo (no privacy amplification) | Current | Add privacy amplification step |
| No authentication of classical channel | Current | Demonstrate authentication tag vulnerability |
| BLE re-connect requires server restart on hard failure | Current | Automatic BLE re-scan loop |

---

*For questions, issues, or contributions please open a GitHub issue or pull request.*
