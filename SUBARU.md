# Subaru Global Gen 1 (2020 Ascent) — Technical Changes & Safety Notes

> [!CAUTION]
> **EXPERIMENTAL SOFTWARE — USE ENTIRELY AT YOUR OWN RISK**
>
> Everything documented here was developed and tested specifically on a **2020 Subaru Ascent (Global Gen 1, Comma 4)**. It includes custom longitudinal control, CAN bus proxying, and custom-signed Panda safety firmware (`panda_h7.bin.signed`). It is **not** audited or endorsed by comma.ai, sunnypilot, or Subaru. Always verify against your vehicle's DBC/CAN behavior and stay ready to intervene.

This document summarizes the **CAN, controller, MADS, and Panda safety changes** in `subpilot` required to:
1. Run **openpilot Alpha Longitudinal** on Subaru Global Gen 1 **while preserving factory EyeSight Pre-Collision Braking (AEB)**, and
2. Eliminate **Subaru `LKAS Fault` / `Cruise Fault` watchdogs** and related CAN safety edge cases across MADS, ICBM, Hybrid, and Alpha Longitudinal modes.

---

## CAN Bus Topology (Subaru Global Gen 1)

| Bus | Role | Key Messages Proxied / Monitored |
|---|---|---|
| **Bus 0 (`SUBARU_MAIN_BUS`)** | Powertrain / EPS / VDC / ECM | `0x40` `Throttle`, `0x119` `Steering_Torque`, `0x122` `ES_LKAS` (TX), `0x13a` `Wheel_Speeds`, `0x13c` `Brake_Status`, `0x220` `ES_Brake` (TX), `0x221` `ES_Distance` (TX), `0x222` `ES_Status` (TX), `0x240` `CruiseControl`, `0x321` `ES_DashStatus` (TX), `0x322` `ES_LKAS_State` (TX), `0x323` `ES_Infotainment` (TX) |
| **Bus 2 (`SUBARU_CAM_BUS`)** | Factory EyeSight Stereo Camera | `0x13c` `Brake_Status` (TX mirror), `0x220` `ES_Brake` (RX), `0x221` `ES_Distance` (RX), `0x222` `ES_Status` (RX), `0x321` `ES_DashStatus` (RX), `0x322` `ES_LKAS_State` (RX), `0x323` `ES_Infotainment` (RX) |

In stock openpilot on Subaru Global Gen 2, longitudinal control disables EyeSight completely via UDS `COMMUNICATION_CONTROL` (`SubaruFlags.DISABLE_EYESIGHT`), which also kills factory Pre-Collision Braking (AEB), FCW, and dash EyeSight features. On **Global Gen 1 (Ascent)**, `subpilot` instead leaves EyeSight powered and running on Bus 2 while Panda intercepts and proxies longitudinal messages between Bus 2 and Bus 0.

---

## 1. Making Factory EyeSight AEB Passthrough Work in Alpha Longitudinal

Preserving live factory EyeSight AEB while openpilot controls throttle and braking requires **six coordinated changes** across Panda C safety and Python `opendbc`:

### 1.1 Keep EyeSight Alive (Do Not Set `DISABLE_EYESIGHT` on Gen 1)
- **File:** `opendbc_repo/opendbc/car/subaru/interface.py` (`L92–L100`)
- `SubaruFlags.DISABLE_EYESIGHT` is restricted strictly to `GLOBAL_GEN2` (`if ret.flags & SubaruFlags.GLOBAL_GEN2 and ret.openpilotLongitudinalControl`). Global Gen 1 keeps EyeSight running normally on Bus 2 with no UDS disable or `TesterPresent` keepalive.

### 1.2 Prevent EyeSight Brake-Feedback Faults (`0x13c Brake_Status.ES_Brake` Bus 2 Mirror)
- **Why this was needed:** EyeSight monitors `0x13c Brake_Status.ES_Brake` (bit 58 = `byte[7] bit 2`) coming from the VDC/ABS module on Bus 0 to confirm the brakes responded to EyeSight's own `ES_Brake` command. When openpilot brakes while EyeSight is not braking (or vice versa), EyeSight sees a mismatch between its own `Cruise_Brake_Active` request and VDC's `ES_Brake` feedback and throws a **`Cruise_Fault` / EyeSight disabled** warning.
- **How it works:**
  - **Panda RX/TX (`opendbc_repo/opendbc/safety/modes/subaru.h` `L62`, `L170–L182`, `L367–L389`):**
    - Adds `{MSG_SUBARU_Brake_Status, SUBARU_CAM_BUS, 8, .check_relay = true}` to `SUBARU_LONG_TX_MSGS` so Panda blocks stock Bus 0 → Bus 2 forwarding of `0x13c` and lets openpilot transmit the mirrored frame to Bus 2.
    - Buffers the latest 4 Bus 0 `0x13c` frames in a timestamped ring buffer (`SUBARU_RX_RING_MAX_AGE_US = 250000U`).
    - In `subaru_tx_hook`, every Bus 2 `0x13c` TX frame must **byte-for-byte match** a fresh (`≤ 250 ms`) Bus 0 `0x13c` frame on all bytes **except checksum, counter, and bit 58 (`0xFBU` mask on byte 7)** — guaranteeing openpilot can never alter driver brake-pedal state or other VDC signals sent to EyeSight.
  - **Controller (`opendbc_repo/opendbc/car/subaru/carcontroller.py` `L170–L173`, `subarucan.py` `L226–L239`):**
    - Transmits `0x13c` to Bus 2 at 50 Hz.
    - **Critical AEB handoff:** During normal openpilot braking, `ES_Brake` mirrors EyeSight's own `ES_Brake.Cruise_Brake_Active` so EyeSight stays fault-free. **The instant live AEB triggers (`stock_aeb_active`), it switches to passing through the genuine Bus 0 VDC `Brake_Status.ES_Brake` bit** so EyeSight's AEB closed-loop monitor sees true hydraulic braking.

### 1.3 Verbatim `0x220 ES_Brake` AEB Passthrough in Panda Safety
- **File:** `opendbc_repo/opendbc/safety/modes/subaru.h` (`L79–L81`, `L130–L139`, `L295–L331`)
- Normally, Panda's `subaru_tx_hook` rejects any `0x220 ES_Brake` frame with `AEB_Status != 0` (`aeb_violation`) or `Brake_Pressure > 800` (`brake_violation`), preventing rogue software from commanding emergency braking.
- To preserve genuine factory AEB without opening a loophole for forged AEB:
  - `subaru_rx_hook` stores the latest 2 Bus 2 EyeSight `0x220` frames with microsecond timestamps (`subaru_es_brake_data`, `subaru_es_brake_ts`).
  - When `tx` contains `AEB_Status != 0`, `subaru_tx_hook` allows it **only if** `stock_brake_passthrough` succeeds: the TX frame must be a **verbatim byte-for-byte match** (bytes `1` high nibble and `2..7`) to a **fresh (`≤ 250 ms`)** Bus 2 EyeSight `0x220` frame that itself had `AEB_Status != 0`.
  - This allows EyeSight's full factory AEB pressure (even above openpilot's `800` brake cap) and `AEB_Status` code to reach Bus 0 VDC untouched, while still blocking any synthesized or stale AEB frame.

### 1.4 Prevent Stale `ES_Brake` AEB Replay on Bus 2 Timeout
- **Commit:** `35f4bb7`
- **Files:** `opendbc_repo/opendbc/car/subaru/carstate.py` (`L13–L14`, `L35`, `L173–L178`), `carcontroller.py` (`L120–L122`, `L180–L182`), `subarucan.py` (`L198–L223`)
- `CarState` tracks `_es_brake_age` at 100 Hz against `RX_STALE_FRAMES = 25` (`250 ms`, matching Panda's `SUBARU_RX_RING_MAX_AGE_US`).
- `create_es_brake(..., allow_stock_aeb=es_brake_fresh)` only forwards EyeSight's `0x220` payload verbatim when `es_brake_fresh` is true and `AEB_Status != 0`. If Bus 2 stops sending `0x220`, Python immediately stops attempting AEB passthrough instead of replaying a stale cached `AEB_Status != 0` frame (which Panda would block after 250 ms).

### 1.5 Never Fight Factory AEB With Openpilot Throttle / Sync Brake Lights
- **File:** `opendbc_repo/opendbc/car/subaru/carcontroller.py` (`L121–L128`, `L176–L186`, `L200–L206`)
- When `stock_aeb_active` is detected on Bus 2 while engaged:
  - Overrides openpilot's throttle/RPM to `THROTTLE_ENGINE_BRAKE` (`808`) and `RPM_INACTIVE` (`0`) so openpilot never pushes gas against AEB.
  - Sets `ES_Distance.Cruise_Brake_Active = 1` and illuminates `ES_Status.Brake_Lights` and `ES_DashStatus.Brake_Lights`.
  - Resets any active EyeSight Lead-Brake Guard latch so control returns cleanly after AEB releases.

### 1.6 Preserve Dash `PCB Off` Status (`0x321 ES_DashStatus`)
- **File:** `opendbc_repo/opendbc/car/subaru/carcontroller.py` (`L201–L206`), `subarucan.py` (`L182`)
- Stock openpilot longitudinal hardcoded `PCB_Off = 1` (since Gen 2 disabled EyeSight). `subpilot` computes:
  ```python
  pcb_off = bool((self.CP.flags & SubaruFlags.DISABLE_EYESIGHT) or CS.out.carFaultedNonCritical or
                 CS.es_dashstatus_msg.get("PCB_Off", 0))
  ```
  so the instrument cluster only shows Pre-Collision Braking OFF if EyeSight is actually disabled, faulted, or turned off by the driver.

### 1.7 Optional Companion: EyeSight Stereo Lead-Brake Guard
- **Commits:** `9c0f9af`, `7afa0a6`, `c0d158e`
- **Files:** `carcontroller.py` (`L21–L24`, `L129–L167`), `openpilot/selfdrive/controls/controlsd.py`, `openpilot/selfdrive/ui/soundd.py`
- Because EyeSight stays alive in Alpha Longitudinal, an optional **EyeSight Lead-Brake Guard** toggle (`SubaruEyeSightBrakeGuard`) monitors live Bus 2 EyeSight stereo ACC braking (`Cruise_Activated && Cruise_Brake_Active && Car_Follow`).
- When EyeSight requests drastic lead-car braking (`Brake_Pressure >= 450`, ~`-2.1 m/s²`), it ramps into EyeSight's brake pressure (`+120` per 20 Hz tick, capped at `ASCENT_BRAKE_MAX = 780`, hysteresis release `< 180`), cuts throttle to engine braking, zeroes openpilot's longitudinal PID integrator (preventing post-brake surge), and plays a short chime via `soundd`.

---

## 2. Fixes for Subaru `LKAS Fault`, `Cruise Fault`, and CAN Safety Edge Cases

### 2.1 MADS ↔ Panda Lateral State Desync (`LKAS Fault` → `Cruise Fault: Restart the Car`)
- **Symptom:** Engaging/disengaging ACC after a `Gear not D` MADS drop (or re-enabling MADS mid-ACC) caused an immediate permanent `LKAS Fault: Restart the Car`, followed ~840 ms later by `Cruise Fault: Restart the car to engage`.
- **Root Cause (two bugs compounding each other):**
  1. **Subaru EPS Watchdog:** EPS monitors `0x122 ES_LKAS` (50 Hz) and permanently latches `steerFaultPermanent` after **~270 ms (~14–15 blocked/missing frames)**, which cascades into EyeSight `0x221 ES_Distance.Cruise_Fault = 1`.
  2. **Panda `mads_button_press` never reset (`subaru.h`):** Upstream `subaru_rx_hook` set `safety.mads_button_press = MADS_BUTTON_PRESSED` when `0x322 ES_LKAS_State` `lkas_hud >= 1`, but **never reset it to `MADS_BUTTON_NOT_PRESSED` when `lkas_hud == 0`**. After a non-button MADS disengage (`Gear not D`), Panda cleared `controls_allowed_lateral` while `mads_button_press` stayed stuck `PRESSED`, so re-enabling MADS while ACC was active failed to produce a rising edge in Panda (masked while ACC held `controls_allowed = true`). The moment ACC disengaged, Panda blocked every `0x122` frame.
  3. **2.0 s MADS mismatch timeout (`mads.py`):** `mads.py` waited `lateral_mismatch_counter >= 200` (**2.0 seconds**) before pausing lateral output — over 7× longer than Subaru's ~270 ms EPS watchdog!
- **Fixes:**
  - `opendbc_repo/opendbc/safety/modes/subaru.h` (`L113–L116`, commit `d6dba71`): Explicitly set `safety.mads_button_press = (lkas_hud >= 1) ? MADS_BUTTON_PRESSED : MADS_BUTTON_NOT_PRESSED`.
  - `openpilot/sunnypilot/mads/mads.py` (`L202`, commits `a252d62`, `2918f22`, `99745ef`): Reduced `lateral_mismatch_counter` threshold from `200` to **`18` (180 ms at 100 Hz)** — safely above the 10 Hz `pandaStates` polling period (100 ms) so normal transitions don't false-trip, yet safely below the ~270 ms Subaru EPS permanent fault timeout. Kept without an `else:` reset so flapping mismatches still trip.

### 2.2 ICBM Immediate `Cruise Fault` on Global Gen 1 (`0x221 ES_Distance` Relay & Button Sync)
- **Symptom:** Turning on ICBM immediately triggered `Cruise Fault` / EyeSight error.
- **Root Cause:**
  1. Panda `subaru.h` lacked an ICBM TX/RX config with `check_relay = true` on `0x221 ES_Distance` (Bus 0) and Bus 2 `0x221` buffering, so openpilot's `0x221` collided with forwarded EyeSight `0x221` frames on Bus 0.
  2. `icbm_enabled` was evaluated before `setup_interfaces()` initialized `CP_SP` (`9fbda1e`).
  3. Manual `RES`/`SET` presses drifted out of sync with ECM set speed because of Subaru's native 1 mph / 5 mph short vs. long press increments and imperial `v_cruise_min` rounding (`f855bca`).
- **Fixes:**
  - `opendbc_repo/opendbc/safety/modes/subaru.h` (`L55–L56`, `L76–L77`, `L118–L128`, `L257–L290`): Added `SUBARU_ICBM_TX_MSGS` (`check_relay = true`), 2-slot 250 ms Bus 2 `0x221` ring buffer, and strict TX verification allowing only verbatim Bus 2 passthrough or valid single-bit `Cruise_Set` / `Cruise_Resume` injection when `controls_allowed` (blocking simultaneous `SET+RES`).
  - `opendbc_repo/opendbc/sunnypilot/car/subaru/icbm.py` + `openpilot/sunnypilot/selfdrive/car/cruise_ext.py`: Dynamic `icbm_enabled` check, pulse controller for Subaru `0x221`, and ECM set-speed sync.

### 2.3 Onroad Calibration Reset Triggering `LKAS Fault`
- **Commit:** `6cc881d`
- **File:** `openpilot/selfdrive/ui/layouts/settings/device.py` / `mici` device layout
- **Root Cause:** Triggering a full onroad process restart while the engine is running pauses `0x122 ES_LKAS` TX for >270 ms → permanent Subaru EPS `LKAS Fault`.
- **Fix:** Resetting calibration while onroad restarts only `locationd` and `calibrationd` without interrupting `card` / `controlsd` CAN output.

### 2.4 Preventing Unsafe Commands & Spurious Faults in Alpha / Hybrid Longitudinal
- **Zeroing `Cruise_EPB` (`4dc0dac`, `c0d158e`):** `create_es_distance()` explicitly zeroes `Cruise_EPB = 0` (alongside `Cruise_Soft_Disable = 0` and `Cruise_Fault = 0`) during openpilot longitudinal control, and Panda enforces `epb_violation = cruise_epb && safety.vehicle_moving` (`subaru.h:234`) so the electric parking brake can never be commanded while moving.
- **Blocking Forged `Cruise_Set` / `Cruise_Resume` in Alpha Long (`2918f22`):** `subaru_tx_hook` (`L243–L254`) forbids openpilot from fabricating `Cruise_Set`/`Cruise_Resume` bits under `valid_long`; they may only be echoed when matching a fresh (`≤ 250 ms`) Bus 2 driver button press.
- **250 ms RX Freshness Everywhere (`2918f22`):** Every Bus 2 / Bus 0 ring buffer (`ES_Distance`, `ES_Brake`, `ES_Status`, `Brake_Status`) enforces `SUBARU_RX_RING_MAX_AGE_US = 250000U` so stale frames can never pass verbatim checks after a bus dropout.
- **Strict Gen 2 Isolation (`2918f22`):** `subaru_init` (`L435–L449`) forces `subaru_longitudinal`, `subaru_icbm`, and `subaru_hybrid_long` off whenever `SUBARU_PARAM_GEN2` is set, preventing Gen 1 Bus 0/2 proxy rules from affecting Gen 2 cars.
- **Non-Critical EyeSight Fault Classification (`carstate.py:80–84`):** When `openpilotLongitudinalControl` is active, Bus 2 `ES_Distance.Cruise_Fault` maps to `carFaultedNonCritical` (and lights `PCB_Off`) rather than hard-disengaging openpilot via `accFaulted`.
- **Standstill Flag Handling (`carstate.py:168`):** Suppresses stock EyeSight `ES_DashStatus.Cruise_State == 3` standstill reporting during Alpha and Hybrid longitudinal modes so openpilot manages standstill hold cleanly via `ES_Status.Cruise_Hold` and `ASCENT_STANDSTILL_MIN_BRAKE`.

---

## 3. Summary of Ascent Longitudinal & UX Calibration

| Area | Details | Key Files |
|---|---|---|
| **Speed-Dependent Panda Safety Limits** | `Cruise_Throttle` max `3600` (`≤ 15 m/s`) ramping linearly to `5000` (`≥ 30 m/s`), `min_gas = 808` (engine brake), `inactive_gas = 1818`, `max_brake = 800` (~`-3.5 m/s²`), `max_transmission_rpm = 3600`. | `opendbc_repo/opendbc/safety/modes/subaru.h` (`L193–L210`) |
| **Empirically Calibrated Ascent Maps** | Speed-compensated throttle/RPM cruise feedforward + piecewise hydraulic brake curve (`[-3.5, -1.5, eb] → [600, 320, 0]`, `ASCENT_BRAKE_MAX = 780`), verified to `±0.05 m/s²` across >8,000 grade-compensated samples. | `opendbc_repo/opendbc/car/subaru/values.py`, `opendbc_repo/opendbc/sunnypilot/car/subaru/hybrid_long.py` |
| **Hybrid Stop-Sign ICBM (`ICBM+S`)** | Runs verbatim EyeSight ACC + ICBM + AEB normally, temporarily overrides longitudinal for residential stop signs/red lights (`≤ 37 mph`, no lead), then bumplessly blends back to EyeSight with PID integrator reset in `PASSTHROUGH`. | `opendbc_repo/opendbc/sunnypilot/car/subaru/hybrid_long.py` |
| **Cruise Distance Bar Sync** | Maps steering-wheel `ES_DashStatus.Cruise_Distance` (`1→Aggressive`, `2→Standard`, `3/4→Relaxed`) directly to `LongitudinalPersonality` in Alpha Long. | `opendbc_repo/opendbc/car/subaru/carstate.py`, `openpilot/selfdrive/car/card.py`, `openpilot/selfdrive/selfdrived/selfdrived.py` |
| **Automated Panda Firmware & Safety CI** | GitHub Actions compiles `libsafety` with UBSan, runs all Subaru safety + controller unit tests, and signs/commits `panda/board/obj/panda_h7.bin.signed`. | `.github/workflows/build_panda.yml` |

---

## 4. Key Files & Test Suites

- **Panda Safety (C):** `opendbc_repo/opendbc/safety/modes/subaru.h`, `subaru_common.h`, `declarations.h`
- **Subaru Car Interface & Controllers:**
  - `opendbc_repo/opendbc/car/subaru/interface.py`
  - `opendbc_repo/opendbc/car/subaru/carstate.py`
  - `opendbc_repo/opendbc/car/subaru/carcontroller.py`
  - `opendbc_repo/opendbc/car/subaru/subarucan.py`
  - `opendbc_repo/opendbc/car/subaru/values.py`
  - `opendbc_repo/opendbc/sunnypilot/car/subaru/icbm.py`
  - `opendbc_repo/opendbc/sunnypilot/car/subaru/hybrid_long.py`
- **MADS Timeout Fix:** `openpilot/sunnypilot/mads/mads.py`
- **Automated Test Suites:**
  - `opendbc_repo/opendbc/safety/tests/test_subaru.py` (Panda C safety: AEB passthrough, stale RX rejection, `0x13c` mirror bitmask, `Cruise_EPB`, MADS button reset, ICBM, Hybrid, Gen 2 isolation)
  - `opendbc_repo/opendbc/car/subaru/tests/test_longitudinal.py` (Ascent maps, AEB passthrough, EyeSight Lead-Brake Guard, Cruise Distance bar sync)
  - `opendbc_repo/opendbc/car/subaru/tests/test_hybrid_long.py` (Hybrid state machine & bumpless handback)
  - `opendbc_repo/opendbc/car/subaru/tests/test_icbm.py` (Global Gen 1 ICBM pulse controller & ECM sync)
