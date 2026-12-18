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

### 1.2 Prevent EyeSight Feedback Faults (`0x13c Brake_Status` & `0x40 Throttle` Bus 2 Echoes)
- **Why this was needed:** EyeSight monitors two Bus 0 feedback signals to verify the car obeyed its ACC commands:
  1. `0x13c Brake_Status.ES_Brake` (bit 58 = `byte[7] bit 2`) from VDC/ABS, and
  2. `0x40 Throttle.Throttle_Cruise` / `Throttle_Combo` from the ECM.
  When openpilot brakes or accelerates differently from EyeSight's background ACC for >0.5 s, EyeSight throws a **`Cruise_Fault` / EyeSight disabled** warning (taking PCB/LDW with it).
- **How it works:**
  - **Panda RX/TX (`opendbc_repo/opendbc/safety/modes/subaru.h`):**
    - Adds `{MSG_SUBARU_Brake_Status, SUBARU_CAM_BUS, ...}` and `{MSG_SUBARU_Throttle, SUBARU_CAM_BUS, ...}` to `SUBARU_LONG_TX_MSGS` with `.check_relay = true, .disable_static_blocking = true`.
    - Buffers the latest 4 Bus 0 `0x13c` and `0x40` frames in timestamped ring buffers (`SUBARU_RX_RING_MAX_AGE_US = 250000U`).
    - On `0x13c`, every Bus 2 TX frame must byte-match a fresh Bus 0 frame on every bit **except checksum, counter, and bit 58 (`0xFBU` mask)** — openpilot can never alter driver brake-pedal state.
    - On `0x40`, every Bus 2 TX frame must byte-match a fresh Bus 0 frame on `Signal1`, `Engine_RPM`, `Neutral`, `Signal3`, and `Off_Accel`; only `Throttle_Cruise` and `Throttle_Combo` are editable for the Ascent's empirically measured ECM echo (`ASCENT_THROTTLE_ECHO_BP/V`), plus an optional low-speed (`< 2 m/s`, `controls_allowed`, driver pedal = 0) 5-count `Throttle_Pedal` tap to release EyeSight's standstill hold when openpilot launches.
  - **During Live AEB:** Panda's `subaru_fwd_hook` stops blocking Bus 0 → Bus 2 for both `0x13c` and `0x40` (and blocks openpilot TX), so EyeSight immediately receives genuine, zero-latency hardware VDC + ECM feedback during AEB.

### 1.3 Atomic 5-Message Hardware AEB Handoff via `subaru_fwd_hook`
- **File:** `opendbc_repo/opendbc/safety/modes/subaru.h` (`subaru_rx_hook`, `subaru_tx_hook`, `subaru_fwd_hook`)
- Inspired by real-world EyeSight AEB logs from `mpurnell1/subaru-long-aeb` (where EyeSight begins pre-charge braking `50–100` counts before `AEB_Status` becomes non-zero, and expects all three longitudinal messages on one coherent counter):
  - `SUBARU_LONG_TX_MSGS` sets `.disable_static_blocking = true` on `0x220 ES_Brake`, `0x221 ES_Distance`, `0x222 ES_Status`, `0x13c Brake_Status`, and `0x40 Throttle`, delegating forwarding to `subaru_fwd_hook`.
  - `subaru_rx_hook` latches `safety.subaru_stock_aeb = true` whenever `stock_brake > 0 && stock_brake >= safety.subaru_brake` and **any** of these AEB/pre-collision triggers is active:
    1. `ES_Brake.AEB_Status != 0`, **or**
    2. Collision warning on `0x322 ES_LKAS_State` (`LKAS_Alert in {1, 2, 5}` or `LKAS_Alert_Msg == 6`), **or**
    3. Camera pre-charge braking while ACC is off (`ES_Brake.Cruise_Brake_Active == 1 && !cruise_engaged_prev`).
  - While `safety.subaru_stock_aeb` is latched:
    - `subaru_fwd_hook` forwards EyeSight's untouched 3-message burst (`0x220`, `0x221`, `0x222`) directly from Bus 2 → Bus 0 **on EyeSight's own counter** with zero Python latency, and forwards genuine Bus 0 `0x13c` + `0x40` directly to Bus 2.
    - `subaru_tx_hook` blocks all openpilot TX on those 5 IDs (while still tracking openpilot's desired `subaru_brake`), preventing any collision or torque dilution.
  - The latch releases cleanly without chatter once the AEB/FCW event clears **and** `stock_brake <= safety.subaru_brake`. Forged `AEB_Status != 0` from openpilot is unconditionally blocked.

### 1.4 Stale Bus 2 RX Guard (`RX_STALE_FRAMES = 25`)
- **Files:** `opendbc_repo/opendbc/car/subaru/carstate.py`, `carcontroller.py`
- `CarState` tracks `_es_distance_age`, `_es_brake_age`, `_brake_status_age`, and `_throttle_age` at 100 Hz against `RX_STALE_FRAMES = 25` (`250 ms`, matching Panda's `SUBARU_RX_RING_MAX_AGE_US`), preventing stale Bus 2/Bus 0 state from driving controller latches or camera echoes on a bus dropout.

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

## 3. Empirical 2020 Subaru Ascent (Global Gen 1) Gas & Brake Characterization

Measured from live **2020 Subaru Ascent (2.4L turbo FA24, ~4,500 lb, CVT, Global Gen 1)** stock EyeSight + Alpha Longitudinal driving logs across `0–78 mph` and verified to **`±0.05 m/s²`** grade-compensated tracking accuracy across >8,000 samples (daylight CT hills & highway).

### 3.1 CAN Signals & Authority Ranges

| Signal | CAN ID (Bus 0) | Observed Stock / Safe Authority | Notes |
|---|---|---|---|
| `ES_Distance.Cruise_Throttle` | `0x221` (20 Hz) | `808` (engine brake), `1818` (zero-accel idle), up to `3550–4900` (Panda cap `3600` ≤ 15 m/s → `5000` ≥ 30 m/s) | Speed-dependent cruise hold climbs sharply with speed (`1818` at rest → `3550` at 73 mph). A Crosstrek `4100` cap under-powers the 4,500 lb Ascent on highway hills. |
| `ES_Status.Cruise_RPM` | `0x222` (20 Hz) | `0` (`RPM_MIN` / off), `600` (`RPM_INACTIVE`), `700–2450` steady cruise, max `3600` | Commands CVT ratio target; carries meaningful torque authority alongside `Cruise_Throttle`. |
| `ES_Brake.Brake_Pressure` | `0x220` (20 Hz) | `0` to `780` (Panda cap `800`), standstill hold `≥ 260` | Strongly nonlinear on the 4,500 lb Ascent: soft bite below ~`300 BP`, steep deceleration above ~`400 BP`. |
| `ES_Status.Cruise_Hold` | `0x222` (20 Hz) | `1` at standstill (`vEgo == 0` while stopping), `0` otherwise | Pairs with `Brake_Pressure ≥ 260` for rock-solid hill standstill hold without creep. |
| `ES_Brake.Cruise_Brake_Lights` / `ES_Status.Brake_Lights` / `ES_DashStatus.Brake_Lights` | `0x220` / `0x222` / `0x321` | `1` when `Brake_Pressure ≥ 70` (or live AEB) | Syncs exterior brake lamps and dash cluster car graphic. |
| `Throttle.Throttle_Cruise` (ECM → EyeSight echo) | `0x40` (100 Hz) | `0..70` mapped from `ES_Distance.Cruise_Throttle` (`808..3900`) | See `ASCENT_THROTTLE_ECHO_BP/V` below; needed on Bus 2 so EyeSight's ECM feedback monitor stays fault-free. |

### 3.2 Calibrated 2020 Ascent Lookup Tables (`values.py` & `hybrid_long.py`)

**Flat-road steady cruise hold (zero net acceleration):**

| Speed `vEgo` | `0 m/s` (0 mph) | `5.0 m/s` (11 mph) | `12.5 m/s` (28 mph) | `16.5 m/s` (37 mph) | `20.0 m/s` (45 mph) | `25.5 m/s` (57 mph) | `32.5 m/s` (73 mph) |
|---|---:|---:|---:|---:|---:|---:|---:|
| **`Cruise_Throttle` (`ASCENT_THROTTLE_CRUISE_V`)** | `1818` | `1980` | `2380` | `2600` | `2860` | `3065` | `3550` |
| **`Cruise_RPM` (`ASCENT_RPM_CRUISE_V`)** | `700` | `1050` | `1180` | `1260` | `1380` | `1785` | `2450` |

**Positive acceleration feedforward (`accel_eff = accel + grade_eff >= 0`):**
- **Throttle gain (`counts per m/s²`):** `ASCENT_THROTTLE_GAIN_BP = [0.0, 15.0, 25.0, 35.0]` m/s → `ASCENT_THROTTLE_GAIN_V = [650, 900, 1250, 1500]`
- **CVT RPM gain:** `ASCENT_RPM_GAIN = 850` RPM per `m/s²` *(calibrated to match stock EyeSight's calm 2.4L turbo FA24 hill-climb curve: `~1,200` flat → `~2,100` at `+1.0 m/s²` → `~2,500` at `+1.5 m/s²`, avoiding NA Crosstrek `3,600 RPM` pegging)*
- **Speed-dependent throttle ceiling (50–100 counts below Panda cap):** `15 m/s → 3550`, `30 m/s → 4900`

**Engine braking → hydraulic brake handoff (`accel_eff < 0`):**
- **Uphill braking protection:** When `accel_grade > 0` and `accel < 0`, uphill grade credit smoothly tapers from `1.0×` at `0.0 m/s²` down to `0.5×` at `-1.0 m/s²` (monotonic & continuous), keeping mild uphill speed trims smooth and preserving crisp uphill stop-sign bite without double-counting full hill gravity on steep climbs (`LongCtrlState.stopping` still uses `0.0×` uphill relief). Downhill grade (`accel_grade < 0`) always applies `1.0×` braking assistance.
- **Engine braking authority (`Cruise_Throttle` ramping `thr_cruise → 808`, `Cruise_RPM` ramping `rpm_cruise → 600`):**
  - At `≤ 5 m/s` (11 mph): only **`-0.05 m/s²`** before torque-converter creep fights deceleration → hydraulic brakes must engage promptly at low speed.
  - At `≥ 15 m/s` (34 mph): **`-0.25 m/s²`** natural engine/aero decel before hydraulic braking is needed.
- **Piecewise hydraulic brake curve (grade-compensated, `~175–190 BP per m/s²` net decel):**
  - `eb_accel` (`-0.05..-0.25 m/s²`) → **`0 BP`**
  - **`-1.5 m/s²`** → **`310 BP`** *(linear `780 BP` over-braked medium stops; piecewise knee at `310 BP` gives crisp stop-sign bite)*
  - **`-3.5 m/s²`** → **`680 BP`** *(calibrated from 3-route 2020 Ascent `Brake_Pressure` vs. `aNet` physics where `580–600 BP` tops out near `-2.95 m/s²`)*
  - **`-4.2 m/s²`** (steep downhill / emergency floor) → **`780 BP`** (`ASCENT_BRAKE_MAX`, safely below Panda's `800` cap)
- **Stopping & standstill hold (`LongCtrlState.stopping`):**
  - Forces `Cruise_Throttle = 808`, `Cruise_RPM = 600`, removes coasting deadzone (`0.0 → 0 BP`, `-1.5 → 310 BP`, `-3.5 → 680 BP`, `-4.2 → 780 BP`).
  - Applies downhill grade feedforward (`min(accel, accel + accel_grade)`) while never letting uphill pitch reduce stopping brake.
  - At `standstill`: enforces `Brake_Pressure ≥ 260` and sets `ES_Status.Cruise_Hold = 1`.

**Bus 2 ECM `0x40 Throttle.Throttle_Cruise` echo curve (`ASCENT_THROTTLE_ECHO_BP/V`):**
- `ES_Distance.Cruise_Throttle`: `[808, 1818, 2000, 2200, 2400, 2600, 2800, 3000, 3200, 3450, 3900]`
- Expected `Throttle_Cruise`: `[0, 0, 3, 14, 21, 26, 31, 37, 43, 52, 70]`

### 3.3 Summary of Additional Ascent Longitudinal & UX Enhancements

| Area | Details | Key Files |
|---|---|---|
| **Speed-Dependent Panda Safety Limits** | `Cruise_Throttle` max `3600` (`≤ 15 m/s`) ramping linearly to `5000` (`≥ 30 m/s`), `min_gas = 808` (engine brake), `inactive_gas = 1818`, `max_brake = 800`, `max_transmission_rpm = 3600`. | `opendbc_repo/opendbc/safety/modes/subaru.h` |
| **Empirically Calibrated Ascent Maps + Pitch Feedforward** | Tables above (`±0.05 m/s²` across >8,000 grade-compensated samples) + filtered road-pitch gravity feedforward (`sin(pitch) * g`, `±1.5 m/s²`, downhill-only during stopping). | `opendbc_repo/opendbc/car/subaru/values.py`, `opendbc_repo/opendbc/sunnypilot/car/subaru/hybrid_long.py`, `opendbc_repo/opendbc/car/subaru/carcontroller.py` |
| **Cluster UX & Beep Polish** | Green cluster lane lines (`LKAS_*_Line_Enable`/`Visible=2`), green/white LKAS & ACC standby icons, standstill `HOLD` (`Cruise_State=1`), cluster car brake-light sync (auto + manual pedal), cluster FCW flash (`LKAS_Alert=2`), spurious beep filters (`26`, standstill `24`), and 1.0 s `Car_Follow` hold. | `opendbc_repo/opendbc/car/subaru/subarucan.py`, `opendbc_repo/opendbc/car/subaru/carcontroller.py` |
| **Hybrid Stop-Sign ICBM (`ICBM+S`)** | Runs verbatim EyeSight ACC + ICBM + AEB normally, temporarily overrides longitudinal for residential stop signs/red lights (`≤ 37 mph`, no lead), then bumplessly blends back to EyeSight with PID integrator reset in `PASSTHROUGH`. | `opendbc_repo/opendbc/sunnypilot/car/subaru/hybrid_long.py` |
| **Gated On-Road Live Mode Switch** | Opt-in offroad toggle (`live long switch`, `SubaruSafetyFlagsSP.LIVE_LONG_SWITCH = 8`) enabling a bottom-right driving HUD pill (`ALPHA` orange / `ICBM` yellow / `ACC` green) to switch mid-drive once ACC is disengaged, with confirmation chime and PID integrator reset. | `opendbc_repo/opendbc/safety/modes/subaru.h`, `opendbc_repo/opendbc/car/subaru/carcontroller.py`, `openpilot/selfdrive/ui/sunnypilot/mici/onroad/hud_renderer.py` |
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
