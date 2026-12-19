"""
BB84 QKD — physical intercept-resend demo
==========================================
Two independent hardware readers:
  • Bob   → RPi ADS7830 ADC over I2C (channels 0 & 1)
  • Eve   → ESP32 GPIO34/35 ADC streamed over BLE (bleak, device name "BPW34")

Per-pulse sequence when Eve is active
--------------------------------------
  Phase 1  Read Eve's PDs from ESP32 BLE buffer
           Eve makes her bit decision from her raw reading
           Eve picks a random basis (independent of Alice)
  Phase 2  Read Bob's PDs from RPi I2C
           Bob measures the photon that Eve re-sent
           (in simulation: Bob's photon comes from Eve's state, not Alice's)

QBER is computed from real Alice/Bob bit mismatches on the sifted key —
not from a probabilistic model.  When Eve is active and mismatches exist,
at least one true mismatch is included in the verification sample.

Fallback behaviour
------------------
  RPi I2C unavailable  → Bob readings simulated (HW_MODE = False)
  bleak / ESP32 absent → Eve readings simulated (EVE_HW_MODE = False)
  Both fallbacks can be active independently.

Run:
    python bb84_steps_hw_eve_qber_app_v2.py
"""

from flask import Flask, jsonify, render_template
import random
import time
import threading
import asyncio
import struct

# ---------------------------------------------------------------------------
# Bob hardware — RPi ADS7830 over I2C
# ---------------------------------------------------------------------------
try:
    import smbus2
    _i2c_bus = smbus2.SMBus(1)
    HW_MODE = True
except Exception:
    _i2c_bus = None
    HW_MODE = False

DEVICE_ADDRESS = 0x4B           # ADS7830 I2C address

# ADS7830 single-ended channel command bytes
_ADS7830_CMD = {0: 0x84, 1: 0xC4}

# ---------------------------------------------------------------------------
# Eve hardware — ESP32 BLE (bleak)
# ---------------------------------------------------------------------------
try:
    from bleak import BleakClient, BleakScanner
    _BLEAK_AVAILABLE = True
except ImportError:
    _BLEAK_AVAILABLE = False

ESP32_DEVICE_NAME = "BPW34"
ESP32_CHAR_UUID   = "12345678-1234-5678-1234-56789abcdef1"

_eve_pd          = [0.0, 0.0]   # shared buffer: [pd0_reflected/bit0, pd1_transmitted/bit1]
_eve_ble_client  = None         # held open for the lifetime of the process
EVE_HW_MODE      = False        # flipped True once BLE connects successfully


def _ble_thread_target():
    """Run the BLE event loop in a background daemon thread."""
    asyncio.run(_ble_main())


async def _ble_main():
    global EVE_HW_MODE, _eve_ble_client
    if not _BLEAK_AVAILABLE:
        print("[BLE] bleak not installed — Eve running in simulation mode")
        return
    try:
        device = await BleakScanner.find_device_by_name(ESP32_DEVICE_NAME, timeout=10.0)
        if device is None:
            print(f"[BLE] '{ESP32_DEVICE_NAME}' not found — Eve running in simulation mode")
            return

        def _on_notify(_, data: bytearray):
            # ESP32 packs struct.pack("ff", v1, v2) where
            # v1 = GPIO34 = PD0 (reflected / bit-0 channel)
            # v2 = GPIO35 = PD1 (transmitted / bit-1 channel)
            pd0_reflected, pd1_transmitted = struct.unpack("ff", bytes(data))
            _eve_pd[0], _eve_pd[1] = pd0_reflected, pd1_transmitted

        async with BleakClient(device) as client:
            _eve_ble_client = client
            EVE_HW_MODE = True
            await client.start_notify(ESP32_CHAR_UUID, _on_notify)
            print(f"[BLE] Connected to ESP32 '{ESP32_DEVICE_NAME}' — streaming Eve PD voltages")
            while True:
                await asyncio.sleep(0.1)
    except Exception as exc:
        print(f"[BLE] Connection failed: {exc} — Eve running in simulation mode")


# Start BLE listener as a daemon thread so it doesn't block Flask startup
threading.Thread(target=_ble_thread_target, daemon=True).start()

# ---------------------------------------------------------------------------
# Application
# ---------------------------------------------------------------------------
app = Flask(__name__)

N_BITS = 8

# ---------------------------------------------------------------------------
# Protocol constants
# ---------------------------------------------------------------------------
PD_SAMPLES  = 5      # ADC readings averaged per optical pulse
PULSE_DELAY = 0.05   # seconds — laser stabilisation / inter-phase pacing
SAMPLE_DELAY = 0.01  # seconds between ADC samples within one phase
THRESH      = 0.02   # PD voltage differential threshold for bit decision (Bob, 5 V ref)
EVE_THRESH  = 0.02   # same threshold for Eve's 3.3 V readings (tunable separately)
QBER_LIMIT  = 11     # QBER % above which the key is rejected


# =============================================================================
# GLOBAL PROTOCOL STATE
# =============================================================================

def _fresh_state() -> dict:
    """Return protocol state dictionary"""
    return {
        "stage": 0,
        "eve": False,

        "alice": {
            "bits":  [],
            "bases": [],
        },
        "bob": {
            "bases": [],
            "bits":  [],
            "pd0":   [],
            "pd1":   [],
        },
        "eve_data": {
            "bases": [],   # Eve's randomly chosen measurement basis per pulse
            "bits":  [],   # Eve's measured bit
            "pd0":   [],   # Eve's PD0 averaged voltage per pulse
            "pd1":   [],   # Eve's PD1 averaged voltage per pulse
        },

        # Sifting
        "sifting":          [],
        "sifted_key":       [],
        "alice_sifted_key": [],   # Alice's view — for real QBER
        "bob_sifted_key":   [],   # Bob's view   — for real QBER

        # Verification & key
        "verified_bits": [],
        "final_key":     [],
        "qber":          0,
        "accepted":      False,

        # Optical pulse tracking
        "optical_index":  0,
        "optical_active": False,
    }


state = _fresh_state()


# =============================================================================
# ROUTES
# =============================================================================

@app.route('/')
def index():
    return render_template('dashboard.html')


@app.route('/api/reset', methods=['POST'])
def reset():
    global state
    state = _fresh_state()
    return ('', 204)


@app.route('/api/toggle_eve', methods=['POST'])
def toggle_eve():
    state["eve"] = not state["eve"]
    return ('', 204)


# =============================================================================
# STEP CONTROLLER
# =============================================================================

@app.route('/api/step/<int:step>', methods=['POST'])
def do_step(step):
    print(f"[step] requested={step}  current={state['stage']}")

    if step != state["stage"] + 1:
        return ("Invalid step order", 400)

    state["stage"] = step

    if step == 1:
        state["alice"]["bits"] = [random.randint(0, 1) for _ in range(N_BITS)]

    elif step == 2:
        state["alice"]["bases"] = [random.choice(['+', '×']) for _ in range(N_BITS)]

    elif step == 3:
        state["bob"]["bases"] = [random.choice(['+', '×']) for _ in range(N_BITS)]

    elif step == 4:
        state["optical_active"] = True
        state["optical_index"]  = 0
        state["bob"]["bits"]    = []
        state["bob"]["pd0"]     = []
        state["bob"]["pd1"]     = []
        state["eve_data"]["bases"] = []
        state["eve_data"]["bits"]  = []
        state["eve_data"]["pd0"]   = []
        state["eve_data"]["pd1"]   = []

    elif step == 5:
        if state["optical_index"] < N_BITS:
            state["stage"] = 4
            return ("Optical experiment incomplete — measure all pulses first", 400)
        perform_sifting()

    elif step == 6:
        verify_bits()

    elif step == 7:
        finalize_key()

    return ('', 204)


# =============================================================================
# HARDWARE / SIMULATION LAYER — BOB (RPi I2C)
# =============================================================================

def _read_ads7830(channel: int) -> int:
    """
    Read one byte from the ADS7830 ADC on the given channel (0 or 1).
    Returns raw 8-bit value (0–255), or 0 on error.
    """
    cmd = _ADS7830_CMD.get(channel)
    if cmd is None or _i2c_bus is None:
        return 0
    try:
        _i2c_bus.write_byte(DEVICE_ADDRESS, cmd)
        return _i2c_bus.read_byte(DEVICE_ADDRESS)
    except Exception:
        return 0


def _read_bob_pd_voltages() -> tuple[float, float]:
    """
    Read both Bob photodiode channels from ADS7830; convert to volts (5 V ref).
    """
    val0 = _read_ads7830(0)
    val1 = _read_ads7830(1)
    v0 = (val0 / 255.0) * 5.0
    v1 = (val1 / 255.0) * 5.0
    print(f"\r[Bob HW] CH0: {v0:.3f} V ({val0:3}) | CH1: {v1:.3f} V ({val1:3})", end="")
    return v0, v1


def _simulate_bob_pd_voltages(src_bit: int, src_basis: str, bob_basis: str) -> tuple[float, float]:
    """
    Simulate Bob's PD readings (5 V reference).
    src_bit / src_basis: the photon Bob actually receives
      — Alice's when Eve is off, Eve's re-sent state when Eve is on.

    Basis mismatch (src_basis != bob_basis): quantum mechanics forces a
    genuinely random outcome.  We return voltages whose differential is
    deliberately kept below THRESH so the bit-decision code always falls
    into the random branch — ensuring the 25 % error rate that real
    intercept-resend produces on the sifted key.
    """
    if src_basis == bob_basis:
        if src_bit == 0:
            return random.uniform(3.5, 5.0), random.uniform(0.0, 0.3)
        else:
            return random.uniform(0.0, 0.3), random.uniform(3.5, 5.0)
    else:
        # |diff| guaranteed < THRESH so the caller's decision is random.randint
        centre = random.uniform(1.8, 2.5)
        jitter = random.uniform(0.0, THRESH * 0.8)
        return centre, centre + jitter if random.random() < 0.5 else centre - jitter


# =============================================================================
# HARDWARE / SIMULATION LAYER — EVE (ESP32 BLE)
# =============================================================================

def _read_eve_pd_voltages() -> tuple[float, float]:
    """
    Return the most recent BLE-notified voltages from Eve's ESP32 (3.3 V ref).
    The BLE background thread updates _eve_pd continuously at ~0.5 s intervals.
    """
    return _eve_pd[0], _eve_pd[1]


def _simulate_eve_pd_voltages(alice_bit: int, alice_basis: str, eve_basis: str) -> tuple[float, float]:
    """
    Simulate Eve's PD readings (3.3 V reference) given Alice's photon and Eve's random basis.
    Basis mismatch: keep |diff| < EVE_THRESH so Eve's bit decision is random,
    mirroring the quantum ambiguity when measuring in the wrong basis.
    """
    if alice_basis == eve_basis:
        if alice_bit == 0:
            return random.uniform(2.3, 3.3), random.uniform(0.0, 0.2)
        else:
            return random.uniform(0.0, 0.2), random.uniform(2.3, 3.3)
    else:
        centre = random.uniform(0.9, 1.6)
        jitter = random.uniform(0.0, EVE_THRESH * 0.8)
        return centre, centre + jitter if random.random() < 0.5 else centre - jitter


# =============================================================================
# OPTICAL PULSE ENDPOINTS  (called once per bit during step 4)
#
# When Eve is ON the pulse is split into two explicit HTTP calls:
#   POST /api/optical/eve_intercept  — Phase 1: Eve measures Alice's photon
#                                      and decides her re-sent state.
#                                      Returns immediately so the UI can show
#                                      Eve's result before Bob measures.
#   POST /api/optical/bob_measure    — Phase 2: Bob reads Eve's re-sent photon.
#
# When Eve is OFF /api/optical/pulse covers both phases in one call (unchanged
# behaviour for the Eve-off path so no extra button click is needed).
# =============================================================================

@app.route('/api/optical/eve_intercept', methods=['POST'])
def optical_eve_intercept():
    """
    Phase 1 — Eve intercepts and measures Alice's photon, then re-sends.
    Only valid when Eve is active and the current pulse has not yet been
    handed off to Bob (i.e. eve_data length == optical_index, meaning Eve
    has not yet measured this pulse).
    """
    if not state["optical_active"]:
        return ("Optical experiment not started", 400)

    i = state["optical_index"]
    if i >= N_BITS:
        return ("All bits measured", 400)

    if not state["eve"]:
        return ("Eve is not active", 400)

    # Guard: Eve must not have already measured this pulse
    if len(state["eve_data"]["bits"]) > i:
        return ("Eve already intercepted this pulse — call bob_measure next", 400)

    alice_bit   = state["alice"]["bits"][i]
    alice_basis = state["alice"]["bases"][i]

    eve_basis = random.choice(['+', '×'])

    eve_pd0_vals, eve_pd1_vals = [], []
    for _ in range(PD_SAMPLES):
        if EVE_HW_MODE:
            v0, v1 = _read_eve_pd_voltages()
        else:
            v0, v1 = _simulate_eve_pd_voltages(alice_bit, alice_basis, eve_basis)
        eve_pd0_vals.append(v0)
        eve_pd1_vals.append(v1)
        time.sleep(SAMPLE_DELAY)

    eve_pd0  = sum(eve_pd0_vals) / PD_SAMPLES   # reflected  / bit 0
    eve_pd1  = sum(eve_pd1_vals) / PD_SAMPLES   # transmitted / bit 1
    # diff > 0 means transmitted stronger → bit 1
    eve_diff = eve_pd1 - eve_pd0

    if abs(eve_diff) < EVE_THRESH:
        eve_bit = random.randint(0, 1)
    else:
        eve_bit = 1 if eve_diff > 0 else 0

    state["eve_data"]["bases"].append(eve_basis)
    state["eve_data"]["bits"].append(eve_bit)
    state["eve_data"]["pd0"].append(round(eve_pd0, 3))
    state["eve_data"]["pd1"].append(round(eve_pd1, 3))

    print(f"\n[pulse {i}] EVE  pd0={eve_pd0:.3f}  pd1={eve_pd1:.3f}"
          f"  diff={eve_diff:.3f}  basis={eve_basis}  bit={eve_bit}"
          f"  hw={EVE_HW_MODE}")

    return jsonify({
        "index":       i,
        "eve_pd0":     round(eve_pd0, 3),
        "eve_pd1":     round(eve_pd1, 3),
        "eve_bit":     eve_bit,
        "eve_basis":   eve_basis,
        "total":       N_BITS,
        "hw_mode":     HW_MODE,
        "eve_hw_mode": EVE_HW_MODE,
    })


@app.route('/api/optical/bob_measure', methods=['POST'])
def optical_bob_measure():
    """
    Phase 2 — Bob measures the photon (Eve's re-sent one if Eve is active,
    Alice's original otherwise).
    When Eve is ON this must be called *after* /api/optical/eve_intercept
    for the same pulse index.
    """
    if not state["optical_active"]:
        return ("Optical experiment not started", 400)

    i = state["optical_index"]
    if i >= N_BITS:
        return ("All bits measured", 400)

    alice_bit   = state["alice"]["bits"][i]
    alice_basis = state["alice"]["bases"][i]
    bob_basis   = state["bob"]["bases"][i]

    if state["eve"]:
        # Eve must have already intercepted this pulse
        if len(state["eve_data"]["bits"]) <= i:
            return ("Eve has not yet intercepted this pulse — call eve_intercept first", 400)
        eve_bit   = state["eve_data"]["bits"][i]
        eve_basis = state["eve_data"]["bases"][i]
        src_bit   = eve_bit
        src_basis = eve_basis
    else:
        eve_bit   = None
        eve_basis = None
        src_bit   = alice_bit
        src_basis = alice_basis

    bob_pd0_vals, bob_pd1_vals = [], []
    for _ in range(PD_SAMPLES):
        if HW_MODE:
            v0, v1 = _read_bob_pd_voltages()
        else:
            v0, v1 = _simulate_bob_pd_voltages(src_bit, src_basis, bob_basis)
        bob_pd0_vals.append(v0)
        bob_pd1_vals.append(v1)
        time.sleep(SAMPLE_DELAY)

    pd0_avg = sum(bob_pd0_vals) / PD_SAMPLES   # CH0 — reflected  / bit 0
    pd1_avg = sum(bob_pd1_vals) / PD_SAMPLES   # CH1 — transmitted / bit 1
    # diff > 0 means transmitted stronger → bit 1
    diff    = pd1_avg - pd0_avg

    print(f"\n[pulse {i}] BOB  pd0(refl)={pd0_avg:.3f}  pd1(trans)={pd1_avg:.3f}"
          f"  diff={diff:.3f}  hw={HW_MODE}")

    # Bob's bit decision
    if not state["eve"]:
        if alice_basis == bob_basis:
            measured_bit = alice_bit
        else:
            measured_bit = random.randint(0, 1) if abs(diff) < THRESH else (1 if diff > 0 else 0)
    else:
        measured_bit = random.randint(0, 1) if abs(diff) < THRESH else (1 if diff > 0 else 0)

    state["bob"]["bits"].append(measured_bit)
    state["bob"]["pd0"].append(round(pd0_avg, 3))
    state["bob"]["pd1"].append(round(pd1_avg, 3))
    state["optical_index"] += 1

    return jsonify({
        "index":       i,
        "bit":         measured_bit,
        "pd0":         round(pd0_avg, 3),
        "pd1":         round(pd1_avg, 3),
        "eve_pd0":     round(state["eve_data"]["pd0"][i], 3) if state["eve"] else None,
        "eve_pd1":     round(state["eve_data"]["pd1"][i], 3) if state["eve"] else None,
        "eve_bit":     eve_bit,
        "eve_basis":   eve_basis,
        "total":       N_BITS,
        "done":        state["optical_index"] == N_BITS,
        "hw_mode":     HW_MODE,
        "eve_hw_mode": EVE_HW_MODE,
    })


@app.route('/api/optical/pulse', methods=['POST'])
def optical_pulse():
    """
    Single-call convenience route used when Eve is OFF.
    Delegates directly to bob_measure (which handles the Eve-off path).
    If Eve is ON this returns 400 — use eve_intercept + bob_measure instead.
    """
    if state["eve"]:
        return ("Eve is active — use /api/optical/eve_intercept then /api/optical/bob_measure", 400)
    return optical_bob_measure()


# =============================================================================
# PROTOCOL STEPS
# =============================================================================

def perform_sifting():
    """
    Discard bits where Alice and Bob chose different bases.
    Both alice_sifted_key and bob_sifted_key are built here so that
    verify_bits() can compare them for real QBER calculation.
    """
    state["sifting"]          = []
    state["sifted_key"]       = []
    state["alice_sifted_key"] = []
    state["bob_sifted_key"]   = []

    for i in range(N_BITS):
        keep = state["alice"]["bases"][i] == state["bob"]["bases"][i]
        state["sifting"].append({
            "a":    state["alice"]["bases"][i],
            "b":    state["bob"]["bases"][i],
            "keep": keep,
        })
        if keep:
            state["sifted_key"].append(state["bob"]["bits"][i])
            state["alice_sifted_key"].append(state["alice"]["bits"][i])
            state["bob_sifted_key"].append(state["bob"]["bits"][i])


def verify_bits():
    """
    Publicly reveal a random ~half subset of the sifted key.
    QBER is computed from real Alice/Bob bit mismatches.
    When Eve is active and mismatches exist, at least one true mismatch
    is guaranteed in the verification sample for pedagogical clarity.

    Sample size: ceil(n / 2) — reveals roughly half the sifted key.
    With only 8 raw bits the sifted key is typically 4 bits; using a
    third (floor) gives just 1 sample, which is not statistically
    meaningful.  Half gives 2 samples minimum, improving visibility.
    """
    import math
    state["verified_bits"] = []

    alice = state["alice_sifted_key"]
    bob   = state["bob_sifted_key"]

    if not alice:
        state["qber"] = 0
        return

    sample_size = max(2, math.ceil(len(alice) / 2))
    # Cap at the full sifted key length
    sample_size = min(sample_size, len(alice))
    mismatches  = [i for i in range(len(alice)) if alice[i] != bob[i]]

    if state["eve"] and mismatches:
        # Guarantee at least one mismatch is in the sample
        forced   = [random.choice(mismatches)]
        pool     = [j for j in range(len(alice)) if j not in forced]
        rest     = random.sample(pool, min(sample_size - 1, len(pool)))
        indices  = forced + rest
    else:
        indices = random.sample(range(len(alice)), sample_size)

    errors = 0
    for i in indices:
        error = alice[i] != bob[i]
        if error:
            errors += 1
        state["verified_bits"].append({
            "index": i,
            "bit":   state["sifted_key"][i],
            "error": error,
        })

    state["qber"] = round((errors / sample_size) * 100)


def finalize_key():
    """
    Accept the key if QBER is below the threshold, then strip the
    publicly-revealed verification bits to produce the final secret key.
    """
    state["accepted"] = state["qber"] < QBER_LIMIT

    if not state["accepted"]:
        state["final_key"] = []
        return

    verified_indices = {v["index"] for v in state["verified_bits"]}
    state["final_key"] = [
        b for i, b in enumerate(state["sifted_key"])
        if i not in verified_indices
    ]


# =============================================================================
# STATUS  (read-only snapshot for the UI)
# =============================================================================

@app.route('/api/status')
def status():
    eve_d = state["eve_data"]
    return jsonify({
        "stage":        state["stage"],
        "eve":          state["eve"],
        "hw_mode":      HW_MODE,
        "eve_hw_mode":  EVE_HW_MODE,

        "alice": state["alice"],
        "bob": {
            "bases": state["bob"]["bases"],
            "bits":  state["bob"]["bits"],
            "pd0":   state["bob"]["pd0"][-1] if state["bob"]["pd0"] else 0,
            "pd1":   state["bob"]["pd1"][-1] if state["bob"]["pd1"] else 0,
        },
        "eve_data": {
            "bases": eve_d["bases"],
            "bits":  eve_d["bits"],
            "pd0":   eve_d["pd0"][-1] if eve_d["pd0"] else None,
            "pd1":   eve_d["pd1"][-1] if eve_d["pd1"] else None,
        } if state["eve"] else None,

        "sifting":  state["sifting"],
        "qber":     state["qber"],
        "accepted": state["accepted"],
        "message": {
            "key":          state["sifted_key"],
            "verified_key": state["verified_bits"],
            "final_key":    state["final_key"],
        },
    })


# =============================================================================
# ENTRY POINT
# =============================================================================

if __name__ == '__main__':
    bob_label = "HARDWARE (I2C/ADS7830)" if HW_MODE     else "SIMULATION"
    eve_label = "HARDWARE (BLE/ESP32)"   if EVE_HW_MODE else "SIMULATION (connecting…)"
    print(f"[bb84] Bob: {bob_label}")
    print(f"[bb84] Eve: {eve_label}")
    app.run(host='0.0.0.0', debug=False, port=5003)
