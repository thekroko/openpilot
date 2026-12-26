# subpilot Android Auto (`android-auto` branch)

Live **Comma 4** + **2020 Subaru Ascent OBD/CVT** telemetry dashboard for wired **Android Auto** (plus a live phone companion viewer & Demo mode).

Lives on an isolated orphan branch (`android-auto`) of `thekroko/openpilot` so the on-device `subpilot` branch stays minimal.

## What It Displays (3 Tabs)
1. **Comma 4**:
   - Mode badge (`ALPHA` / `ACC` / `ES GUARD`), live speed, cruise/target speed, US Speed Limit sign (with yellow outer border when detected via camera instead of map), active Speed Limiter (`Cruise`, `Lead Car`, `E2E Model`, `SCC-Vision`, `SCC-Map`, `Speed Limit`, `ES Guard`, `Stock ACC`), road name.
   - **Scrolling Graph 1 (30 s)**: Comma 4 (`Bus 128`) vs. Stock EyeSight (`Bus 2`) commanded throttle (`0x221`) and brake pressure (`0x220`) with red shading during EyeSight Brake Guard / AEB.
   - **Scrolling Graph 2 (30 s)**: Raw Model vs. Post-Blendful vs. Actual lateral accel (`m/s²`), cyan correction fill, Blendful trust %, and steer torque / saturation.
2. **Car / CVT** (100% passive Subaru Bus 0 CAN — no OBD dongle needed):
   - Color-coded **Engine Oil Temp**, **CVT Fluid Temp**, and **Coolant Temp** (`°F`).
   - Gear, effective CVT ratio, torque-converter lockup status, Engine/Trans RPM & TC slip, road grade %, pedal %, hydraulic brake bar.
   - **Scrolling Graph (30 s)**: Engine RPM vs. Trans RPM.
3. **Tune**:
   - Live Lateral Torque Calibration (`calPerc %`, `LAF`, `friction`, `offset`), effective `lat_delay`.
   - Lead car radar distance (`m`) & time gap (`s`), Comma 4 CPU temp (`°C`), fan %, and 12V battery voltage.

## How It Connects While Driving
- Uses wired USB Android Auto so your phone's **Wi-Fi Hotspot** stays free.
- Connect the Comma 4 once to your phone's hotspot; `telemetryd` on the Comma 4 broadcasts a UDP discovery beacon on port `8766` (both broadcast and unicast to the `wlan0` hotspot gateway) and streams 10 Hz JSON over WebSocket on `:8765/ws`.
- The app auto-discovers the Comma 4 IP and reconnects automatically. You can also type an IP manually or tap **Demo** in the phone UI to preview all 3 tabs offline.

## Installing Without APK Sideloading (Google Play Internal Testing)
Every push to `android-auto` runs GitHub Actions and outputs both `app-release.aab` and `app-debug.apk`.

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
3. Re-run the **Build Android Auto App** workflow, download `app-release.aab`, upload it to **Play Console → Testing → Internal testing**, add your Google email as a tester, and install directly from Google Play.
