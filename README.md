# subpilot Android Auto (`android-auto` branch)

Live **Comma 4** + **2020 Subaru Ascent OBD/CVT** telemetry dashboard and navigation bridge for wired **Android Auto** (plus a live phone companion viewer & Demo mode).

Lives on an isolated orphan branch (`android-auto`) of `thekroko/openpilot` so the on-device `subpilot` branch stays minimal.

## What It Displays (6 Swipeable Tabs + Persistent Tab Bar)
- **Global Alerts & Quick Actions:** High-priority pulsing border for **ES Guard**, **Torque Saturation**, **CVT ≥ 210°F**, or **Oil ≥ 230°F**; 1-tap **Mark Event** button (logs current telemetry snapshot to `/data/event_marks.jsonl` on the Comma 4) and 1-tap **Snooze Strict Zone** button (auto-clears on zone exit).
1. **Comma 4**:
   - Mode badge (`ALPHA` / `ACC` / `ES GUARD`), live speed, cruise/target speed, US Speed Limit sign (yellow border for camera-detected overrides, red border when a strict speed zone is active), active Speed Limiter (`Cruise`, `Lead Car`, `E2E Model`, `SCC-Vision`, `SCC-Map`, `Speed Limit`, `Strict Zone`, `Nav Assist`, `ES Guard`, `Stock ACC`), road name.
   - **Throttle & Brake Graph (30 s):** Comma 4 (`Bus 128`) vs. Stock EyeSight (`Bus 2`) commanded throttle (`0x221`) and brake pressure (`0x220`), with background shading by active speed limiter (unshaded for E2E/Manual) and red shading during EyeSight Brake Guard / AEB.
   - **Steering & Lane Graph (30 s):** Raw Model vs. Post-Blendful vs. Actual lateral accel (`m/s²`), cyan Blendful fill, Blendful trust %, steer torque/saturation, scrolling lane-width corridor + violet lane-position trace, and a live right-edge top-down lane mini-gauge (`1.93 m` Ascent footprint).
2. **Speed**:
   - **Speed Graph (30 s):** Live speed vs. target/cruise/limit with limiter-colored background shading.
   - **Longitudinal Accel & Grade Graph (30 s):** `aTarget` vs. `aEgo` (`m/s²`) and live road grade (`%`).
3. **Car / CVT** *(100% passive Subaru Bus 0 CAN — no OBD dongle needed)*:
   - Color-coded **Engine Oil Temp**, **CVT Fluid Temp**, and **Coolant Temp** (`°F`) cards with 16.7-minute thermal trend sparklines.
   - Gear, effective CVT ratio, torque-converter lockup status, Engine/Trans RPM & TC slip, road grade %, pedal %, hydraulic brake bar.
   - **Drivetrain Graphs (30 s):** Engine RPM vs. solid-yellow Trans RPM, plus CVT gear ratio & torque-converter lockup state.
4. **Tune**:
   - Live Lateral Torque Calibration (`calPerc %`, `LAF`, `friction`, `offset`) with deltas vs. stock defaults, effective `lat_delay`, and camera mount calibration angles (yaw/pitch/roll).
   - Live steering tracking metrics, **Trip Summary** (distance, duration, engagement/Blendful stats), Lead car distance (`m`) & time gap (`s`), Comma 4 CPU temp (`°C`), fan %, and 12V battery voltage.
   - **4 Safe Mirror Toggles:** Live remote toggles for `Strict Zones`, `SCC-Map`, `SCC-Vision`, and `Cam Signs`.
5. **Zones**:
   - Live list of locally configured strict speed zones (distance, cap, active status, 1-tap snooze) plus recently detected missing/overridden OSM speed limit signs.
6. **Nav**:
   - Google Maps turn-by-turn notification listener & debug readout feeding `Phone Nav Assist` on the Comma 4, **Google Maps Share → `subpilot AA`** destination bridge (`navd`/`mapsd`), and 2 quick **Home** destination buttons.

## How It Connects While Driving
- **Comma 4 Auto-Onroad AP (`Comma-xxxx`, `192.168.43.1`):** Enable *Settings → Driving → `auto onroad hotspot`* on the Comma 4; it brings up a local no-internet Wi-Fi AP while onroad so your phone auto-connects while keeping 5G/LTE cellular data active (and tears it down offroad to rejoin home Wi-Fi).
- Also supports connecting over your phone's Wi-Fi hotspot (with an in-app hotspot shortcut). `telemetryd` broadcasts UDP discovery on port `8766` and streams 10 Hz JSON over WebSocket on `:8765/ws`.
- The app auto-discovers the Comma 4 IP and reconnects automatically; you can also enter an IP manually or tap **Demo** in the phone UI to preview all tabs offline.

## Installing Without APK Sideloading (Google Play Internal Testing)
Every push to `android-auto` runs GitHub Actions and outputs both `app-release.aab` and `app-debug.apk` (also published to the `aa-latest` release).

To sign `app-release.aab` for **Google Play Console → Internal Testing** (no public Play review, no sideloading, no AA Developer Mode):
1. Generate a one-time upload keystore (keeps future updates seamlessly upgradable):
   ```bash
   keytool -genkeypair -v -keystore subpilot-upload.jks -keyalg RSA -keysize 2048 -validity 10000 -alias subpilot
   base64 -w 0 subpilot-upload.jks
   ```
2. Add 4 repository secrets in GitHub (**Settings → Secrets and variables → Actions**):
   - `AA_KEYSTORE_BASE64` (base64 output from step 1)
   - `AA_KEYSTORE_PASSWORD`
   - `AA_KEY_ALIAS` (`subpilot`)
   - `AA_KEY_PASSWORD`
3. Re-run the **Build Android Auto App** workflow, download `subpilot-aa.aab`, upload it to **Play Console → Testing → Internal testing**, add your Google email as a tester, and install directly from Google Play.
