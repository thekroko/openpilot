# ~~sunny~~subpilot

> [!CAUTION]
> **EXPERIMENTAL SOFTWARE — USE ENTIRELY AT YOUR OWN RISK**
>
> This is an **unofficial, experimental personal fork** containing custom **longitudinal control, CAN proxy/override logic, and custom-compiled Panda safety firmware** developed specifically for a 2020 Subaru Ascent. It has **NOT** been audited, validated, or endorsed by comma.ai, sunnypilot, or Subaru.
>
> **Do not install or run this unless you fully understand the code and accept complete responsibility for vehicle safety.** Always keep your hands on the wheel, eyes on the road, and foot ready to brake at all times. **NO WARRANTY OF ANY KIND IS PROVIDED** — you assume all risk of property damage, injury, or death.

Custom fork of `sunnypilot` (`staging` `v2027.001.000`, openpilot `1.0`) tailored for the **2020 Subaru Ascent (Global Gen 1)** on **Comma 4, Comma 3X, and Comma 3**. Install URL: `installer.comma.ai/thekroko/subpilot`.

**[View actual diff vs. `sunnypilot/staging`](https://github.com/thekroko/openpilot/compare/sunnypilot:staging...subpilot)** · **[Subaru AEB Passthrough & Fault Fixes (`SUBARU.md`)](SUBARU.md)** · **[Potential Upstream PRs (`POTENTIAL_PULL_REQUESTS.md`)](POTENTIAL_PULL_REQUESTS.md)** · **[Android Auto Companion (`android-auto` branch)](https://github.com/thekroko/openpilot/tree/android-auto)** · **[Archived ICBM Notes (`ICBM.md`)](ICBM.md)** *(GitHub's fork banner compares against unbuilt `master`; `subpilot` is based on prebuilt `sunnypilot/staging` snapshots so updates install without on-device compiling).*

### Summary of Features vs. `sunnypilot/staging`
- **Subaru Ascent Alpha Longitudinal + Factory EyeSight AEB** (*Settings → `subpilot` → `long mode` = `Alpha`*):
  - Empirically calibrated speed-compensated throttle, CVT RPM (with highway overdrive floor & continuous zero-accel slope), and piecewise hydraulic brake maps for the 4,500 lb Ascent with factory CAN `G_Sensor` road-grade feedforward (`+0.13 m/s²` GPS-calibrated offset, fallback to device pitch), hysteresis brake lights (`ON ≥ 70` / `OFF < 25`), speed-dependent Panda safety limits (`Cruise_Throttle` 3600–4600–5000 over 5–15–25 m/s, `Brake_Pressure` max 800), lead- & curve-gated E2E passive-drift floor (`30–35 mph` smooth fade-in, deficit-scaled `0.20–0.45 m/s²` cap, `-0.20 → 0.00 m/s²` blend), debounced/Cruise-gated cluster & `ES_Distance` lead-car indicator sync (`0.3 s` ON-debounce / `1.0 s` OFF-hold), and spurious EyeSight disengage/standstill/lead-change beep suppression.
  - Atomic hardware 6-message AEB handoff via Panda `subaru_fwd_hook` (triggered on `AEB_Status`, FCW alerts, or pre-charge braking) preserves zero-latency factory Pre-Collision Braking (and clears `PCB Off` when EyeSight is healthy), plus a configurable **EyeSight Lead-Brake Guard** (*Settings → Driving*) that honors drastic stereo EyeSight ACC lead braking while zeroing openpilot's PID integrator and playing a short chime.
  - Steering-wheel Cruise Distance Up/Down bar sync maps Subaru `ES_DashStatus.Cruise_Distance` directly to openpilot `LongitudinalPersonality` (`1 bar → Aggressive`, `2 bars → Standard`, `3–4 bars → Relaxed`), plus green cluster lane lines, green/white standby icons, standstill `HOLD`, and cluster FCW alerts.
  - Optional gated **On-Road Live Long Switch** (*Settings → `subpilot` → `live long switch`*, offroad toggle) adds a bottom-right driving HUD tap pill switching live between Stock EyeSight `ACC` (green, verbatim Bus 2 passthrough) and `ALPHA` (orange) mid-drive once ACC is disengaged, plus on-device `scc map` / `scc vision` toggles in the `subpilot` submenu (3-point median OSM polyline kink filtering + speed-dependent `1.00×–1.27×` map curve scaling over `27–33.5 mph` raw + `1.5 m/s` apex hold hysteresis, backed by a brisk high-G `SCC-Vision` guardrail entering at `≥ 2.3 m/s²` / regulating at `2.85 m/s²` with `0.7 m/s²` exit accel so normal curves stay brisk while OSM gaps never cause high-G surprises).
- **Subaru Lateral Tuning & Blendful**:
  - Learned 2020 Ascent defaults (`steerRatio = 16.5`, `latAccelFactor = 2.65`, `friction = 0.12`) and wired pure-NumPy `Blendful` into stock `modeld` (Scarab) with automatic enable on single-lane two-way highways with a camera-verified double-yellow center line (NV12 chroma continuity + two-way lane/shoulder geometry, staying off on Interstates, white-line roads, dashed passing zones, and unmarked streets even while the global `Blendful` toggle stays off).
- **Comma 4 (`mici`), Comma 3/3X (`Big UI`), Web Panel & Android Auto Companion**:
  - Dedicated **`subpilot`** settings submenu across **Comma 4 (`mici`)**, **Comma 3 / 3X (`Big UI`)**, and the **`sunnylink` web panel** consolidating all custom longitudinal, curve, speed-limit, strict-zone, telemetry, hotspot, and phone-nav settings in one place.
  - Rebranded on-device title to `subpilot` with a snowy mountain sunrise loading screen, disabled bouncing sunnypilot screensaver, and a home-screen longitudinal mode badge (`⚛ alpha` / `⚛ acc`) plus persistent Alpha Long engaged-miles odometer (`subpilot_stats.json`) on both `mici` and `Big UI`.
  - Driving HUD on both `mici` and `Big UI` with dedicated map speed limit sign toggle, optional pure-Python camera US speed limit sign detector (`camera speed signs`, yellow sign border + `/data/osm_missing_speed_limits.jsonl` OSM logger), locally configured **strict speed zones** (`strict speed zones` reading `/data/strict_speed_zones.json`, red sign border), blue auto-Blendful border on the road-name pill, live `ALPHA`/`ACC` tap pill & `ES` brake-guard badge, plus `mici` lifted curved `TorqueBar`, lead gap meter (`< 1.8 s`), live torque calibration progress ring, and Device settings torque/mount calibration cards.
  - Toggleable 10 Hz WebSocket/HTTP telemetry server (*Settings → `subpilot` → `android auto telemetry`*, `telemetryd` `:8765`, UDP discovery `:8766`) with optional **`auto onroad hotspot`** (automatically brings up the Comma local `Comma-xxxx` AP at `192.168.43.1` with no internet forwarding while onroad so phones auto-connect while keeping 5G/LTE, and brings it down offroad to rejoin home Wi-Fi) streaming passive Subaru Bus 0 CAN (Oil/Coolant/CVT temps, Engine/Trans RPM, TC slip, Gear/CVT ratio, grade), Comma vs. EyeSight throttle/brake, Blendful + lane width/position stats, stock-vs-live torque & camera calibration, backdated (~1.5–2.0 s) driver **Mark Event** logging (`/data/event_marks.jsonl` with HUD toast & chime, triggered via Android Auto button, rapid steering-wheel `Cruise Up → Down → Up → Down`, or double-tapping the center of the onroad Comma 4 screen), and safe live mirror toggles (`Strict Zones`, `SCC-Map`, `SCC-Vision`, `Cam Signs`) to the [`subpilot AA`](https://github.com/thekroko/openpilot/tree/android-auto) Android Auto companion app.
  - Toggleable **Phone Nav Assist** (*Settings → `subpilot` → `phone nav assist`*, enabled by default): receives live Google Maps turn notifications from `subpilot AA` for gentle kinematic pre-turn slowdown in Alpha Long (strictly slowdown-only, `-1.15 m/s²` cap) and `keepLeft`/`keepRight` highway fork bias (`≥ 25 mph`), plus a Google Maps *Share → `subpilot AA`* bridge that sets openpilot's native `NavDestination` (`navd`/`mapsd`).
- **Automated CI & Panda Firmware (H7 & F4)**:
  - GitHub Actions workflow runs Subaru `libsafety` + UBSan safety tests and longitudinal controller tests, and automatically compiles, signs, and commits both `panda_h7.bin.signed` (Comma 4 / 3X) and `panda.bin.signed` (Comma 3).

### Bugfixes vs. Stock `sunnypilot/staging`
- **Subaru MADS ↔ Panda lateral desync (`LKAS Fault` / `Cruise Fault`)**: Fixed Panda `subaru.h` never resetting `mads_button_press` to `NOT_PRESSED`, added `mads.h` mid-ACC lateral re-arm when MADS heartbeat returns with no CAN edge, and reduced `lateral_mismatch_counter` in `mads.py` from `200` (2.0 s) to `18` (180 ms) while preserving flapping-fault detection — eliminates permanent EPS watchdog lockouts after `Gear not D` + mid-ACC MADS re-enable.
- **`controlsd` ignoring `LagdToggle` for torque lateral control**: Fixed `openpilot/selfdrive/controls/controlsd.py` (`base_lat_delay`) so torque-controlled cars honor `self.lat_delay` (`LagdToggle` / `LagdToggleDelay`) instead of unconditionally using `lagd`'s `lateralDelay`.
- **2020 Subaru Ascent low-speed `~1 Hz` steering oscillation**: Damped `< 35 mph` Ascent `KP_INTERP` and raised `FRICTION_THRESHOLD` to `0.30` in `latcontrol_torque.py`, eliminating resonant steering wobble at 25–35 mph.
- **Onroad calibration reset causing Subaru EPS CAN timeout**: Scoped onroad calibration reset to restart only `locationd`/`calibrationd` instead of a full onroad process teardown so `0x122` (`ES_LKAS`) never drops out while the engine is running.
- **Subaru Global Gen 1 EyeSight & Panda safety fixes** *(for Alpha Longitudinal)*:
  - Pinned `ES_Distance.Signal2 = 1` in Python & Panda safety to prevent `Cruise Fault` / `EyeSight Disabled` on Global Gen 1.
  - Echoed `0x138 Brake_Pressure_L_R`, `0x13c Brake_Status` (`ES_Brake` + VDC active flag), and `0x40 Throttle` (masking undefined DBC bits 29–30 in the 4-slot echo ring) to Bus 2 EyeSight so stereo EyeSight stays fault-free during openpilot braking/acceleration.
  - Prevented stale `ES_Brake.AEB_Status` replay on timeout, enforced 250 ms CAN RX freshness in Panda safety, blocked forged `SET`/`RES` buttons in longitudinal mode, isolated Gen 2 safety checks, zeroed `Cruise_EPB` during openpilot longitudinal control, and eliminated highway turbo/RPM oscillation.
- **Torque saturation check, curve decel clamp, paddle-shift gear support & post-fault lane-change guard**: Lowered torque steering-saturation check floor to `5 m/s` (matching angle control), tuned `LongitudinalPlanner` `A_CRUISE_MIN` to `-0.80 m/s²` and `A_CRUISE_CURVE_MIN` to `-0.90 m/s²` (paired with `map_controller.py` `TARGET_ACCEL = -0.85 m/s²` / `TARGET_JERK = -0.5 m/s³` for earlier, smoother curve deceleration), mapped Subaru Global forward paddle-shift/manual gears `1–8` (`0x48`) to drivable `manumatic` (with active driver monitoring) so mountain engine braking no longer triggers `Gear not D` disengagements, and guarded `desire_helper` against spurious lane-change triggers after an EPS fault.
- **UI, Map Lookahead & Param reliability fixes**: Fixed upstream `SpeedLimitResolver` clock-domain bug (`time.monotonic() - unixTimestampMillis`, which broke `speedLimitAhead` early deceleration by ~40 billion meters) and added directional lookahead projection to strict speed zones so speed caps engage smoothly ahead of signs; preserved `AlphaLongitudinalEnabled` across off-car/transient starts (upstream PR #2241); fixed `selfdrived`/`mici` `LongitudinalPersonality` param race on startup, fixed `ParamsVersion` writes to store `int` instead of `str`, guarded `sunnylinkd` offroad param writes while driving, fixed `mici` speed limit sign border padding, and cleared stale speed limit signs when entering unmarked roads.

---

![](https://user-images.githubusercontent.com/47793918/233812617-beab2e71-57b9-479e-8bff-c3931347ca40.png)

## 🌞 What is ~~sunny~~subpilot?
[sunnypilot](https://github.com/sunnyhaibin/sunnypilot) is a fork of comma.ai's openpilot, an open source driver assistance system. sunnypilot offers the user a unique driving experience for over 300+ supported car makes and models with modified behaviors of driving assist engagements. sunnypilot complies with comma.ai's safety rules as accurately as possible.

## 💭 Join our Community Forum
Join the official sunnypilot community forum to stay up to date with all the latest features and be a part of shaping the future of sunnypilot!
* https://community.sunnypilot.ai/

## Documentation
https://docs.sunnypilot.ai/ is your one stop shop for everything from features to installation to FAQ about the sunnypilot

## 🚘 Running on a dedicated device in a car
First, check out this list of items you'll need to [get started](https://community.sunnypilot.ai/t/getting-started-using-sunnypilot-in-your-supported-car/251).

## Installation
Next, refer to the sunnypilot community forum for [installation instructions](https://community.sunnypilot.ai/t/read-before-installing-sunnypilot/254), as well as a complete list of [Recommended Branch Installations](https://community.sunnypilot.ai/t/recommended-branch-installations/235).

## 🎆 Pull Requests
We welcome both pull requests and issues on GitHub. Bug fixes are encouraged.

Pull requests should be against the most current `master` branch.

## 📊 User Data

By default, sunnypilot uploads the driving data to comma servers. You can also access your data through [comma connect](https://connect.comma.ai/).

sunnypilot is open source software. The user is free to disable data collection if they wish to do so.

sunnypilot logs the road-facing camera, CAN, GPS, IMU, magnetometer, thermal sensors, crashes, and operating system logs.
The driver-facing camera and microphone are only logged if you explicitly opt-in in settings.

By using this software, you understand that use of this software or its related services will generate certain types of user data, which may be logged and stored at the sole discretion of comma. By accepting this agreement, you grant an irrevocable, perpetual, worldwide right to comma for the use of this data.

## Licensing

sunnypilot is released under the [MIT License](LICENSE). This repository includes original work as well as significant portions of code derived from [openpilot by comma.ai](https://github.com/commaai/openpilot), which is also released under the MIT license with additional disclaimers.

The original openpilot license notice, including comma.ai’s indemnification and alpha software disclaimer, is reproduced below as required:

> openpilot is released under the MIT license. Some parts of the software are released under other licenses as specified.
>
> Any user of this software shall indemnify and hold harmless Comma.ai, Inc. and its directors, officers, employees, agents, stockholders, affiliates, subcontractors and customers from and against all allegations, claims, actions, suits, demands, damages, liabilities, obligations, losses, settlements, judgments, costs and expenses (including without limitation attorneys’ fees and costs) which arise out of, relate to or result from any use of this software by user.
>
> **THIS IS ALPHA QUALITY SOFTWARE FOR RESEARCH PURPOSES ONLY. THIS IS NOT A PRODUCT.
> YOU ARE RESPONSIBLE FOR COMPLYING WITH LOCAL LAWS AND REGULATIONS.
> NO WARRANTY EXPRESSED OR IMPLIED.**

For full license terms, please see the [`LICENSE`](LICENSE) file.

## 💰 Support sunnypilot
If you find any of the features useful, consider becoming a [sponsor on GitHub](https://github.com/sponsors/sunnyhaibin) to support future feature development and improvements.


By becoming a sponsor, you will gain access to exclusive content, early access to new features, and the opportunity to directly influence the project's development.


<h3>GitHub Sponsor</h3>

<a href="https://github.com/sponsors/sunnyhaibin">
  <img src="https://user-images.githubusercontent.com/47793918/244135584-9800acbd-69fd-4b2b-bec9-e5fa2d85c817.png" alt="Become a Sponsor" width="300" style="max-width: 100%; height: auto;">
</a>
<br>

<h3>PayPal</h3>

<a href="https://paypal.me/sunnyhaibin0850" target="_blank">
<img src="https://www.paypalobjects.com/en_US/i/btn/btn_donateCC_LG.gif" alt="PayPal this" title="PayPal - The safer, easier way to pay online!" border="0" />
</a>
<br></br>

Your continuous love and support are greatly appreciated! Enjoy 🥰

<span>-</span> Jason, Founder of sunnypilot
