package com.thekroko.subpilotaa

import org.json.JSONObject
import kotlin.math.PI
import kotlin.math.max
import kotlin.math.sin

enum class DashboardTab(val label: String) {
    COMMA("Comma 4"),
    SPEED("Speed"),
    CAR("Car / CVT"),
    TUNE("Tune"),
    NAV("Nav"),
    ZONES("Zones");

    fun next(): DashboardTab {
        val vals = entries
        return vals[(ordinal + 1) % vals.size]
    }

    fun prev(): DashboardTab {
        val vals = entries
        return vals[(ordinal - 1 + vals.size) % vals.size]
    }
}

enum class ConnectionStatus {
    DISCONNECTED,
    SEARCHING,
    CONNECTING,
    LIVE,
    DEMO
}

enum class LimiterShade {
    NONE,
    ES_GUARD,
    STRICT_LIMIT,
    CURVE,
    NAV_TURN,
    LEAD,
    CRUISE,
    STOCK_ACC
}

fun resolveLimiterShade(limiter: String, esGuard: Boolean = false, esAeb: Int = 0): LimiterShade {
    if (esGuard || esAeb > 0 || limiter == "ES Guard") return LimiterShade.ES_GUARD
    if (limiter.startsWith("Strict") || limiter == "Speed Limit") return LimiterShade.STRICT_LIMIT
    if (limiter == "SCC-Vision" || limiter == "SCC-Map") return LimiterShade.CURVE
    if (limiter == "Nav Turn") return LimiterShade.NAV_TURN
    if (limiter == "Lead Car") return LimiterShade.LEAD
    if (limiter == "Cruise") return LimiterShade.CRUISE
    if (limiter == "Stock ACC") return LimiterShade.STOCK_ACC
    // Explicitly no shading for "E2E Model", "Manual", or unknown
    return LimiterShade.NONE
}

enum class ActiveAlertKind {
    NONE,
    ES_GUARD,
    TORQUE_SAT,
    CVT_HOT,
    OIL_HOT
}

data class ActiveAlert(
    val kind: ActiveAlertKind = ActiveAlertKind.NONE,
    val label: String = ""
)

fun resolveActiveAlert(frame: TelemetryFrame?): ActiveAlert {
    if (frame == null) return ActiveAlert()
    if (frame.comma.esGuard || frame.comma.esAeb > 0) {
        return ActiveAlert(ActiveAlertKind.ES_GUARD, if (frame.comma.esAeb > 0) "EYESIGHT AEB" else "ES BRAKE GUARD")
    }
    if (frame.comma.steerSat && frame.comma.latActive) {
        return ActiveAlert(ActiveAlertKind.TORQUE_SAT, "TORQUE SATURATED")
    }
    val cvt = frame.car.cvtF
    if (cvt != null && cvt >= 210f) {
        return ActiveAlert(ActiveAlertKind.CVT_HOT, "CVT TEMP ${cvt.toInt()}°F")
    }
    val oil = frame.car.oilF
    if (oil != null && oil >= 230f) {
        return ActiveAlert(ActiveAlertKind.OIL_HOT, "OIL TEMP ${oil.toInt()}°F")
    }
    return ActiveAlert()
}

data class TogglesTelemetry(
    val strictZones: Boolean = true,
    val sccMap: Boolean = true,
    val sccVision: Boolean = true,
    val camSigns: Boolean = false
)

data class ThermalSample(
    val t: Double,
    val oilF: Float?,
    val cvtF: Float?,
    val coolantF: Float?
)

class ThermalHistory(private val capacity: Int = 200, private val intervalS: Double = 5.0) {
    private val buf = ArrayDeque<ThermalSample>(capacity)
    private var lastT: Double = -1e9

    @Synchronized
    fun pushIfDue(frame: TelemetryFrame) {
        val t = frame.t
        if (buf.isNotEmpty() && t < lastT - 10.0) {
            buf.clear()
            lastT = -1e9
        }
        if (buf.isNotEmpty() && t >= lastT && (t - lastT) < intervalS) return
        lastT = t
        if (buf.size >= capacity) buf.removeFirst()
        buf.addLast(ThermalSample(t, frame.car.oilF, frame.car.cvtF, frame.car.coolantF))
    }

    @Synchronized
    fun clear() {
        buf.clear()
        lastT = -1e9
    }

    @Synchronized
    fun snapshot(): List<ThermalSample> = buf.toList()
}

data class TripSummary(
    val distanceMi: Float = 0f,
    val longPct: Int = 0,
    val blendfulPct: Int = 0,
    val peakLatG: Float = 0f,
    val maxBrakeMs2: Float = 0f,
    val peakCvtF: Float? = null,
    val peakOilF: Float? = null,
    val steerSatCount: Int = 0,
    val movingSeconds: Int = 0
)

class TripTracker {
    private var totalMoving = 0
    private var longMoving = 0
    private var blendfulMoving = 0
    private var peakLatG = 0f
    private var maxBrakeMs2 = 0f
    private var peakCvtF: Float? = null
    private var peakOilF: Float? = null
    private var steerSatCount = 0
    private var prevSteerSat = false
    private var distanceMi = 0.0
    private var lastT: Double = -1.0
    private var movingSecAccum = 0.0

    @Synchronized
    fun record(frame: TelemetryFrame) {
        if (lastT > 10.0 && frame.t < lastT - 10.0) {
            reset()
        }
        val dt = if (lastT >= 0.0 && frame.t > lastT && (frame.t - lastT) <= 1.5) (frame.t - lastT) else 0.1
        lastT = frame.t
        val v = frame.car.vMph
        if (v >= 2.0f) {
            distanceMi += v * dt / 3600.0
            movingSecAccum += dt
            totalMoving++
            if (frame.comma.longActive) longMoving++
            if (frame.comma.bfTrust > 5f) blendfulMoving++
        }
        val latG = kotlin.math.abs(frame.comma.actLat) / 9.81f
        if (latG > peakLatG && latG < 1.5f) peakLatG = latG
        val decel = -frame.car.aEgo
        if (decel > maxBrakeMs2 && decel < 12f) maxBrakeMs2 = decel
        frame.car.cvtF?.let { c -> if (peakCvtF == null || c > peakCvtF!!) peakCvtF = c }
        frame.car.oilF?.let { o -> if (peakOilF == null || o > peakOilF!!) peakOilF = o }
        val satNow = frame.comma.steerSat && frame.comma.latActive
        if (satNow && !prevSteerSat) steerSatCount++
        prevSteerSat = satNow
    }

    @Synchronized
    fun reset() {
        totalMoving = 0
        longMoving = 0
        blendfulMoving = 0
        peakLatG = 0f
        maxBrakeMs2 = 0f
        peakCvtF = null
        peakOilF = null
        steerSatCount = 0
        prevSteerSat = false
        distanceMi = 0.0
        lastT = -1.0
        movingSecAccum = 0.0
    }

    @Synchronized
    fun snapshot(): TripSummary {
        val lp = if (totalMoving > 0) (longMoving * 100 / totalMoving) else 0
        val bp = if (totalMoving > 0) (blendfulMoving * 100 / totalMoving) else 0
        return TripSummary(
            distanceMi = distanceMi.toFloat(),
            longPct = lp,
            blendfulPct = bp,
            peakLatG = peakLatG,
            maxBrakeMs2 = maxBrakeMs2,
            peakCvtF = peakCvtF,
            peakOilF = peakOilF,
            steerSatCount = steerSatCount,
            movingSeconds = movingSecAccum.toInt()
        )
    }
}

data class CarTelemetry(
    val vMph: Float = 0f,
    val aEgo: Float = 0f,
    val rpm: Int = 0,
    val transRpm: Int = 0,
    val tcSlip: Int = 0,
    val gear: String = "P",
    val cvtRatio: Float = 0f,
    val cvtLock: Boolean = false,
    val oilF: Float? = null,
    val coolantF: Float? = null,
    val cvtF: Float? = null,
    val gradePct: Float = 0f,
    val pedalPct: Float = 0f,
    val brakeBar: Float = 0f,
    val steerDeg: Float = 0f
)

data class CommaTelemetry(
    val enabled: Boolean = false,
    val madsActive: Boolean = false,
    val latActive: Boolean = false,
    val longActive: Boolean = false,
    val longMode: String = "ACC",
    val vCruise: Float = 0f,
    val vTarget: Float = 0f,
    val speedLimit: Int = 0,
    val slSrc: String = "none",
    val limiter: String = "Manual",
    val road: String = "",
    val esThr: Int = 1818,
    val opThr: Int = 1818,
    val esBrk: Int = 0,
    val opBrk: Int = 0,
    val esGuard: Boolean = false,
    val esAeb: Int = 0,
    val aTarget: Float = 0f,
    val modLat: Float = 0f,
    val bfLat: Float = 0f,
    val combLat: Float = 0f,
    val desLat: Float = 0f,
    val actLat: Float = 0f,
    val bfTrust: Float = 0f,
    val bfAround: Boolean = false,
    val laneW: Float = 0f,
    val lanePos: Float = 0f,
    val laneValid: Boolean = false,
    val steerTrq: Float = 0f,
    val steerSat: Boolean = false,
    val lead: Boolean = false,
    val leadM: Float = 0f,
    val leadS: Float = 0f,
    val leadMph: Float = 0f,
    val navEnabled: Boolean = true,
    val navManeuver: String = "none",
    val navDistM: Float = 0f,
    val navRoad: String = "",
    val navCapMph: Float = 0f,
    val navFork: String = "none",
    val navSlowing: Boolean = false,
    val navDest: Boolean = false
)

data class TuneTelemetry(
    val calPerc: Int = 0,
    val ltpValid: Boolean = false,
    val laf: Float = 0f,
    val fric: Float = 0f,
    val off: Float = 0f,
    val stockLaf: Float = 2.65f,
    val stockFric: Float = 0.12f,
    val stockDelay: Float = 0.30f,
    val latDelay: Float = 0.35f,
    val camStatus: String = "unknown",
    val camPerc: Int = 0,
    val camYaw: Float = 0f,
    val camPitch: Float = 0f,
    val camRoll: Float = 0f,
    val cpuC: Float = 0f,
    val fanPct: Int = 0,
    val battV: Float = 0f
)

data class StrictZoneInfo(
    val name: String = "",
    val distMi: Float = -1f,
    val radiusM: Int = 0,
    val trigMph: Int = 0,
    val capText: String = "",
    val active: Boolean = false,
    val limiting: Boolean = false
)

data class MissingSignInfo(
    val road: String = "",
    val mph: Int = 0,
    val osmMph: Int = 0,
    val conf: Float = 0f,
    val frames: Int = 0,
    val ts: String = ""
)

data class ZonesTelemetry(
    val enabled: Boolean = true,
    val activeName: String = "",
    val snoozed: Boolean = false,
    val items: List<StrictZoneInfo> = emptyList(),
    val missingTotal: Int = 0,
    val missingSigns: List<MissingSignInfo> = emptyList()
)

data class TelemetryFrame(
    val t: Double = 0.0,
    val car: CarTelemetry = CarTelemetry(),
    val comma: CommaTelemetry = CommaTelemetry(),
    val tune: TuneTelemetry = TuneTelemetry(),
    val zones: ZonesTelemetry = ZonesTelemetry(),
    val toggles: TogglesTelemetry = TogglesTelemetry()
)

object TelemetryParser {
    private fun JSONObject.optNullableFloat(key: String): Float? {
        if (!has(key) || isNull(key)) return null
        val v = optDouble(key, Double.NaN)
        return if (v.isNaN()) null else v.toFloat()
    }

    fun parse(jsonText: String): TelemetryFrame? {
        return try {
            val root = JSONObject(jsonText)
            if (!root.has("car") && !root.has("comma")) return null
            val c = root.optJSONObject("car") ?: JSONObject()
            val o = root.optJSONObject("comma") ?: JSONObject()
            val u = root.optJSONObject("tune") ?: JSONObject()
            val zObj = root.optJSONObject("zones")

            val zoneItems = mutableListOf<StrictZoneInfo>()
            val zArr = zObj?.optJSONArray("items")
            if (zArr != null) {
                for (i in 0 until zArr.length()) {
                    val it = zArr.optJSONObject(i) ?: continue
                    zoneItems.add(
                        StrictZoneInfo(
                            name = it.optString("name", ""),
                            distMi = it.optDouble("dist_mi", -1.0).toFloat(),
                            radiusM = it.optInt("radius_m", 0),
                            trigMph = it.optInt("trig_mph", 0),
                            capText = it.optString("cap_text", ""),
                            active = it.optBoolean("active", false),
                            limiting = it.optBoolean("limiting", false)
                        )
                    )
                }
            }
            val missingSigns = mutableListOf<MissingSignInfo>()
            val mArr = zObj?.optJSONArray("missing_signs")
            if (mArr != null) {
                for (i in 0 until mArr.length()) {
                    val it = mArr.optJSONObject(i) ?: continue
                    missingSigns.add(
                        MissingSignInfo(
                            road = it.optString("road", "Unnamed"),
                            mph = it.optInt("mph", 0),
                            osmMph = it.optInt("osm_mph", 0),
                            conf = it.optDouble("conf", 0.0).toFloat(),
                            frames = it.optInt("frames", 0),
                            ts = it.optString("ts", "")
                        )
                    )
                }
            }
            val zones = ZonesTelemetry(
                enabled = zObj?.optBoolean("enabled", true) ?: true,
                activeName = zObj?.optString("active_name", "") ?: "",
                snoozed = zObj?.optBoolean("snoozed", false) ?: false,
                items = zoneItems,
                missingTotal = zObj?.optInt("missing_total", missingSigns.size) ?: 0,
                missingSigns = missingSigns
            )
            val tObj = root.optJSONObject("toggles")
            val toggles = TogglesTelemetry(
                strictZones = tObj?.optBoolean("strict_zones", true) ?: true,
                sccMap = tObj?.optBoolean("scc_map", true) ?: true,
                sccVision = tObj?.optBoolean("scc_vision", true) ?: true,
                camSigns = tObj?.optBoolean("cam_signs", false) ?: false
            )

            TelemetryFrame(
                t = root.optDouble("t", 0.0),
                car = CarTelemetry(
                    vMph = c.optDouble("v_mph", 0.0).toFloat(),
                    aEgo = c.optDouble("a_ego", 0.0).toFloat(),
                    rpm = c.optInt("rpm", 0),
                    transRpm = c.optInt("trans_rpm", 0),
                    tcSlip = c.optInt("tc_slip", 0),
                    gear = c.optString("gear", "P"),
                    cvtRatio = c.optDouble("cvt_ratio", 0.0).toFloat(),
                    cvtLock = c.optBoolean("cvt_lock", false),
                    oilF = c.optNullableFloat("oil_f"),
                    coolantF = c.optNullableFloat("coolant_f"),
                    cvtF = c.optNullableFloat("cvt_f"),
                    gradePct = c.optDouble("grade_pct", 0.0).toFloat(),
                    pedalPct = c.optDouble("pedal_pct", 0.0).toFloat(),
                    brakeBar = c.optDouble("brake_bar", 0.0).toFloat(),
                    steerDeg = c.optDouble("steer_deg", 0.0).toFloat()
                ),
                comma = CommaTelemetry(
                    enabled = o.optBoolean("enabled", false),
                    madsActive = o.optBoolean("mads_active", false),
                    latActive = o.optBoolean("lat_active", false),
                    longActive = o.optBoolean("long_active", false),
                    longMode = o.optString("long_mode", "ACC"),
                    vCruise = o.optDouble("v_cruise", 0.0).toFloat(),
                    vTarget = o.optDouble("v_target", 0.0).toFloat(),
                    speedLimit = o.optInt("speed_limit", 0),
                    slSrc = o.optString("sl_src", "none"),
                    limiter = o.optString("limiter", "Manual"),
                    road = o.optString("road", ""),
                    esThr = o.optInt("es_thr", 1818),
                    opThr = o.optInt("op_thr", 1818),
                    esBrk = o.optInt("es_brk", 0),
                    opBrk = o.optInt("op_brk", 0),
                    esGuard = o.optBoolean("es_guard", false),
                    esAeb = o.optInt("es_aeb", 0),
                    aTarget = o.optDouble("a_target", 0.0).toFloat(),
                    modLat = o.optDouble("mod_lat", 0.0).toFloat(),
                    bfLat = o.optDouble("bf_lat", 0.0).toFloat(),
                    combLat = o.optDouble("comb_lat", 0.0).toFloat(),
                    desLat = o.optDouble("des_lat", 0.0).toFloat(),
                    actLat = o.optDouble("act_lat", 0.0).toFloat(),
                    bfTrust = o.optDouble("bf_trust", 0.0).toFloat(),
                    bfAround = o.optBoolean("bf_around", false),
                    laneW = o.optDouble("lane_w", 0.0).toFloat(),
                    lanePos = o.optDouble("lane_pos", 0.0).toFloat(),
                    laneValid = o.optBoolean("lane_valid", false),
                    steerTrq = o.optDouble("steer_trq", 0.0).toFloat(),
                    steerSat = o.optBoolean("steer_sat", false),
                    lead = o.optBoolean("lead", false),
                    leadM = o.optDouble("lead_m", 0.0).toFloat(),
                    leadS = o.optDouble("lead_s", 0.0).toFloat(),
                    leadMph = o.optDouble("lead_mph", 0.0).toFloat(),
                    navEnabled = o.optBoolean("nav_enabled", true),
                    navManeuver = o.optString("nav_maneuver", "none"),
                    navDistM = o.optDouble("nav_dist_m", 0.0).toFloat(),
                    navRoad = o.optString("nav_road", ""),
                    navCapMph = o.optDouble("nav_cap_mph", 0.0).toFloat(),
                    navFork = o.optString("nav_fork", "none"),
                    navSlowing = o.optBoolean("nav_slowing", false),
                    navDest = o.optBoolean("nav_dest", false)
                ),
                tune = TuneTelemetry(
                    calPerc = u.optInt("cal_perc", 0),
                    ltpValid = u.optBoolean("ltp_valid", false),
                    laf = u.optDouble("laf", 0.0).toFloat(),
                    fric = u.optDouble("fric", 0.0).toFloat(),
                    off = u.optDouble("off", 0.0).toFloat(),
                    stockLaf = u.optDouble("stock_laf", 2.65).toFloat(),
                    stockFric = u.optDouble("stock_fric", 0.12).toFloat(),
                    stockDelay = u.optDouble("stock_delay", 0.30).toFloat(),
                    latDelay = u.optDouble("lat_delay", 0.35).toFloat(),
                    camStatus = u.optString("cam_status", "unknown"),
                    camPerc = u.optInt("cam_perc", 0),
                    camYaw = u.optDouble("cam_yaw", 0.0).toFloat(),
                    camPitch = u.optDouble("cam_pitch", 0.0).toFloat(),
                    camRoll = u.optDouble("cam_roll", 0.0).toFloat(),
                    cpuC = u.optDouble("cpu_c", 0.0).toFloat(),
                    fanPct = u.optInt("fan_pct", 0),
                    battV = u.optDouble("batt_v", 0.0).toFloat()
                ),
                zones = zones,
                toggles = toggles
            )
        } catch (_: Exception) {
            null
        }
    }
}

class TelemetryHistory(private val capacity: Int = 300) {
    private val buf = ArrayDeque<TelemetryFrame>(capacity)

    @Synchronized
    fun push(frame: TelemetryFrame) {
        if (buf.size >= capacity) {
            buf.removeFirst()
        }
        buf.addLast(frame)
    }

    @Synchronized
    fun clear() {
        buf.clear()
    }

    @Synchronized
    fun snapshot(): List<TelemetryFrame> = buf.toList()

    @Synchronized
    fun latest(): TelemetryFrame? = buf.lastOrNull()
}

class DemoTelemetryGenerator {
    private var tick = 0

    fun nextFrame(): TelemetryFrame {
        val t = tick * 0.1
        tick++
        val wave1 = sin(t * 0.45)
        val wave2 = sin(t * 0.19 + 0.8)
        val brakeEvent = (t % 22.0) in 14.0..17.2
        val guardEvent = (t % 22.0) in 15.0..16.2

        val speed = (54.0 + 4.5 * wave2 - if (brakeEvent) 6.0 else 0.0).toFloat()
        val esThr = if (brakeEvent) 1818 else (2550 + 1150 * max(0.0, wave1)).toInt()
        val opThr = if (brakeEvent) 1818 else (2400 + 980 * max(0.0, sin(t * 0.45 - 0.15))).toInt()
        // Realistic 2020 Ascent ES_Brake scale (0..780 max, ~180..350 normal, ~550..680 hard/guard)
        val esBrk = if (guardEvent) 560 else if (brakeEvent) 240 else 0
        val opBrk = if (guardEvent) 560 else if (brakeEvent) 295 else 0

        val modLat = (1.35 * sin(t * 0.35)).toFloat()
        val bfDelta = (-0.28 * sin(t * 0.35)).toFloat()
        val combLat = modLat + bfDelta
        val actLat = (combLat * 0.94 + 0.04 * sin(t * 1.4)).toFloat()

        val engRpm = (1820 + (opThr - 1818) * 0.45).toInt()
        val tcSlip = if (opThr > 2800) 115 else 42
        val trRpm = (engRpm - tcSlip).coerceAtLeast(700)

        val cycleT = t % 26.0
        val strictEvent = cycleT in 8.0..12.0
        val e2eEvent = cycleT in 2.5..6.5
        val limiter = when {
            guardEvent -> "ES Guard"
            brakeEvent -> "SCC-Vision"
            strictEvent -> "Strict 35"
            wave2 < -0.5 -> "Lead Car"
            e2eEvent -> "E2E Model"
            else -> "Cruise"
        }

        return TelemetryFrame(
            t = t,
            car = CarTelemetry(
                vMph = speed,
                aEgo = if (brakeEvent) -1.35f else (0.25 * wave1).toFloat(),
                rpm = engRpm,
                transRpm = trRpm,
                tcSlip = tcSlip,
                gear = "D",
                cvtRatio = (0.82 + 0.55 * max(0.0, wave1)).toFloat(),
                cvtLock = !brakeEvent,
                oilF = (196.0 + 4.5 * sin(t * 0.04) + (t * 0.02).coerceAtMost(8.0)).toFloat(),
                coolantF = (191.0 + 1.2 * sin(t * 0.03)).toFloat(),
                cvtF = (144.0 + 5.5 * sin(t * 0.03) + (t * 0.03).coerceAtMost(12.0)).toFloat(),
                gradePct = (2.8 * sin(t * 0.22)).toFloat(),
                pedalPct = 0f,
                brakeBar = if (brakeEvent) 18.5f else 0f,
                steerDeg = (combLat * 14.0f)
            ),
            comma = CommaTelemetry(
                enabled = true,
                madsActive = true,
                latActive = true,
                longActive = true,
                longMode = "ALPHA",
                vCruise = 58f,
                vTarget = if (brakeEvent) 46f else 58f,
                speedLimit = 50,
                slSrc = if (((t / 15.0).toInt() % 2) == 0) "map" else "camera",
                limiter = limiter,
                road = "State Route 1",
                esThr = esThr,
                opThr = opThr,
                esBrk = esBrk,
                opBrk = opBrk,
                esGuard = guardEvent,
                esAeb = if (guardEvent) 1 else 0,
                aTarget = if (brakeEvent) -1.4f else 0.15f,
                modLat = modLat,
                bfLat = bfDelta,
                combLat = combLat,
                desLat = combLat,
                actLat = actLat,
                bfTrust = (78f + 14f * sin(t * 0.25).toFloat()).coerceIn(0f, 100f),
                bfAround = false,
                laneW = (3.30 + 0.35 * sin(t * 0.14)).toFloat(),
                lanePos = (0.28 * sin(t * 0.35)).toFloat(),
                laneValid = true,
                steerTrq = (combLat * 36f).coerceIn(-100f, 100f),
                steerSat = false,
                lead = true,
                leadM = (38.0 + 9.0 * sin(t * 0.2 + PI)).toFloat(),
                leadS = (1.55 + 0.35 * sin(t * 0.2 + PI)).toFloat(),
                leadMph = (speed - 1.2f),
                navEnabled = true,
                navManeuver = if (brakeEvent) "turn_right" else "keep_right",
                navDistM = (180.0 - (t * 8.0) % 160.0).toFloat().coerceAtLeast(20f),
                navRoad = "Highway 1 East",
                navCapMph = if (brakeEvent) 24.5f else 0f,
                navFork = if (!brakeEvent) "keepRight" else "none",
                navSlowing = brakeEvent,
                navDest = true
            ),
            tune = TuneTelemetry(
                calPerc = 100,
                ltpValid = true,
                laf = 2.670f,
                fric = 0.114f,
                off = -0.378f,
                stockLaf = 2.650f,
                stockFric = 0.120f,
                stockDelay = 0.300f,
                latDelay = 0.350f,
                camStatus = "calibrated",
                camPerc = 100,
                camYaw = 0.31f,
                camPitch = 4.43f,
                camRoll = -0.02f,
                cpuC = 57.4f,
                fanPct = 42,
                battV = 14.18f
            ),
            zones = ZonesTelemetry(
                enabled = true,
                activeName = if (strictEvent) "Zone A" else "",
                snoozed = false,
                items = listOf(
                    StrictZoneInfo("Zone A", if (strictEvent) 0.2f else 1.4f, 1600, 25, "25 mph", strictEvent, strictEvent),
                    StrictZoneInfo("Zone B", 5.8f, 1200, 35, "35 mph", false, false),
                    StrictZoneInfo("Zone C", 11.2f, 1800, 35, "limit", false, false)
                ),
                missingTotal = 2,
                missingSigns = listOf(
                    MissingSignInfo("Sample Highway", 45, 40, 0.84f, 3, "12/27 14:22"),
                    MissingSignInfo("Side Road", 30, 0, 0.79f, 2, "12/26 16:05")
                )
            ),
            toggles = TogglesTelemetry(
                strictZones = true,
                sccMap = true,
                sccVision = true,
                camSigns = false
            )
        )
    }
}
