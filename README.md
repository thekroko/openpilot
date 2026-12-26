# ~~sunny~~subpilot

> [!CAUTION]
> **EXPERIMENTAL SOFTWARE — USE ENTIRELY AT YOUR OWN RISK**
>
> This is an **unofficial, experimental personal fork** containing custom **longitudinal control, CAN proxy/override logic, and custom-compiled Panda safety firmware** developed specifically for a 2020 Subaru Ascent. It has **NOT** been audited, validated, or endorsed by comma.ai, sunnypilot, or Subaru.
>
> **Do not install or run this unless you fully understand the code and accept complete responsibility for vehicle safety.** Always keep your hands on the wheel, eyes on the road, and foot ready to brake at all times. **NO WARRANTY OF ANY KIND IS PROVIDED** — you assume all risk of property damage, injury, or death.

Custom fork of `sunnypilot` (`staging` `v2026.003.000`, openpilot `1.0`) tailored for the **2020 Subaru Ascent (Global Gen 1, Comma 4)**. Install URL: `installer.comma.ai/thekroko/subpilot`.

**[View actual diff vs. `sunnypilot/staging`](https://github.com/thekroko/openpilot/compare/sunnypilot:staging...subpilot)** · **[Subaru AEB Passthrough & Fault Fixes (`SUBARU.md`)](SUBARU.md)** · **[Archived ICBM / Hybrid Stop-Sign Notes (`ICBM.md`)](ICBM.md)** *(GitHub's fork banner compares against unbuilt `master`; `subpilot` is based on prebuilt `sunnypilot/staging` snapshots so updates install without on-device compiling).*

### Summary of Changes vs. `sunnypilot/staging`
- **Subaru Ascent Alpha Longitudinal + Factory EyeSight AEB** (*Settings → Driving → `long mode` = `Alpha`*):
  - Empirically calibrated speed-compensated throttle, CVT RPM (with highway overdrive floor & continuous zero-accel slope), and piecewise hydraulic brake maps for the 4,500 lb Ascent with factory CAN `G_Sensor` road-grade feedforward (`+0.13 m/s²` GPS-calibrated offset, fallback to device pitch), hysteresis brake lights (`ON ≥ 70` / `OFF < 25`), speed-dependent Panda safety limits (`Cruise_Throttle` 3600–5000, `ES_Distance.Signal2=1` pin, `Brake_Pressure` max 800), curve-gated E2E passive-drift floor (`>35 mph` smooth `-0.20 → -0.10 m/s²` blend, disabled in curves), and spurious EyeSight disengage/standstill beep suppression.
  - Camera-bus-only `0x138 Brake_Pressure_L_R`, `0x13c Brake_Status` (`ES_Brake` + VDC active flag), and `0x40 Throttle` echoes (with standstill hold-release tap) keep Bus 2 EyeSight fault-free during openpilot longitudinal braking/acceleration.
  - Atomic hardware 6-message AEB handoff via Panda `subaru_fwd_hook` (triggered on `AEB_Status`, FCW alerts, or pre-charge braking) preserves zero-latency factory Pre-Collision Braking (and clears `PCB Off` when EyeSight is healthy), plus a configurable **EyeSight Lead-Brake Guard** (*Cruise* / *Driving* toggle) that honors drastic stereo EyeSight ACC lead braking while zeroing openpilot's PID integrator.
  - Steering-wheel Cruise Distance Up/Down bar sync maps Subaru `ES_DashStatus.Cruise_Distance` directly to openpilot `LongitudinalPersonality` (`1 bar → Aggressive`, `2 bars → Standard`, `3–4 bars → Relaxed`), plus green cluster lane lines, green/white standby icons, standstill `HOLD`, and cluster FCW alerts.
  - Optional gated **On-Road Live Long Switch** (*Settings → Driving → `live long switch`*, offroad toggle) adds a bottom-right driving HUD tap pill switching live between Stock EyeSight `ACC` (green, verbatim Bus 2 passthrough) and `ALPHA` (orange) mid-drive once ACC is disengaged, plus on-device `scc vision` / `scc map` toggles in Driving settings (tuned to `~2.5 m/s²` curve lateral accel).
- **Subaru Safety, MADS & Calibration Reliability**:
  - Fixed Subaru MADS ↔ Panda lateral state-desync (`LKAS Fault` / `Cruise Fault`) in both Panda `subaru.h` and `mads.py`.
  - Onroad calibration reset restarts only `locationd`/`calibrationd` (avoiding steering CAN watchdog faults while the engine is running).
  - Tuned default Ascent lateral parameters (`steerRatio = 16.5`, `latAccelFactor = 2.65`, `friction = 0.12`), damped low-speed (`<35 mph`) Ascent torque `KP_INTERP` + `FRICTION_THRESHOLD = 0.30` to eliminate `~1 Hz` steering wobble, fixed `controlsd` to honor `LagdToggle` (`self.lat_delay`) for torque control, wired `Blendful` into stock `modeld` (Scarab) with auto-on for U.S. Route 4, lowered torque steering-saturation check to `5 m/s` (matching angle control), and guarded `desire_helper` against post-EPS-fault lane-change triggers.
- **Comma 4 (`mici`) UI**:
  - Rebranded on-device title to `subpilot` with a snowy mountain sunrise loading screen, disabled bouncing sunnypilot screensaver, and a bottom-right home-screen longitudinal mode badge (`⚛ alpha` / `⚛ acc`).
  - Bottom-aligned driving HUD with map speed limit sign (with dedicated display toggle on device & sunnylink), optional pure-Python camera US speed limit sign detector (`camera speed signs` toggle, yellow border on camera-detected signs when missing from map, plus deduplicated `/data/osm_missing_speed_limits.jsonl` OSM logger), centered slowdown-reason / trimmed road-name pill (`Curve ahead` / `New limit` / road name), on-road lead gap meter (`< 1.8 s` amber/red bar + seconds readout), top-right live torque calibration progress ring, Device settings cards for learned torque parameters and mount calibration angles (yaw/pitch/roll), and a 10 Hz WebSocket/HTTP telemetry server (`telemetryd` `:8765`, UDP discovery `:8766`) for the Android Auto companion app (`android-auto` branch).
- **Automated CI & Panda Firmware**:
  - GitHub Actions workflow runs Subaru `libsafety` + UBSan safety tests and longitudinal controller tests, and automatically compiles, signs, and commits `panda_h7.bin.signed`.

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
