# Subaru Global Gen 1 — ICBM & Hybrid Stop-Sign (`ICBM+S`) Reference

> [!NOTE]
> **Archived Design Documentation**
>
> Subaru Global Gen 1 **Intelligent Cruise Button Management (`ICBM`)** and **Hybrid Stop-Sign Override (`ICBM+S` / `HYBRID_LONG`)** were developed, road-tested on a **2020 Subaru Ascent (Global Gen 1, Comma 4)**, and later **removed from the active `subpilot` branch** to minimize the diff against `sunnypilot/staging` once **Alpha Longitudinal + Factory EyeSight AEB** and the **Live `ACC ↔ ALPHA` Mode Switch** matured.
>
> The complete, working, CI-verified implementation (including Panda C safety, Python controllers, UI, and unit tests) is preserved in git history at commit **`a18d4f8`**.

---

## 1. Intelligent Cruise Button Management (`ICBM`)

### 1.1 Goal & Architecture
Stock Subaru EyeSight ACC controls throttle and braking natively (preserving factory AEB and EyeSight tuning), but cannot react to openpilot's **Smart Cruise Control (SCC-V / SCC-M)** curve slowdowns or **Speed Limit Assist (SLA)**.

ICBM bridges this by intercepting EyeSight's `0x221 ES_Distance` (20 Hz, Bus 2 → Bus 0) and injecting synthetic steering-wheel **`Cruise_Set` (`-`)** and **`Cruise_Resume` (`+`)** button bits so the Subaru ECM adjusts its native ACC set speed to match openpilot's `LongitudinalPlanSP.vTarget` (`CC_SP.intelligentCruiseButtonManagement`).

### 1.2 Subaru Global Gen 1 CAN & ECM Button Behavior
- **Message:** `0x221 ES_Distance` (20 Hz, Bus 2 RX → Bus 0 TX), `byte[7]` bits `0..2`:
  - `bit 0` (`0x01`): `Cruise_Cancel`
  - `bit 1` (`0x02`): `Cruise_Set` (decrease speed)
  - `bit 2` (`0x04`): `Cruise_Resume` (increase speed)
- **Active Cluster Set Speed Feedback:** `0x241 Cruise_Status.Cruise_Set_Speed` on Bus 0 (fallback `0x321 ES_DashStatus.Cruise_Set_Speed` on Bus 2).
- **Inverted Short/Long Press Semantics (2020 Ascent verified):**
  - **Short tap (`50–100 ms`):** Snaps to the next **`±5 mph` multiple** on release (`snap_up_5(s) = ((s // 5) + 1) * 5`, `snap_down_5(s) = ((s - 1) // 5) * 5`).
  - **Continuous hold (`~750 ms` per step):** Steps by **`±1 mph`** while held.
  - This is the **opposite** of openpilot's default `VCruiseHelper` (`±1` short / `±5` long).

### 1.3 Pulse State Machine (`icbm.py`)
At commit `a18d4f8`, `opendbc_repo/opendbc/sunnypilot/car/subaru/icbm.py` implemented a 20 Hz pulse generator (`PulseState`: `IDLE`, `SHORT_TAP`, `LONG_HOLD`, `COOLDOWN`):

| Parameter | Value | Purpose |
|---|---:|---|
| `SHORT_TAP_FRAMES` | `2` (`100 ms`) | Clean `±5 mph` snap on release |
| `COOLDOWN_FRAMES` | `5` (`250 ms`) | Wait for ECM `0x241` to settle and avoid stuck-switch faults |
| `MAX_LONG_HOLD_FRAMES` | `50` (`2.5 s`) | Cap continuous hold (~3× 1 mph steps) to prevent stuck-switch faults |

Key behaviors:
- **Smart step selection:** From `IDLE`, chooses `SHORT_TAP` (`±5 mph` snap) whenever `snap_up_5(cur) <= target` (or `snap_down_5(cur) >= target`); otherwise enters `LONG_HOLD` (`±1 mph`) until `cur` reaches `target`.
- **Immediate driver yield:** Whenever Bus 2 `ES_Distance` shows any physical driver button (`Cruise_Set`, `Cruise_Resume`, or `Cruise_Cancel`), ICBM immediately resets with a `250 ms` cooldown and passes the driver's frame through unmodified.
- **Dynamic enable property:** Because `card.py` calls `setup_interfaces()` (which clears `CP_SP.pcmCruiseSpeed = False`) *after* `CarController.__init__()`, `icbm_enabled` must be evaluated dynamically as a `@property`.

### 1.4 Driver Physical Button Sync (`cruise.py` & `cruise_ext.py`)
Because `CP_SP.pcmCruiseSpeed = False` decouples openpilot's `v_cruise_kph` from the ECM (so temporary ICBM curve/SLA slowdowns don't overwrite the driver's chosen cruise speed), pressing the physical RES/SET switch on the steering wheel would otherwise cause `VCruiseHelper` (`±1` short) and the Subaru ECM (`±5` short) to disagree and fight each other.

- `VCruiseHelperSP.update_subaru_icbm_driver_sync()` (`openpilot/sunnypilot/selfdrive/car/cruise_ext.py`) tracked physical `accelCruise`/`decelCruise` button holds from `CS.buttonEvents` and synced `self.v_cruise_kph` directly from ECM `CS.cruiseState.speed` during the hold plus a `300 ms` (`30` ticks @ 100 Hz) settle window whenever `CustomAccIncrementsEnabled` was off.
- Also fixed `VCruiseHelperSP.update_v_cruise_min()` to convert imperial `get_minimum_set_speed(is_metric=False)` from mph to kph (`round(min_speed * CV.MPH_TO_KPH, 1)`).

### 1.5 Panda C Safety Rules (`subaru.h` & `subaru_common.h`)
- **Flag:** `SubaruSafetyFlagsSP.ICBM = 2` (`SUBARU_PARAM_SP_ICBM = 2`), mutually exclusive with `SubaruSafetyFlags.LONG` (except when live mode switching was enabled).
- **TX/RX config:** `SUBARU_ICBM_TX_MSGS` (`0x221` on Bus 0 with `check_relay = true`) and `SUBARU_ICBM_RX_CHECKS` (`0x221` on Bus 2 @ 20 Hz).
- **2-Slot Fresh RX Ring (`SUBARU_RX_RING_MAX_AGE_US = 250,000 us`):**
  - `subaru_rx_hook()` buffered the latest 2 Bus 2 `0x221` frames + timestamps.
  - `subaru_tx_hook()` required a fresh (`<= 250 ms`) byte-for-byte match (`passthrough_match`) on `data[1] & 0xF0`, `data[2..6]`, and `data[7] & 0xF8` (preserving EyeSight's `Cruise_Throttle`, `Cruise_Brake_Active`, `Close_Distance`, etc. verbatim):
    - **`unmodified_passthrough`:** Exact match including `data[7] & 0x07` — allowed anytime (engaged or disengaged).
    - **`valid_icbm_btn`:** Allowed **only** when `safety.controls_allowed == true`, `Cruise_Cancel` bit (`0x01`) matches Bus 2, and `Cruise_Set` + `Cruise_Resume` are never asserted simultaneously (`(tx_btns & 0x06U) != 0x06U`).

### 1.6 UI & Interface Plumbing
- `CarInterface._get_params_sp()` set `ret.intelligentCruiseButtonManagementAvailable = True` for Global Gen 1 Subarus.
- `openpilot/sunnypilot/selfdrive/car/interfaces.py` set `CP_SP.pcmCruiseSpeed = False`, `CP_SP.safetyParam |= SubaruSafetyFlagsSP.ICBM`, and auto-defaulted unset `SmartCruiseControlVision`/`SmartCruiseControlMap` to `True`.
- `openpilot/selfdrive/ui/sunnypilot/ui_state.py` exposed `has_icbm` for `SUBARU_ASCENT` and cleared `IntelligentCruiseButtonManagement` whenever Alpha Long was enabled.
- `openpilot/sunnypilot/selfdrive/car/intelligent_cruise_button_management/controller.py` allowed `run()` when `LIVE_LONG_SWITCH` was set.

---

## 2. Hybrid Stop-Sign Override (`ICBM+S` / `HYBRID_LONG`)

### 2.1 Goal & Architecture
`ICBM+S` aimed to combine Stock EyeSight ACC + ICBM on highways and lead-car following (`PASSTHROUGH`) with temporary openpilot longitudinal control (`OVERRIDE`) strictly for **residential stop signs and red lights** where Stock EyeSight does not stop without a lead car, followed by a bumpless ramp (`BLENDING_OUT`) back to EyeSight.

### 2.2 State Machine (`hybrid_long.py` at `a18d4f8`)
Implemented in `SubaruHybridLongController` (`HybridState`: `PASSTHROUGH = 0`, `OVERRIDE = 1`, `BLENDING_OUT = 2`):

| Constant | Value | Purpose |
|---|---:|---|
| `HYBRID_MAX_ENTRY_SPEED_MS` | `16.5 m/s` (`~37 mph`) | Local/residential roads only; never enters on highway |
| `HYBRID_ENTRY_ACCEL` | `-0.55 m/s²` | Below `A_CRUISE_MIN = -0.50` so normal cruise trims never trigger |
| `HYBRID_ENTRY_CONFIRM_TICKS` | `4` (`200 ms` @ 20 Hz) | Debounce before entering `OVERRIDE` |
| `HYBRID_RELEASE_ACCEL` | `-0.15 m/s²` | Acceleration threshold indicating clear launch |
| `HYBRID_RELEASE_CONFIRM_TICKS` | `20` (`1.0 s` @ 20 Hz) | Sustained launch before starting blend back |
| `HYBRID_RELEASE_MIN_SPEED_MS` | `5.0 m/s` (`~11 mph`) | Minimum speed before handback |
| `HYBRID_BLEND_TICKS` | `30` (`1.5 s`) | Linear blend duration (`op → es` throttle/RPM) |
| `HYBRID_BLEND_MAX_TICKS` | `60` (`3.0 s`) | Ceiling waiting for EyeSight throttle unwind |

Transitions & safeguards:
- **Entry (`PASSTHROUGH → OVERRIDE`):** Requires `no_lead` (neither `hudControl.leadVisible` nor EyeSight `ES_Distance.Car_Follow`), `v_ego < 16.5 m/s`, and `(long_state == stopping) or (accel < -0.55 and not es_braking)` held for `200 ms`.
- **PID integrator sync (`controlsd.py`):** `CarController` reported `new_actuators.speed = float(int(self.hybrid_state))` (`0/1/2`); while `car_out_code == 0` (`PASSTHROUGH`), `controlsd.py` kept `self.LoC.reset()` so openpilot's longitudinal PID integrator stayed zeroed and entered `OVERRIDE` cleanly without windup.
- **Gas-override anti-surge:** If the driver tapped the gas pedal during `OVERRIDE`/`BLENDING_OUT` (`not CC.longActive and gasPressed and cruiseState.enabled`), EyeSight's ignored background throttle could be wound up to `4,000+`. Holding neutral Panda-safe idle (`1818 / 0 / 0`) and transitioning to `BLENDING_OUT` prevented a surge on gas release; pressing brake immediately reset to verbatim `PASSTHROUGH`.
- **Factory AEB yield:** Any live EyeSight AEB/FCW/pre-charge immediately reset to `PASSTHROUGH` and yielded hardware forwarding via Panda's 6-message `subaru_fwd_hook`.
- **Camera Bus 2 echoes:** During `OVERRIDE`/`BLENDING_OUT`, mirrored `0x138 Brake_Pressure_L_R`, `0x13c Brake_Status`, and `0x40 Throttle` to Bus 2 matching EyeSight's own expectations (passing genuine Bus 0 frames verbatim during `PASSTHROUGH` or driver brake press).
- **HUD & Settings:** Displayed a top-right `ES` (green) / `OP` (blue) / `OP` (amber) pill in `hud_renderer.py`, an orange `⚛ icbm+s` home badge in `home.py`, and offroad toggles in `driving.py` (`long mode` = `ICBM+S`), `user_defaults.py` (`SubaruHybridStopSign`), and sunnylink (`sunnylinkd.py`, `cruise.yaml`, `settings_ui.json`).

### 2.3 Panda C Safety Rules (`HYBRID_LONG`)
- **Flag:** `SubaruSafetyFlagsSP.HYBRID_LONG = 4` (`SubaruFlagsSP.HYBRID_LONG = 4`), mutually exclusive with `SubaruSafetyFlags.LONG` and `SubaruSafetyFlagsSP.STOP_AND_GO`.
- **TX/RX config:** Reused `SUBARU_LONG_TX_MSGS` (all 6 messages with `.disable_static_blocking = true` for atomic AEB forwarding) + `SUBARU_HYBRID_RX_CHECKS` (`0x138`, `0x220`, `0x221`, `0x222`).
- **Per-message TX checks:** Allowed either openpilot longitudinal bounds (`valid_long`) **or** fresh (`<= 250 ms`) verbatim Bus 2 EyeSight passthrough across `ES_Distance` (with optional `valid_icbm_btn`), `ES_Brake` (`stock_brake_passthrough`), and `ES_Status` (`stock_status_passthrough`).

---

## 3. Complete File Inventory (Archived at `a18d4f8`)

All files below can be inspected or restored directly from commit **`a18d4f8`** (e.g. `git show a18d4f8:<path>`):

| Area | Files at `a18d4f8` |
|---|---|
| **ICBM Controller & Tests** | `opendbc_repo/opendbc/sunnypilot/car/subaru/icbm.py`, `opendbc_repo/opendbc/car/subaru/tests/test_icbm.py` |
| **Hybrid Controller & Tests** | `opendbc_repo/opendbc/sunnypilot/car/subaru/hybrid_long.py`, `opendbc_repo/opendbc/car/subaru/tests/test_hybrid_long.py` |
| **Subaru CAN / Car Interface** | `opendbc_repo/opendbc/car/subaru/{carcontroller.py,carstate.py,interface.py,subarucan.py}`, `opendbc_repo/opendbc/sunnypilot/car/subaru/values_ext.py`, `opendbc_repo/opendbc/sunnypilot/car/interfaces.py` |
| **Panda Safety & Tests** | `opendbc_repo/opendbc/safety/{declarations.h,modes/subaru.h,modes/subaru_common.h,tests/test_subaru.py}` |
| **Openpilot Cruise / Controls** | `openpilot/selfdrive/car/cruise.py`, `openpilot/sunnypilot/selfdrive/car/{cruise_ext.py,interfaces.py,intelligent_cruise_button_management/controller.py}`, `openpilot/selfdrive/controls/controlsd.py` |
| **Mici UI & Sunnylink** | `openpilot/selfdrive/ui/mici/layouts/settings/{driving.py,developer.py}`, `openpilot/selfdrive/ui/sunnypilot/{ui_state.py,mici/layouts/home.py,mici/onroad/hud_renderer.py}`, `openpilot/sunnypilot/system/user_defaults.py`, `openpilot/sunnypilot/sunnylink/{athena/sunnylinkd.py,settings_ui.json,settings_ui_src/pages/cruise.yaml}` |
