# Potential Upstream Pull Requests

Ranked list of bugfixes and reusable improvements in `subpilot` (`thekroko/openpilot`) that are strong candidates for upstream PRs to `sunnypilot/sunnypilot`, `commaai/opendbc`, or `commaai/openpilot`.

Sorted from **most likely to be approved** (tiny, undeniable bugfixes with clear repro/tests and no duplicate upstream PR) to **harder/larger PRs** (still valuable, but require more upstream discussion or hardware validation). LoC estimates reflect the **minimal, upstream-clean diff** (excluding personal/fork-only code).

> [!IMPORTANT]
> **Upstream `sunnypilot/sunnypilot` PR & AI Policy (`docs/AI_POLICY.md` / `docs/CONTRIBUTING.md`):**
> - Target the **`master`** branch (never `staging`).
> - **Disclose AI assistance** with an `Assisted-by:` trailer in commit messages.
> - **Write the PR description in your own words** explaining *why* (not LLM boilerplate — e.g. PR #1885 was closed for obvious LLM generation).
> - **Attach verifiable evidence for driving fixes:** full comma connect route with **dongle ID** + uploaded logs + segment numbers (a route hash alone is rejected). No AI-generated diagrams/media.

---

## Ranked PR Candidates

| # | Fix / PR Candidate | Target Repo | Likelihood | Minimal LoC (Prod / Tests) | Primary Files | Status |
|---:|---|---|---|---:|---|---|
| 1 | **MADS Panda lateral re-arm after heartbeat mismatch while ACC is engaged (`#2170`)** — re-arms `controls_allowed_lateral` in `mads.h` when MADS heartbeat returns mid-ACC with no CAN edge (complements `opendbc#605`) | `sunnypilot/opendbc` | **Very High (~90%)** | ~7 / ~70 | `opendbc/safety/sunnypilot/mads.h`, `opendbc/safety/tests/mads_common.py` | **PR branch ready (`fix/mads-heartbeat-rearm-while-acc-engaged`); `subaru.h` covered by `opendbc#605`** |
| 2 | **Guard `DesireHelper.prev_one_blinker` across `steerFaultTemporary`** — stops steering recovery after a brief EPS fault from falsely triggering a lane change | `commaai/openpilot` & `sunnypilot/sunnypilot` | **High (~85%)** | ~2 / ~15 | `openpilot/selfdrive/controls/lib/desire_helper.py` | **Ready (no open PR)** |
| 3 | **Subaru Global Gen 1 `ES_Distance.Signal2 = 1` + `pcm_cancel_cmd` bit hygiene** — prevents `Cruise Fault` / throttle word wrap under openpilot longitudinal | `commaai/opendbc` | **High (~80%)** | ~15 / ~20 | `opendbc/car/subaru/subarucan.py`, `opendbc/safety/modes/subaru.h` | **Ready** |
| 4 | **Subaru Global paddle-shift gears `1–8` → `GearShifter.manumatic`** — prevents `Gear not D` disengagements during mountain engine braking while keeping DM active | `commaai/opendbc` + `commaai/openpilot` | **High (~80%)** | ~18 / ~25 | `opendbc/car/subaru/carstate.py`, `openpilot/selfdrive/monitoring/policy.py` | **Ready** |
| 5 | **`SCC-Map` 3-point median OSM kink filter + active-gated apex-hold hysteresis** — rejects single-vertex OSM slowdown spikes and stops mid-curve throttle surging *(submit without personal speed scaling)* | `sunnypilot/sunnypilot` | **High (~75–80%)** | ~35 / ~45 | `openpilot/sunnypilot/selfdrive/controls/lib/smart_cruise_control/map_controller.py`, `tests/test_map_controller.py` | **Ready (no open PR)** |
| 6 | **Onroad calibration reset without cycling `card`/`pandad`** — restarts only `calibrationd`/`locationd`/`torqued`/`paramsd`/`lagd` so Subaru EPS doesn't hit its ~270 ms `ES_LKAS` watchdog timeout | `sunnypilot/sunnypilot` / `commaai/openpilot` | **Medium-High (~70%)** | ~30 / ~10 | `openpilot/system/manager/manager.py`, `openpilot/selfdrive/ui/layouts/settings/device.py` | Needs `Params` key instead of `/var/tmp` sentinel |
| 7 | **Subaru `ES_LKAS_State` HUD & lead-indicator polish** — gate yellow DM LED (`LKAS_Alert_Msg=1`) on audible alerts, suppress spurious Alpha Long EyeSight chimes (`24/25/26`), debounce & Cruise-gate `Car_Follow` (`0x321`/`0x221`) | `commaai/opendbc` / `sunnypilot/opendbc` | **Medium-High (~65–70%)** | ~65 / ~50 | `opendbc/car/subaru/subarucan.py`, `opendbc/car/subaru/carcontroller.py` | Best split into 2 small PRs |
| 8 | **Subaru Global `Cruise_Distance` steering-wheel bars → `LongitudinalPersonality` sync** — maps EyeSight's 1–4 distance bars to Aggressive/Standard/Relaxed under openpilot longitudinal | `commaai/opendbc` + `commaai/openpilot` | **Medium (~60%)** | ~40 / ~25 | `opendbc/car/subaru/carstate.py`, `openpilot/selfdrive/car/card.py`, `openpilot/selfdrive/selfdrived/selfdrived.py` | May prefer `ButtonType.gapAdjustCruise` synthesis |
| 9 | **Torque steering-saturation check speed floor (`5 m/s`)** — aligns torque control's `sat_check_min_speed` with angle control (`5 m/s` vs `10 m/s`) | `sunnypilot/sunnypilot` / `commaai/openpilot` | **Medium (~55%)** | ~1 / ~5 | `openpilot/sunnypilot/selfdrive/controls/lib/latcontrol_torque_v0.py` | Ready (verify no low-speed parking noise) |
| 10 | **2020 Subaru Ascent torque parameters (`override.toml` / `substitute.toml`)** — converged Ascent `latAccelFactor`/`friction` instead of model substitution | `commaai/opendbc` | **Low-Medium (~35%)** | ~2 / 0 | `opendbc/car/torque_data/override.toml`, `substitute.toml` | Needs multi-car fleet data for `commaai/opendbc` |
| 11 | **Subaru Global Gen 1 Alpha Longitudinal + atomic Panda AEB passthrough & Bus 2 echo (`0x13c`, `0x40`)** — keeps factory EyeSight PCB/AEB live and fault-free under openpilot longitudinal | `sunnypilot/opendbc` → `commaai/opendbc` | **Low-Medium (~30–40%)** | ~850 / ~1,400 | `opendbc/safety/modes/subaru.h`, `opendbc/car/subaru/{carcontroller,carstate,subarucan,values}.py`, `tests/` | Large Panda safety diff; pitch to `sunnypilot` first |
| — | **`SpeedLimitResolver` clock-domain bug (`time.monotonic() - unixTimestampMillis`)** — fixes broken `speedLimitAhead` early deceleration (`FIXME-SP`) | `sunnypilot/sunnypilot` | *Duplicate* | ~25 / ~25 | `openpilot/sunnypilot/selfdrive/controls/lib/speed_limit/speed_limit_resolver.py` | **Already open upstream: PR #2079 & PR #2086** |
| — | **`sunnylinkd` `ParamsVersion` type bug (`str` vs `int`)** — `ParamsVersion` is `ParamKeyType.INT`, so writing `str(...)` silently threw `TypeError` | `sunnypilot/sunnypilot` | *Duplicate* | ~2 / ~5 | `openpilot/sunnypilot/sunnylink/athena/sunnylinkd.py` | **Already covered upstream: PR #1867** |
| — | **`controlsd` ignoring `LagdToggle` (`self.lat_delay`) on torque lateral control** — `Live Learning Steer Delay` toggle was a silent no-op | `sunnypilot/sunnypilot` | *Duplicate* | ~2 / ~10 | `openpilot/selfdrive/controls/controlsd.py` | **Already open upstream: PR #2207** |

---

## PR Preparation Notes

1. **`SpeedLimitResolver` clock-domain fix (#1):** Directly resolves an explicit upstream `# FIXME-SP: this is not working as expected` comment. Subtracting Unix epoch seconds (`~1.7e9`) from monotonic uptime (`~10^3`) made `distance_since_fix` negative by billions of meters. Keep the upstream PR focused on `_get_map_data_age()` + `distance_since_fix` (exclude our camera sign override hook).
2. **`sunnylinkd` `ParamsVersion` (#2):** 2-line fix (`params.put("ParamsVersion", current + 1, block=True)` instead of `str(...)`). `ParamsVersion` is declared `INT` in `params_keys.h`, so the string write threw `TypeError` inside a bare `except Exception: pass`.
3. **`controlsd` `LagdToggle` (#3):** 2-line fix so `base_lat_delay = self.lat_delay if self.CP.lateralTuning.which() == 'torque' else self.sm["lateralDelay"].lateralDelay`.
4. **Subaru MADS Panda desync (#4):** Reproducible permanent EPS watchdog lockout (`LKAS Fault: Restart the Car` → `Cruise Fault`) after `Gear not D` + mid-ACC MADS re-enable. `subaru.h` previously set `mads_button_press = MADS_BUTTON_PRESSED` on `lkas_hud >= 1` but never cleared it to `MADS_BUTTON_NOT_PRESSED`, while `mads.py` waited `200` ticks (`2.0 s`) to detect mismatch — far past Subaru EPS's `~270 ms` timeout.
5. **`DesireHelper` temporary EPS fault guard (#5):** `self.prev_one_blinker = one_blinker and (lateral_active or carstate.steerFaultTemporary)`. Clean 1-line edge-case safety fix.
6. **Subaru `Signal2 = 1` + `pcm_cancel_cmd` (#6):** Upper 3 bits of the 16-bit throttle word are always `1` on Global Gen 1; pinning `Signal2 = 1` and clearing `Cruise_Brake_Active`/`Cruise_Set`/`Cruise_Resume` on cancel prevents `Cruise Fault` and throttle carry-over.
7. **Subaru `manumatic` paddle-shift gears (#7):** Forward CVT paddle gears `1–8` (`0x89..0xC1` on `0x48`) map cleanly to `GearShifter.manumatic`, matching existing Mazda/Hyundai patterns; adding `GearShifter.manumatic` to `policy.py`'s non-`wrong_gear` tuple ensures Driver Monitoring stays active while engine-braking downhill.
8. **`SCC-Map` median filter + apex hold (#8):** Keep `MAP_CURVE_SPEED_SCALE` at upstream `1.0` in the PR — upstream maintainers strongly prefer separating objective bugfixes (OSM single-vertex kink rejection + active-gated `CURVE_HOLD_MARGIN` apex hold) from personal curve-speed preferences.
9. **Scoped onroad calibration reset (#9):** Replace `/var/tmp/reset_calibration_requested` with a proper memory `Params` key (e.g. `ResetCalibrationRequested`) before opening upstream so it matches openpilot's IPC conventions.
10. **Subaru `ES_LKAS_State` & lead-indicator polish (#10):** Split into two clean PRs: (a) `subarucan.py` yellow DM LED gating (`audible_alert`) + Alpha Long chime suppression (`LKAS_Alert` 24/25/26, ~20 LoC), and (b) `0x321`/`0x221 Car_Follow` Cruise-OFF gating + `0.3 s` ON-debounce / `1.0 s` OFF-hold (~45 LoC).
11. **Subaru `Cruise_Distance` bar sync (#11):** For `commaai/openpilot`, consider emitting `ButtonType.gapAdjustCruise` events or setting personality through `CarInterface` rather than writing `Params` from `card.py`.
12. **Subaru Global Gen 1 Alpha Long + AEB passthrough (#14):** Full technical breakdown lives in [`SUBARU.md`](SUBARU.md). Break out #4, #6, #7, #10, and #11 first to shrink the diff and build reviewer confidence.

---

## Intentionally Excluded (Not PR Candidates)

- **Already upstreamed:** `AlphaLongitudinalEnabled` preservation across off-car/transient starts (`sunnypilot` PR #2241).
- **Personal / fork-specific features & tuning:** `subpilot` branding & sunrise spinner, `telemetryd` + Android Auto companion & auto-onroad hotspot, geofenced `strict_zones`, pure-Python camera sign OCR (`speedsignd`), `nav_assist`, `alpha_long_odometer`, automatic double-yellow `Blendful`, `LIVE_LONG_SWITCH` HUD toggle, `EYESIGHT_BRAKE_GUARD`, `MAX_LATERAL_ACCEL_NO_ROLL = 3.3`, `1.35×` highway `SCC-Map` scaling, `A_CRUISE_MIN` / `A_CRUISE_CURVE_MIN` personal decel tweaks, and Ascent-specific `KP_INTERP` / `ascent_long.py` throttle/RPM/brake maps.
