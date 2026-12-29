package com.thekroko.subpilotaa

import android.graphics.Canvas
import android.graphics.Color
import android.graphics.DashPathEffect
import android.graphics.Paint
import android.graphics.Path
import android.graphics.Rect
import android.graphics.RectF
import android.graphics.Typeface
import kotlin.math.PI
import kotlin.math.abs
import kotlin.math.cos
import kotlin.math.max
import kotlin.math.min
import kotlin.math.roundToInt
import kotlin.math.sin

/**
 * Pure Android Canvas renderer shared by both Android Auto SurfaceCallback and Phone preview.
 * High-contrast dark automotive palette with full-height layout, large glanceable fonts,
 * left graph icons, and always-visible inline tab pills.
 */
class DashboardRenderer {
    companion object {
        // 2020 Subaru Ascent verified CAN scales (opendbc/car/subaru/values.py)
        private const val ASCENT_THR_NEUTRAL = 1818f
        private const val ASCENT_THR_SPAN = 3082f // 1818 -> 4900 max highway safety limit
        private const val ASCENT_BRK_MAX = 780f   // ASCENT_BRAKE_MAX (Panda cap 800)
        private const val ASCENT_WIDTH_M = 1.93f  // 2020 Subaru Ascent body width (mirrors folded)
    }

    // Palette
    private val bgColor = Color.rgb(11, 15, 23)
    private val cardColor = Color.rgb(20, 27, 40)
    private val cardBorder = Color.rgb(44, 60, 86)
    private val gridColor = Color.argb(80, 148, 163, 184)
    private val textPrimary = Color.rgb(246, 249, 253)
    private val textMuted = Color.rgb(168, 184, 206)
    private val cyan = Color.rgb(56, 189, 248)
    private val cyanFill = Color.argb(65, 56, 189, 248)
    private val green = Color.rgb(34, 197, 94)
    private val greenRibbon = Color.argb(95, 34, 197, 94)
    private val amber = Color.rgb(250, 204, 21)
    private val amberRibbon = Color.argb(90, 250, 204, 21)
    private val orange = Color.rgb(251, 146, 60)
    private val red = Color.rgb(239, 68, 68)
    private val redFill = Color.argb(70, 239, 68, 68)
    private val violet = Color.rgb(192, 132, 252)

    private val fillPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply { style = Paint.Style.FILL }
    private val strokePaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        style = Paint.Style.STROKE
        strokeCap = Paint.Cap.ROUND
        strokeJoin = Paint.Join.ROUND
    }
    private val dashedPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        style = Paint.Style.STROKE
        strokeCap = Paint.Cap.ROUND
        pathEffect = DashPathEffect(floatArrayOf(12f, 8f), 0f)
    }
    private val textPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        typeface = Typeface.create(Typeface.SANS_SERIF, Typeface.BOLD)
    }
    private val labelPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        typeface = Typeface.create(Typeface.SANS_SERIF, Typeface.BOLD)
    }
    private val pathA = Path()
    private val pathB = Path()
    private val pathC = Path()
    private val pathD = Path()
    private val pathE = Path()
    private val pathF = Path()
    private val rectF = RectF()

    private fun limiterShadeFillColor(shade: LimiterShade): Int = when (shade) {
        LimiterShade.ES_GUARD -> Color.argb(78, 239, 68, 68)
        LimiterShade.STRICT_LIMIT -> Color.argb(54, 244, 63, 94)
        LimiterShade.CURVE -> Color.argb(46, 250, 204, 21)
        LimiterShade.NAV_TURN -> Color.argb(52, 168, 85, 247)
        LimiterShade.LEAD -> Color.argb(48, 251, 146, 60)
        LimiterShade.CRUISE -> Color.argb(24, 56, 189, 248)
        LimiterShade.STOCK_ACC -> Color.argb(28, 34, 197, 94)
        LimiterShade.NONE -> 0
    }

    private fun limiterShadeEdgeColor(shade: LimiterShade): Int = when (shade) {
        LimiterShade.ES_GUARD -> Color.argb(215, 239, 68, 68)
        LimiterShade.STRICT_LIMIT -> Color.argb(195, 244, 63, 94)
        LimiterShade.CURVE -> Color.argb(185, 250, 204, 21)
        LimiterShade.NAV_TURN -> Color.argb(195, 168, 85, 247)
        LimiterShade.LEAD -> Color.argb(190, 251, 146, 60)
        LimiterShade.CRUISE -> Color.argb(120, 56, 189, 248)
        LimiterShade.STOCK_ACC -> Color.argb(135, 34, 197, 94)
        LimiterShade.NONE -> 0
    }

    private val tabHitRects = mutableMapOf<DashboardTab, RectF>()
    private val navActionHitRects = mutableMapOf<Int, RectF>()
    private val toggleHitRects = mutableMapOf<String, RectF>()
    private var zonesSnoozeRect: RectF? = null

    @Synchronized
    fun hitTestTab(x: Float, y: Float): DashboardTab? {
        for ((tab, r) in tabHitRects) {
            if (x >= r.left - 6f && x <= r.right + 6f && y >= r.top - 14f && y <= r.bottom + 14f) {
                return tab
            }
        }
        return null
    }

    @Synchronized
    fun hitTestNavAction(x: Float, y: Float): Int {
        for ((slot, r) in navActionHitRects) {
            if (x >= r.left - 4f && x <= r.right + 4f && y >= r.top - 8f && y <= r.bottom + 8f) {
                return slot
            }
        }
        return 0
    }

    @Synchronized
    fun hitTestToggle(x: Float, y: Float): String? {
        for ((key, r) in toggleHitRects) {
            if (x >= r.left - 4f && x <= r.right + 4f && y >= r.top - 8f && y <= r.bottom + 8f) {
                return key
            }
        }
        return null
    }

    @Synchronized
    fun hitTestZonesSnooze(x: Float, y: Float): Boolean {
        val r = zonesSnoozeRect ?: return false
        return x >= r.left - 8f && x <= r.right + 8f && y >= r.top - 10f && y <= r.bottom + 10f
    }

    fun draw(
        canvas: Canvas,
        bounds: Rect,
        tab: DashboardTab,
        status: ConnectionStatus,
        ip: String,
        history: List<TelemetryFrame>,
        density: Float = 1f,
        showInlineTabs: Boolean = true,
        home1: SavedPlace? = null,
        home2: SavedPlace? = null,
        thermalHistory: List<ThermalSample> = emptyList(),
        trip: TripSummary = TripSummary(),
        eventMarks: Int = 0
    ) {
        canvas.drawColor(bgColor)
        val pad = (6f * density).coerceAtLeast(5f)
        val left = bounds.left + pad
        val top = bounds.top + pad
        val right = bounds.right - pad
        val bottom = bounds.bottom - pad
        val w = right - left
        val h = bottom - top
        if (w < 120f || h < 120f) return

        val latest = history.lastOrNull()
        // Generous scale tuned for 8" Ascent display (~800x400 usable) & phone screens
        val scale = min(w / 620f, h / 320f).coerceIn(0.76f, 2.0f)

        val headerH = (46f * scale).coerceAtMost(h * 0.14f)
        drawStatusHeader(canvas, left, top, w, headerH, tab, status, ip, latest, scale, showInlineTabs)

        val bodyTop = top + headerH + 6f * scale
        val bodyH = (bottom - bodyTop).coerceAtLeast(80f)

        synchronized(this) {
            if (tab != DashboardTab.TUNE) toggleHitRects.clear()
            if (tab != DashboardTab.ZONES) zonesSnoozeRect = null
            if (tab != DashboardTab.NAV) navActionHitRects.clear()
        }

        if (latest == null && tab != DashboardTab.NAV) {
            drawWaitingOverlay(canvas, left, bodyTop, w, bodyH, status, ip, scale)
            return
        }

        when (tab) {
            DashboardTab.COMMA -> drawCommaTab(canvas, left, bodyTop, w, bodyH, latest!!, history, scale)
            DashboardTab.SPEED -> drawSpeedTab(canvas, left, bodyTop, w, bodyH, latest!!, history, scale)
            DashboardTab.CAR -> drawCarTab(canvas, left, bodyTop, w, bodyH, latest!!, history, thermalHistory, scale)
            DashboardTab.TUNE -> drawTuneTab(canvas, left, bodyTop, w, bodyH, latest!!, trip, eventMarks, scale)
            DashboardTab.NAV -> drawNavTab(canvas, left, bodyTop, w, bodyH, latest, scale, home1, home2, true)
            DashboardTab.ZONES -> drawZonesTab(canvas, left, bodyTop, w, bodyH, latest!!, scale)
        }

        // High-priority visual alert border flash (ES Guard, Torque Sat, CVT/Oil Hot)
        drawAlertOverlay(canvas, left, top, w, h, latest, scale)
    }

    private fun drawStatusHeader(
        canvas: Canvas,
        x: Float,
        y: Float,
        w: Float,
        h: Float,
        activeTab: DashboardTab,
        status: ConnectionStatus,
        ip: String,
        latest: TelemetryFrame?,
        s: Float,
        showInlineTabs: Boolean
    ) {
        drawCard(canvas, x, y, x + w, y + h, 9f * s)

        val cy = y + h * 0.5f
        val dotColor = when (status) {
            ConnectionStatus.LIVE -> green
            ConnectionStatus.DEMO -> amber
            ConnectionStatus.CONNECTING -> cyan
            else -> red
        }
        fillPaint.color = dotColor
        canvas.drawCircle(x + 15f * s, cy, 6.5f * s, fillPaint)

        val statusTxt = when (status) {
            ConnectionStatus.LIVE -> "LIVE"
            ConnectionStatus.DEMO -> "DEMO"
            ConnectionStatus.CONNECTING -> "SYNC"
            ConnectionStatus.SEARCHING -> "WAIT"
            ConnectionStatus.DISCONNECTED -> "OFF"
        }
        textPaint.color = dotColor
        textPaint.textSize = 16.5f * s
        textPaint.textAlign = Paint.Align.LEFT
        canvas.drawText(statusTxt, x + 26f * s, cy + 6f * s, textPaint)

        var tabsEndX = x + 86f * s
        synchronized(this) {
            tabHitRects.clear()
            if (showInlineTabs) {
                var tx = x + 76f * s
                val pillH = h - 8f * s
                val py = y + 4f * s
                val tabGap = 5f * s
                textPaint.textSize = 15.5f * s
                textPaint.textAlign = Paint.Align.CENTER
                for (t in DashboardTab.entries) {
                    val label = t.label
                    val pillW = (textPaint.measureText(label) + 18f * s).coerceAtLeast(56f * s)
                    val isSel = t == activeTab
                    val r = RectF(tx, py, tx + pillW, py + pillH)
                    tabHitRects[t] = r

                    fillPaint.color = if (isSel) cyan else Color.rgb(30, 41, 59)
                    canvas.drawRoundRect(r, 8f * s, 8f * s, fillPaint)
                    if (!isSel) {
                        strokePaint.color = cardBorder
                        strokePaint.strokeWidth = 1.4f * s
                        canvas.drawRoundRect(r, 8f * s, 8f * s, strokePaint)
                    }

                    textPaint.color = if (isSel) Color.rgb(9, 13, 20) else textPrimary
                    canvas.drawText(label, r.centerX(), cy + 6f * s, textPaint)
                    tx += pillW + tabGap
                }
                tabsEndX = tx + 4f * s
            } else {
                textPaint.color = textPrimary
                textPaint.textSize = 18f * s
                textPaint.textAlign = Paint.Align.LEFT
                val tabTitle = activeTab.label.uppercase()
                canvas.drawText(tabTitle, x + 78f * s, cy + 6f * s, textPaint)
                tabsEndX = x + 78f * s + textPaint.measureText(tabTitle) + 10f * s
            }
        }

        val modePillW = 106f * s
        val modePillX = x + w - modePillW - 7f * s
        if (latest != null) {
            val mode = latest.comma.longMode
            val pillColor = when {
                latest.comma.esGuard -> red
                mode == "ALPHA" && latest.comma.longActive -> cyan
                mode == "ACC" && latest.comma.enabled -> green
                latest.comma.madsActive -> Color.rgb(59, 130, 246)
                else -> Color.rgb(120, 136, 160)
            }
            val pillH = h - 8f * s
            val py = y + 4f * s
            fillPaint.color = Color.argb(55, Color.red(pillColor), Color.green(pillColor), Color.blue(pillColor))
            rectF.set(modePillX, py, modePillX + modePillW, py + pillH)
            canvas.drawRoundRect(rectF, 8f * s, 8f * s, fillPaint)
            strokePaint.color = pillColor
            strokePaint.strokeWidth = 1.8f * s
            canvas.drawRoundRect(rectF, 8f * s, 8f * s, strokePaint)

            textPaint.color = pillColor
            textPaint.textSize = 16.5f * s
            textPaint.textAlign = Paint.Align.CENTER
            val label = if (latest.comma.esGuard) "ES GUARD" else mode
            canvas.drawText(label, modePillX + modePillW * 0.5f, cy + 6f * s, textPaint)
        }

        val roadAvail = modePillX - tabsEndX - 10f * s
        if (roadAvail > 65f * s) {
            val road = latest?.comma?.road?.takeIf { it.isNotBlank() } ?: if (ip.isNotBlank()) ip else "UDP :8766"
            labelPaint.color = textMuted
            labelPaint.textSize = 16f * s
            labelPaint.textAlign = Paint.Align.CENTER
            var trimmed = road
            while (trimmed.length > 4 && labelPaint.measureText(trimmed) > roadAvail) {
                trimmed = trimmed.dropLast(2) + "…"
            }
            canvas.drawText(trimmed, tabsEndX + roadAvail * 0.5f, cy + 6f * s, labelPaint)
        }
    }

    private fun drawWaitingOverlay(
        canvas: Canvas,
        x: Float,
        y: Float,
        w: Float,
        h: Float,
        status: ConnectionStatus,
        ip: String,
        s: Float
    ) {
        drawCard(canvas, x, y, x + w, y + h, 12f * s)
        val cx = x + w * 0.5f
        val cy = y + h * 0.44f
        textPaint.color = textPrimary
        textPaint.textSize = 27f * s
        textPaint.textAlign = Paint.Align.CENTER
        val headline = if (status == ConnectionStatus.CONNECTING) {
            "Connecting to Comma 4 ($ip)..."
        } else {
            "Waiting for Comma 4 telemetry..."
        }
        canvas.drawText(headline, cx, cy, textPaint)

        labelPaint.color = textMuted
        labelPaint.textSize = 18.5f * s
        labelPaint.textAlign = Paint.Align.CENTER
        canvas.drawText("Connect Comma 4 to phone Wi-Fi hotspot (auto-discovers UDP :8766)", cx, cy + 38f * s, labelPaint)
        canvas.drawText("Swipe left/right or tap tabs above to switch views", cx, cy + 68f * s, labelPaint)
    }

    // -------------------------------------------------------------------------
    // TAB 1: COMMA 4
    // -------------------------------------------------------------------------
    private fun drawCommaTab(
        canvas: Canvas,
        x: Float,
        y: Float,
        w: Float,
        h: Float,
        cur: TelemetryFrame,
        history: List<TelemetryFrame>,
        s: Float
    ) {
        val gap = 6f * s
        val stripH = (h * 0.21f).coerceIn(58f * s, 84f * s)
        drawCommaMetricStrip(canvas, x, y, w, stripH, cur, s)

        val graphsTop = y + stripH + gap
        val graphsH = h - stripH - gap
        val g1H = (graphsH - gap) * 0.51f
        val g2H = graphsH - gap - g1H

        drawLongitudinalGraph(canvas, x, graphsTop, w, g1H, cur, history, s)
        drawBlendfulGraph(canvas, x, graphsTop + g1H + gap, w, g2H, cur, history, s)
    }

    private fun drawCommaMetricStrip(
        canvas: Canvas,
        x: Float,
        y: Float,
        w: Float,
        h: Float,
        cur: TelemetryFrame,
        s: Float
    ) {
        val gap = 6f * s
        val col1W = w * 0.21f
        val col2W = w * 0.20f
        val col3W = w * 0.16f
        val col4W = w - col1W - col2W - col3W - gap * 3f

        drawCard(canvas, x, y, x + col1W, y + h, 9f * s)
        drawMetricLabelValue(
            canvas, x, y, col1W, h,
            "SPEED", "${cur.car.vMph.roundToInt()}", "mph", textPrimary, s
        )

        val x2 = x + col1W + gap
        drawCard(canvas, x2, y, x2 + col2W, y + h, 9f * s)
        val cruiseStr = if (cur.comma.vCruise > 0f) "${cur.comma.vCruise.roundToInt()}" else "--"
        val tgtStr = if (cur.comma.vTarget > 0f && abs(cur.comma.vTarget - cur.comma.vCruise) >= 1.5f) {
            "→${cur.comma.vTarget.roundToInt()}"
        } else "set"
        drawMetricLabelValue(canvas, x2, y, col2W, h, "CRUISE", cruiseStr, tgtStr, cyan, s)

        val x3 = x2 + col2W + gap
        drawCard(canvas, x3, y, x3 + col3W, y + h, 9f * s)
        val isCam = cur.comma.slSrc == "camera"
        val isStrict = cur.zones.activeName.isNotBlank() && !cur.zones.snoozed
        val sl = cur.comma.speedLimit
        val signH = h - 8f * s
        val signW = (signH * 0.90f).coerceAtMost(col3W - 10f * s)
        val sx = x3 + (col3W - signW) * 0.5f
        val sy = y + 4f * s

        if (sl > 0) {
            if (isStrict) {
                rectF.set(sx - 2.6f * s, sy - 2.6f * s, sx + signW + 2.6f * s, sy + signH + 2.6f * s)
                strokePaint.color = red
                strokePaint.strokeWidth = 3.6f * s
                canvas.drawRoundRect(rectF, 7.5f * s, 7.5f * s, strokePaint)
            }
            rectF.set(sx, sy, sx + signW, sy + signH)
            fillPaint.color = Color.WHITE
            canvas.drawRoundRect(rectF, 6f * s, 6f * s, fillPaint)
            strokePaint.color = when {
                isStrict -> red
                isCam -> amber
                else -> Color.rgb(30, 41, 59)
            }
            strokePaint.strokeWidth = if (isStrict || isCam) 3.4f * s else 2f * s
            canvas.drawRoundRect(rectF, 6f * s, 6f * s, strokePaint)

            textPaint.color = if (isStrict) Color.rgb(220, 38, 38) else Color.BLACK
            textPaint.textAlign = Paint.Align.CENTER
            textPaint.textSize = 10.5f * s
            val hdr = when {
                isStrict -> "STRICT"
                isCam -> "CAM"
                else -> "LIMIT"
            }
            canvas.drawText(hdr, sx + signW * 0.5f, sy + 14f * s, textPaint)

            val over10 = cur.car.vMph >= (sl + 10)
            textPaint.color = if (over10) Color.rgb(220, 38, 38) else Color.BLACK
            textPaint.textSize = (signH * 0.56f).coerceAtMost(38f * s)
            canvas.drawText("$sl", sx + signW * 0.5f, sy + signH - 7f * s, textPaint)
        } else {
            drawMetricLabelValue(canvas, x3, y, col3W, h, "LIMIT", "--", "", textMuted, s)
        }

        val x4 = x3 + col3W + gap
        drawCard(canvas, x4, y, x4 + col4W, y + h, 9f * s)
        val lim = cur.comma.limiter
        val limColor = when {
            lim == "ES Guard" || lim.startsWith("Strict") -> red
            lim == "Nav Turn" || lim == "SCC-Vision" || lim == "SCC-Map" || lim == "Speed Limit" -> amber
            lim == "Lead Car" -> orange
            lim == "E2E Model" -> violet
            lim == "Cruise" -> cyan
            lim == "Stock ACC" -> green
            else -> textMuted
        }
        labelPaint.color = textMuted
        labelPaint.textSize = 14.5f * s
        labelPaint.textAlign = Paint.Align.LEFT
        canvas.drawText("SPEED LIMITER", x4 + 12f * s, y + 20f * s, labelPaint)

        textPaint.color = limColor
        textPaint.textSize = (h * 0.48f).coerceIn(24f * s, 38f * s)
        textPaint.textAlign = Paint.Align.LEFT
        canvas.drawText(lim, x4 + 12f * s, y + h - 10f * s, textPaint)

        val navBadge = if (cur.comma.navManeuver != "none" && cur.comma.navDistM > 0f) {
            val arrow = when (cur.comma.navManeuver) {
                "turn_left", "ramp_left", "keep_left" -> "↰"
                "turn_right", "ramp_right", "keep_right" -> "↱"
                "roundabout" -> "↻"
                "uturn" -> "↶"
                else -> "↑"
            }
            val forkTag = when (cur.comma.navFork) {
                "keepLeft" -> " L-BIAS"
                "keepRight" -> " R-BIAS"
                else -> ""
            }
            String.format("%s %.0fm%s", arrow, cur.comma.navDistM, forkTag)
        } else ""

        if (navBadge.isNotBlank()) {
            labelPaint.color = if (cur.comma.navSlowing || cur.comma.navFork != "none") amber else cyan
            labelPaint.textSize = 15.5f * s
            labelPaint.textAlign = Paint.Align.RIGHT
            canvas.drawText(navBadge, x4 + col4W - 10f * s, y + 20f * s, labelPaint)
        } else if (cur.comma.lead) {
            labelPaint.color = if (cur.comma.leadS in 0.1f..1.5f) amber else textMuted
            labelPaint.textSize = 15.5f * s
            labelPaint.textAlign = Paint.Align.RIGHT
            canvas.drawText(
                String.format("Lead %.0fm (%.1fs)", cur.comma.leadM, cur.comma.leadS),
                x4 + col4W - 10f * s,
                y + 20f * s,
                labelPaint
            )
        }
    }

    private fun drawLongitudinalGraph(
        canvas: Canvas,
        x: Float,
        y: Float,
        w: Float,
        h: Float,
        cur: TelemetryFrame,
        history: List<TelemetryFrame>,
        s: Float
    ) {
        drawCard(canvas, x, y, x + w, y + h, 9f * s)

        val topPad = 31f * s
        val compact = w < 520f
        val iconW = (if (compact) 42f else 54f) * s
        textPaint.color = textPrimary
        textPaint.textSize = (if (compact) 15f else 16.5f) * s
        textPaint.textAlign = Paint.Align.LEFT
        canvas.drawText(if (compact) "THR & BRK" else "THROTTLE & BRAKE (OP vs ES)", x + 12f * s, y + 22f * s, textPaint)

        val opThrPct = ((cur.comma.opThr - ASCENT_THR_NEUTRAL).coerceAtLeast(0f) * 100f / ASCENT_THR_SPAN).coerceIn(0f, 100f)
        val esThrPct = ((cur.comma.esThr - ASCENT_THR_NEUTRAL).coerceAtLeast(0f) * 100f / ASCENT_THR_SPAN).coerceIn(0f, 100f)
        val opBrkPct = (cur.comma.opBrk * 100f / ASCENT_BRK_MAX).coerceIn(0f, 100f)
        val esBrkPct = (cur.comma.esBrk * 100f / ASCENT_BRK_MAX).coerceIn(0f, 100f)

        textPaint.textSize = 16f * s
        textPaint.textAlign = Paint.Align.RIGHT
        val rx = x + w - 12f * s
        textPaint.color = red
        val brkTxt = String.format("Brk %.0f%% (ES %.0f%%)", opBrkPct, esBrkPct)
        canvas.drawText(brkTxt, rx, y + 22f * s, textPaint)
        val brkW = textPaint.measureText(brkTxt)

        textPaint.color = cyan
        canvas.drawText(
            String.format("Thr %.0f%% (ES %.0f%%)  |  ", opThrPct, esThrPct),
            rx - brkW,
            y + 22f * s,
            textPaint
        )

        val gy = y + topPad
        val gh = (h - topPad - 8f * s).coerceAtLeast(28f)
        // Left representative icon: Gas/Brake Pedal
        drawPedalIcon(canvas, x + iconW * 0.52f, gy + gh * 0.5f, min(iconW * 0.42f, gh * 0.38f), opThrPct > 2f, opBrkPct > 2f, s)

        val gx = x + iconW
        val gw = w - iconW - 12f * s
        val midY = gy + gh * 0.52f

        if (history.size >= 2) {
            drawLimiterShading(canvas, gx, gy, gw, gh, history, s)
        }

        strokePaint.color = gridColor
        strokePaint.strokeWidth = 1.3f * s
        canvas.drawLine(gx, midY, gx + gw, midY, strokePaint)
        canvas.drawLine(gx, gy, gx + gw, gy, strokePaint)
        canvas.drawLine(gx, gy + gh, gx + gw, gy + gh, strokePaint)

        labelPaint.textSize = 12.5f * s
        labelPaint.textAlign = Paint.Align.LEFT
        labelPaint.color = Color.argb(185, 56, 189, 248)
        canvas.drawText("GAS", gx + 4f * s, gy + 15f * s, labelPaint)
        labelPaint.color = Color.argb(185, 239, 68, 68)
        canvas.drawText("BRK", gx + 4f * s, gy + gh - 4f * s, labelPaint)

        if (history.size < 2) return
        val maxPts = 300
        val count = history.size
        val stepX = gw / (maxPts - 1).toFloat()
        val startIdx = maxPts - count

        pathA.reset()
        pathB.reset()
        pathC.reset()
        pathD.reset()

        for (i in 0 until count) {
            val f = history[i].comma
            val px = gx + (startIdx + i) * stepX
            val opT = ((f.opThr - ASCENT_THR_NEUTRAL).coerceAtLeast(0f) / ASCENT_THR_SPAN).coerceIn(0f, 1f)
            val esT = ((f.esThr - ASCENT_THR_NEUTRAL).coerceAtLeast(0f) / ASCENT_THR_SPAN).coerceIn(0f, 1f)
            val opB = (f.opBrk / ASCENT_BRK_MAX).coerceIn(0f, 1f)
            val esB = (f.esBrk / ASCENT_BRK_MAX).coerceIn(0f, 1f)

            val yOpT = midY - opT * (midY - gy - 3f * s)
            val yEsT = midY - esT * (midY - gy - 3f * s)
            val yOpB = midY + opB * (gy + gh - midY - 3f * s)
            val yEsB = midY + esB * (gy + gh - midY - 3f * s)

            if (i == 0) {
                pathA.moveTo(px, yOpT)
                pathB.moveTo(px, yEsT)
                pathC.moveTo(px, yOpB)
                pathD.moveTo(px, yEsB)
            } else {
                pathA.lineTo(px, yOpT)
                pathB.lineTo(px, yEsT)
                pathC.lineTo(px, yOpB)
                pathD.lineTo(px, yEsB)
            }
        }

        dashedPaint.strokeWidth = 2.6f * s
        dashedPaint.color = amber
        canvas.drawPath(pathB, dashedPaint)
        dashedPaint.color = orange
        canvas.drawPath(pathD, dashedPaint)

        strokePaint.strokeWidth = 3.2f * s
        strokePaint.color = cyan
        canvas.drawPath(pathA, strokePaint)
        strokePaint.color = red
        canvas.drawPath(pathC, strokePaint)
    }

    private fun drawBlendfulGraph(
        canvas: Canvas,
        x: Float,
        y: Float,
        w: Float,
        h: Float,
        cur: TelemetryFrame,
        history: List<TelemetryFrame>,
        s: Float
    ) {
        drawCard(canvas, x, y, x + w, y + h, 9f * s)

        val topPad = 31f * s
        val compact = w < 520f
        val iconW = (if (compact) 42f else 54f) * s
        textPaint.color = textPrimary
        textPaint.textSize = (if (compact) 15f else 16.5f) * s
        textPaint.textAlign = Paint.Align.LEFT
        canvas.drawText(if (compact) "MODEL vs BLENDFUL" else "MODEL vs BLENDFUL LAT ACCEL", x + 12f * s, y + 22f * s, textPaint)

        val bfOn = cur.comma.bfTrust > 1f || abs(cur.comma.bfLat) > 0.01f
        textPaint.textSize = 16f * s
        textPaint.textAlign = Paint.Align.RIGHT
        val rx = x + w - 12f * s
        val trqStr = String.format("Trq %.0f%%%s", cur.comma.steerTrq, if (cur.comma.steerSat) " SAT" else "")
        textPaint.color = if (cur.comma.steerSat) red else textMuted
        canvas.drawText(trqStr, rx, y + 22f * s, textPaint)
        val trqW = textPaint.measureText(trqStr)

        val bfStr = when {
            cur.comma.bfAround -> "GOING AROUND  |  "
            bfOn -> String.format("Blendful %.0f%% (Δ%+.2f)  |  ", cur.comma.bfTrust, cur.comma.bfLat)
            else -> "Blendful OFF  |  "
        }
        textPaint.color = when {
            cur.comma.bfAround -> amber
            bfOn -> cyan
            else -> textMuted
        }
        canvas.drawText(bfStr, rx - trqW, y + 22f * s, textPaint)

        val gy = y + topPad
        val gh = (h - topPad - 8f * s).coerceAtLeast(28f)
        // Left representative icon: Steering Wheel (rotates live with steer angle!)
        drawSteeringWheelIcon(
            canvas,
            x + iconW * 0.52f,
            gy + gh * 0.5f,
            min(iconW * 0.40f, gh * 0.38f),
            cur.car.steerDeg,
            cur.comma.latActive,
            s
        )

        val laneBoxW = (if (compact) 56f else 74f) * s
        val laneGap = 8f * s
        val gx = x + iconW
        val gw = (w - iconW - laneBoxW - laneGap - 10f * s).coerceAtLeast(80f)
        val laneBoxX = gx + gw + laneGap
        val midY = gy + gh * 0.5f

        drawLaneMiniGauge(canvas, laneBoxX, gy, laneBoxW, gh, cur.comma, bfOn, s)

        strokePaint.color = gridColor
        strokePaint.strokeWidth = 1.3f * s
        canvas.drawLine(gx, midY, gx + gw, midY, strokePaint)
        canvas.drawLine(gx, gy, gx + gw, gy, strokePaint)
        canvas.drawLine(gx, gy + gh, gx + gw, gy + gh, strokePaint)

        labelPaint.textSize = 11.5f * s
        labelPaint.textAlign = Paint.Align.LEFT
        labelPaint.color = Color.argb(150, 168, 184, 206)
        canvas.drawText("R", gx + 4f * s, gy + 13f * s, labelPaint)
        canvas.drawText("L", gx + 4f * s, gy + gh - 4f * s, labelPaint)
        labelPaint.color = Color.argb(200, 192, 132, 252)
        canvas.drawText("LANE", gx + 17f * s, gy + gh - 4f * s, labelPaint)

        if (history.size < 2) return
        val maxLat = 2.6f
        val maxMeters = 2.6f
        val maxPts = 300
        val count = history.size
        val stepX = gw / (maxPts - 1).toFloat()
        val startIdx = maxPts - count

        pathA.reset()
        pathB.reset()
        pathC.reset()
        pathD.reset()
        pathE.reset()
        pathF.reset()

        var laneEdgeOpen = false
        var lanePosOpen = false

        for (i in 0 until count) {
            val f = history[i].comma
            val px = gx + (startIdx + i) * stepX
            val yMod = midY - (f.modLat / maxLat).coerceIn(-1f, 1f) * (gh * 0.46f)
            val yComb = midY - (f.combLat / maxLat).coerceIn(-1f, 1f) * (gh * 0.46f)
            val yAct = midY - (f.actLat / maxLat).coerceIn(-1f, 1f) * (gh * 0.46f)

            if (f.laneW >= 1.8f) {
                val halfM = (f.laneW * 0.5f / maxMeters).coerceIn(0f, 1f) * (gh * 0.46f)
                val yREdge = midY - halfM
                val yLEdge = midY + halfM
                fillPaint.color = Color.argb(18, 226, 232, 240)
                val rx0 = (px - stepX * 0.5f).coerceAtLeast(gx)
                val rx1 = (px + stepX * 0.5f).coerceAtMost(gx + gw)
                canvas.drawRect(rx0, yREdge, rx1, yLEdge, fillPaint)
                if (!laneEdgeOpen) {
                    pathE.moveTo(px, yREdge)
                    pathF.moveTo(px, yLEdge)
                    laneEdgeOpen = true
                } else {
                    pathE.lineTo(px, yREdge)
                    pathF.lineTo(px, yLEdge)
                }
            } else {
                laneEdgeOpen = false
            }

            if (f.laneValid) {
                val yPos = midY - (f.lanePos / maxMeters).coerceIn(-1f, 1f) * (gh * 0.46f)
                if (!lanePosOpen) {
                    pathD.moveTo(px, yPos)
                    lanePosOpen = true
                } else {
                    pathD.lineTo(px, yPos)
                }
            } else {
                lanePosOpen = false
            }

            if (abs(f.bfLat) > 0.02f) {
                fillPaint.color = cyanFill
                canvas.drawRect(px - stepX * 0.5f, min(yMod, yComb), px + stepX * 0.5f, max(yMod, yComb), fillPaint)
            }

            if (i == 0) {
                pathA.moveTo(px, yMod)
                pathB.moveTo(px, yComb)
                pathC.moveTo(px, yAct)
            } else {
                pathA.lineTo(px, yMod)
                pathB.lineTo(px, yComb)
                pathC.lineTo(px, yAct)
            }
        }

        // Subtle lane-width corridor edges (dashed faint white)
        dashedPaint.strokeWidth = 1.4f * s
        dashedPaint.color = Color.argb(115, 226, 232, 240)
        canvas.drawPath(pathE, dashedPaint)
        canvas.drawPath(pathF, dashedPaint)

        // Car position within lane (violet)
        strokePaint.strokeWidth = 2.4f * s
        strokePaint.color = violet
        canvas.drawPath(pathD, strokePaint)

        dashedPaint.strokeWidth = 2.6f * s
        dashedPaint.color = amber
        canvas.drawPath(pathA, dashedPaint)

        strokePaint.strokeWidth = 2.2f * s
        strokePaint.color = green
        canvas.drawPath(pathC, strokePaint)

        strokePaint.strokeWidth = 3.2f * s
        strokePaint.color = cyan
        canvas.drawPath(pathB, strokePaint)
    }

    private fun drawLaneMiniGauge(
        canvas: Canvas,
        x: Float,
        y: Float,
        w: Float,
        h: Float,
        comma: CommaTelemetry,
        bfOn: Boolean,
        s: Float
    ) {
        rectF.set(x, y, x + w, y + h)
        fillPaint.color = Color.rgb(14, 20, 31)
        canvas.drawRoundRect(rectF, 7f * s, 7f * s, fillPaint)
        strokePaint.color = cardBorder
        strokePaint.strokeWidth = 1.2f * s
        canvas.drawRoundRect(rectF, 7f * s, 7f * s, strokePaint)

        val cx = x + w * 0.5f
        val hasWidth = comma.laneW >= 1.8f

        // Top: lane width in meters
        textPaint.textAlign = Paint.Align.CENTER
        textPaint.textSize = 12f * s
        textPaint.color = if (hasWidth) textPrimary else textMuted
        val wTxt = if (hasWidth) String.format("%.1fm", comma.laneW) else "--"
        canvas.drawText(wTxt, cx, y + 13.5f * s, textPaint)

        // Middle: top-down lane lines & proportional car silhouette
        val laneTop = y + 18f * s
        val laneBot = y + h - 18f * s
        val laneH = (laneBot - laneTop).coerceAtLeast(16f)
        val innerW = (w - 10f * s).coerceAtLeast(24f)
        val maxSpanM = 4.4f
        val effW = if (hasWidth) comma.laneW.coerceIn(2.0f, maxSpanM) else 3.3f
        val halfLanePx = (effW * 0.5f / (maxSpanM * 0.5f)) * (innerW * 0.5f)

        // Faint road fill between lane lines
        fillPaint.color = if (hasWidth) Color.argb(26, 148, 163, 184) else Color.argb(12, 148, 163, 184)
        canvas.drawRect(cx - halfLanePx, laneTop, cx + halfLanePx, laneBot, fillPaint)

        // Center dashed tick
        dashedPaint.strokeWidth = 1.1f * s
        dashedPaint.color = Color.argb(90, 148, 163, 184)
        canvas.drawLine(cx, laneTop + 2f * s, cx, laneBot - 2f * s, dashedPaint)

        // Left & right lane edges (amber left when Blendful double-yellow active)
        strokePaint.strokeWidth = 2.2f * s
        strokePaint.color = if (hasWidth) (if (bfOn) amber else Color.rgb(226, 232, 240)) else Color.argb(80, 148, 163, 184)
        canvas.drawLine(cx - halfLanePx, laneTop, cx - halfLanePx, laneBot, strokePaint)
        strokePaint.color = if (hasWidth) Color.rgb(226, 232, 240) else Color.argb(80, 148, 163, 184)
        canvas.drawLine(cx + halfLanePx, laneTop, cx + halfLanePx, laneBot, strokePaint)

        // Proportional 1.93 m Ascent body shifted by lanePos (+ right, - left)
        val carW = ((ASCENT_WIDTH_M / maxSpanM) * innerW).coerceIn(10f * s, innerW * 0.72f)
        val carH = (laneH * 0.68f).coerceIn(12f * s, 28f * s)
        val posM = if (comma.laneValid) comma.lanePos else 0f
        val offsetPx = (posM / (maxSpanM * 0.5f)).coerceIn(-0.92f, 0.92f) * (innerW * 0.5f)
        val marginM = if (comma.laneValid && hasWidth) (comma.laneW * 0.5f - abs(posM) - ASCENT_WIDTH_M * 0.5f) else 1.0f
        val carCol = when {
            !comma.laneValid -> Color.argb(120, 148, 163, 184)
            marginM <= 0.05f -> red
            marginM <= 0.25f -> amber
            else -> violet
        }
        val carCx = cx + offsetPx
        val carCy = laneTop + laneH * 0.5f
        rectF.set(carCx - carW * 0.5f, carCy - carH * 0.5f, carCx + carW * 0.5f, carCy + carH * 0.5f)
        fillPaint.color = carCol
        canvas.drawRoundRect(rectF, 3.5f * s, 3.5f * s, fillPaint)

        // Bottom: lateral position within lane
        labelPaint.textAlign = Paint.Align.CENTER
        labelPaint.textSize = 11.5f * s
        val posTxt = when {
            !comma.laneValid -> "NO LANE"
            abs(posM) < 0.05f -> "CTR"
            posM > 0f -> String.format("R%.2f", posM)
            else -> String.format("L%.2f", abs(posM))
        }
        labelPaint.color = if (!comma.laneValid) textMuted else carCol
        canvas.drawText(posTxt, cx, y + h - 4f * s, labelPaint)
    }

    private fun drawLimiterShading(
        canvas: Canvas,
        gx: Float,
        gy: Float,
        gw: Float,
        gh: Float,
        history: List<TelemetryFrame>,
        s: Float
    ) {
        val maxPts = 300
        val count = history.size
        if (count < 2) return
        val stepX = gw / (maxPts - 1).toFloat()
        val startIdx = maxPts - count

        var runShade = LimiterShade.NONE
        var runStart = 0
        fun flushShadeRun(endExclusive: Int) {
            if (runShade == LimiterShade.NONE || endExclusive <= runStart) return
            val rx0 = (gx + (startIdx + runStart) * stepX - stepX * 0.5f).coerceIn(gx, gx + gw)
            val rx1 = (gx + (startIdx + endExclusive - 1) * stepX + stepX * 0.5f).coerceIn(gx, gx + gw)
            if (rx1 <= rx0) return
            fillPaint.color = limiterShadeFillColor(runShade)
            canvas.drawRect(rx0, gy, rx1, gy + gh, fillPaint)
            fillPaint.color = limiterShadeEdgeColor(runShade)
            canvas.drawRect(rx0, gy, rx1, gy + 3f * s, fillPaint)
        }
        for (i in 0 until count) {
            val f = history[i].comma
            val sh = resolveLimiterShade(f.limiter, f.esGuard, f.esAeb)
            if (sh != runShade) {
                flushShadeRun(i)
                runShade = sh
                runStart = i
            }
        }
        flushShadeRun(count)
    }

    // -------------------------------------------------------------------------
    // TAB 2: SPEED & ACCEL (Speed vs Target/Limit/Cruise + aTarget vs aEgo + Grade)
    // -------------------------------------------------------------------------
    private fun drawSpeedTab(
        canvas: Canvas,
        x: Float,
        y: Float,
        w: Float,
        h: Float,
        cur: TelemetryFrame,
        history: List<TelemetryFrame>,
        s: Float
    ) {
        val gap = 6f * s
        val g1H = (h - gap) * 0.52f
        val g2H = h - gap - g1H
        drawSpeedProfileGraph(canvas, x, y, w, g1H, cur, history, s)
        drawAccelGradeGraph(canvas, x, y + g1H + gap, w, g2H, cur, history, s)
    }

    private fun drawSpeedProfileGraph(
        canvas: Canvas,
        x: Float,
        y: Float,
        w: Float,
        h: Float,
        cur: TelemetryFrame,
        history: List<TelemetryFrame>,
        s: Float
    ) {
        drawCard(canvas, x, y, x + w, y + h, 9f * s)
        val topPad = 31f * s
        val compact = w < 520f
        val iconW = (if (compact) 42f else 54f) * s

        textPaint.color = textPrimary
        textPaint.textSize = (if (compact) 15f else 16.5f) * s
        textPaint.textAlign = Paint.Align.LEFT
        canvas.drawText(if (compact) "SPEED vs TGT" else "SPEED vs TARGET / LIMIT (30s)", x + 12f * s, y + 22f * s, textPaint)

        textPaint.textSize = 15.5f * s
        textPaint.textAlign = Paint.Align.RIGHT
        var rx = x + w - 12f * s

        val limTxt = if (cur.comma.speedLimit > 0) "Lim ${cur.comma.speedLimit}" else "Lim --"
        textPaint.color = red
        canvas.drawText(limTxt, rx, y + 22f * s, textPaint)
        rx -= textPaint.measureText(limTxt) + 10f * s

        val crsTxt = if (cur.comma.vCruise > 0f) "Crs ${cur.comma.vCruise.roundToInt()}  |" else "Crs --  |"
        textPaint.color = green
        canvas.drawText(crsTxt, rx, y + 22f * s, textPaint)
        rx -= textPaint.measureText(crsTxt) + 10f * s

        val tgtTxt = if (cur.comma.vTarget > 0f) "Tgt ${cur.comma.vTarget.roundToInt()}  |" else "Tgt --  |"
        textPaint.color = amber
        canvas.drawText(tgtTxt, rx, y + 22f * s, textPaint)
        rx -= textPaint.measureText(tgtTxt) + 10f * s

        val vTxt = "v ${cur.car.vMph.roundToInt()}  |"
        textPaint.color = cyan
        canvas.drawText(vTxt, rx, y + 22f * s, textPaint)

        val gy = y + topPad
        val gh = (h - topPad - 8f * s).coerceAtLeast(32f)
        drawSpeedIcon(canvas, x + iconW * 0.52f, gy + gh * 0.5f, min(iconW * 0.40f, gh * 0.36f), cur.car.vMph, s)

        val gx = x + iconW
        val gw = w - iconW - 12f * s

        if (history.size >= 2) {
            drawLimiterShading(canvas, gx, gy, gw, gh, history, s)
        }

        // Dynamic Y scale covering vEgo, vTarget, vCruise, speedLimit cleanly
        var lo = 100f
        var hi = 25f
        for (fr in history) {
            val v = fr.car.vMph
            lo = min(lo, v); hi = max(hi, v)
            if (fr.comma.vTarget > 1f) { lo = min(lo, fr.comma.vTarget); hi = max(hi, fr.comma.vTarget) }
            if (fr.comma.vCruise > 1f) { lo = min(lo, fr.comma.vCruise); hi = max(hi, fr.comma.vCruise) }
            if (fr.comma.speedLimit > 0) { lo = min(lo, fr.comma.speedLimit.toFloat()); hi = max(hi, fr.comma.speedLimit.toFloat()) }
        }
        val minV = ((lo - 6f) / 5f).toInt().coerceAtLeast(0) * 5f
        val maxV = (((hi + 6f) / 5f).toInt() + 1) * 5f
        val spanV = (maxV - minV).coerceAtLeast(15f)
        val midV = minV + spanV * 0.5f

        strokePaint.color = gridColor
        strokePaint.strokeWidth = 1.3f * s
        canvas.drawLine(gx, gy, gx + gw, gy, strokePaint)
        canvas.drawLine(gx, gy + gh * 0.5f, gx + gw, gy + gh * 0.5f, strokePaint)
        canvas.drawLine(gx, gy + gh, gx + gw, gy + gh, strokePaint)

        labelPaint.textSize = 11.5f * s
        labelPaint.textAlign = Paint.Align.RIGHT
        labelPaint.color = textMuted
        canvas.drawText("${(minV + spanV).roundToInt()}", gx + gw - 3f * s, gy + 13f * s, labelPaint)
        canvas.drawText("${midV.roundToInt()}", gx + gw - 3f * s, gy + gh * 0.5f - 3f * s, labelPaint)
        canvas.drawText("${minV.roundToInt()}", gx + gw - 3f * s, gy + gh - 3f * s, labelPaint)

        if (history.size < 2) return
        val maxPts = 300
        val count = history.size
        val stepX = gw / (maxPts - 1).toFloat()
        val startIdx = maxPts - count

        pathA.reset() // vEgo (cyan)
        pathB.reset() // vTarget (amber dashed)
        pathC.reset() // vCruise (green)
        pathD.reset() // speedLimit (red dashed)
        var tgtOpen = false
        var crsOpen = false
        var limOpen = false

        fun yForV(v: Float): Float = gy + gh - ((v - minV) / spanV).coerceIn(0f, 1f) * gh

        for (i in 0 until count) {
            val fr = history[i]
            val px = gx + (startIdx + i) * stepX
            val yV = yForV(fr.car.vMph)
            if (i == 0) pathA.moveTo(px, yV) else pathA.lineTo(px, yV)

            if (fr.comma.vTarget > 1f) {
                val yt = yForV(fr.comma.vTarget)
                if (!tgtOpen) { pathB.moveTo(px, yt); tgtOpen = true } else pathB.lineTo(px, yt)
            } else tgtOpen = false

            if (fr.comma.vCruise > 1f) {
                val yc = yForV(fr.comma.vCruise)
                if (!crsOpen) { pathC.moveTo(px, yc); crsOpen = true } else pathC.lineTo(px, yc)
            } else crsOpen = false

            if (fr.comma.speedLimit > 0) {
                val yl = yForV(fr.comma.speedLimit.toFloat())
                if (!limOpen) { pathD.moveTo(px, yl); limOpen = true } else pathD.lineTo(px, yl)
            } else limOpen = false
        }

        strokePaint.strokeWidth = 1.9f * s
        strokePaint.color = Color.argb(180, 34, 197, 94)
        canvas.drawPath(pathC, strokePaint)

        dashedPaint.strokeWidth = 2.0f * s
        dashedPaint.color = Color.argb(210, 239, 68, 68)
        canvas.drawPath(pathD, dashedPaint)

        dashedPaint.strokeWidth = 2.8f * s
        dashedPaint.color = amber
        canvas.drawPath(pathB, dashedPaint)

        strokePaint.strokeWidth = 3.2f * s
        strokePaint.color = cyan
        canvas.drawPath(pathA, strokePaint)
    }

    private fun drawAccelGradeGraph(
        canvas: Canvas,
        x: Float,
        y: Float,
        w: Float,
        h: Float,
        cur: TelemetryFrame,
        history: List<TelemetryFrame>,
        s: Float
    ) {
        drawCard(canvas, x, y, x + w, y + h, 9f * s)
        val topPad = 31f * s
        val compact = w < 520f
        val iconW = (if (compact) 42f else 54f) * s

        textPaint.color = textPrimary
        textPaint.textSize = (if (compact) 15f else 16.5f) * s
        textPaint.textAlign = Paint.Align.LEFT
        canvas.drawText(if (compact) "ACCEL & GRADE" else "ACCEL (aTarget vs aEgo) & GRADE", x + 12f * s, y + 22f * s, textPaint)

        textPaint.textSize = 15.5f * s
        textPaint.textAlign = Paint.Align.RIGHT
        var rx = x + w - 12f * s

        val gTxt = String.format("Grade %+.1f%%", cur.car.gradePct)
        textPaint.color = violet
        canvas.drawText(gTxt, rx, y + 22f * s, textPaint)
        rx -= textPaint.measureText(gTxt) + 10f * s

        val aeTxt = String.format("aE %+.2f  |", cur.car.aEgo)
        textPaint.color = cyan
        canvas.drawText(aeTxt, rx, y + 22f * s, textPaint)
        rx -= textPaint.measureText(aeTxt) + 10f * s

        val atTxt = String.format("aT %+.2f  |", cur.comma.aTarget)
        textPaint.color = amber
        canvas.drawText(atTxt, rx, y + 22f * s, textPaint)

        val gy = y + topPad
        val gh = (h - topPad - 8f * s).coerceAtLeast(32f)
        drawSlopeIcon(canvas, x + iconW * 0.52f, gy + gh * 0.5f, min(iconW * 0.40f, gh * 0.36f), cur.car.gradePct, s)

        val gx = x + iconW
        val gw = w - iconW - 12f * s
        val midY = gy + gh * 0.5f

        strokePaint.color = gridColor
        strokePaint.strokeWidth = 1.3f * s
        canvas.drawLine(gx, gy, gx + gw, gy, strokePaint)
        canvas.drawLine(gx, midY, gx + gw, midY, strokePaint)
        canvas.drawLine(gx, gy + gh, gx + gw, gy + gh, strokePaint)

        labelPaint.textSize = 11.5f * s
        labelPaint.textAlign = Paint.Align.LEFT
        labelPaint.color = textMuted
        canvas.drawText("+2.5", gx + 4f * s, gy + 12f * s, labelPaint)
        canvas.drawText("-2.5", gx + 4f * s, gy + gh - 3f * s, labelPaint)
        labelPaint.textAlign = Paint.Align.RIGHT
        labelPaint.color = violet
        canvas.drawText("+10%", gx + gw - 3f * s, gy + 12f * s, labelPaint)
        canvas.drawText("-10%", gx + gw - 3f * s, gy + gh - 3f * s, labelPaint)

        if (history.size < 2) return
        val maxA = 2.5f
        val maxGrade = 10.0f
        val maxPts = 300
        val count = history.size
        val stepX = gw / (maxPts - 1).toFloat()
        val startIdx = maxPts - count

        pathA.reset() // aEgo (cyan)
        pathB.reset() // aTarget (amber dashed)
        pathC.reset() // gradePct (violet)

        for (i in 0 until count) {
            val fr = history[i]
            val px = gx + (startIdx + i) * stepX
            val yAe = midY - (fr.car.aEgo / maxA).coerceIn(-1f, 1f) * (gh * 0.46f)
            val yAt = midY - (fr.comma.aTarget / maxA).coerceIn(-1f, 1f) * (gh * 0.46f)
            val yGr = midY - (fr.car.gradePct / maxGrade).coerceIn(-1f, 1f) * (gh * 0.46f)

            // Subtle road grade fill (uphill green-tint, downhill orange-tint)
            if (abs(fr.car.gradePct) >= 0.4f) {
                fillPaint.color = if (fr.car.gradePct > 0f) Color.argb(30, 34, 197, 94) else Color.argb(32, 251, 146, 60)
                val rx0 = (px - stepX * 0.5f).coerceAtLeast(gx)
                val rx1 = (px + stepX * 0.5f).coerceAtMost(gx + gw)
                canvas.drawRect(rx0, min(midY, yGr), rx1, max(midY, yGr), fillPaint)
            }

            if (i == 0) {
                pathA.moveTo(px, yAe)
                pathB.moveTo(px, yAt)
                pathC.moveTo(px, yGr)
            } else {
                pathA.lineTo(px, yAe)
                pathB.lineTo(px, yAt)
                pathC.lineTo(px, yGr)
            }
        }

        strokePaint.strokeWidth = 2.0f * s
        strokePaint.color = violet
        canvas.drawPath(pathC, strokePaint)

        dashedPaint.strokeWidth = 2.8f * s
        dashedPaint.color = amber
        canvas.drawPath(pathB, dashedPaint)

        strokePaint.strokeWidth = 3.2f * s
        strokePaint.color = cyan
        canvas.drawPath(pathA, strokePaint)
    }

    // -------------------------------------------------------------------------
    // TAB 3: CAR / CVT
    // -------------------------------------------------------------------------
    private fun drawCarTab(
        canvas: Canvas,
        x: Float,
        y: Float,
        w: Float,
        h: Float,
        cur: TelemetryFrame,
        history: List<TelemetryFrame>,
        thermalHistory: List<ThermalSample>,
        s: Float
    ) {
        val gap = 6f * s
        val row1H = (h * 0.28f).coerceIn(70f * s, 98f * s)
        val row2H = (h * 0.23f).coerceIn(58f * s, 84f * s)
        val colW = (w - gap * 2f) / 3f

        val oilTrend = thermalHistory.mapNotNull { it.oilF }
        val cvtTrend = thermalHistory.mapNotNull { it.cvtF }
        val cltTrend = thermalHistory.mapNotNull { it.coolantF }

        drawTempCard(canvas, x, y, colW, row1H, "ENGINE OIL", cur.car.oilF, 140f, 225f, 245f, oilTrend, s)
        drawTempCard(canvas, x + colW + gap, y, colW, row1H, "CVT FLUID", cur.car.cvtF, 95f, 200f, 225f, cvtTrend, s)
        drawTempCard(canvas, x + (colW + gap) * 2f, y, colW, row1H, "COOLANT", cur.car.coolantF, 150f, 210f, 225f, cltTrend, s)

        val y2 = y + row1H + gap
        drawCard(canvas, x, y2, x + colW, y2 + row2H, 9f * s)
        val lockTxt = if (cur.car.cvtLock) "LOCK" else "OPEN"
        val ratioStr = if (cur.car.cvtRatio > 0.05f) String.format("%.2f:1", cur.car.cvtRatio) else "--"
        drawMetricLabelValue(
            canvas, x, y2, colW, row2H,
            "CVT GEAR • $lockTxt",
            "${cur.car.gear} $ratioStr",
            "",
            if (cur.car.cvtLock) green else amber,
            s
        )

        val x2 = x + colW + gap
        drawCard(canvas, x2, y2, x2 + colW, y2 + row2H, 9f * s)
        val slipColor = when {
            cur.car.tcSlip > 280 -> orange
            cur.car.tcSlip > 120 -> amber
            else -> cyan
        }
        drawMetricLabelValue(
            canvas, x2, y2, colW, row2H,
            "ENG RPM / SLIP",
            "${cur.car.rpm}",
            String.format("%+d", cur.car.tcSlip),
            slipColor,
            s
        )

        val x3 = x2 + colW + gap
        drawCard(canvas, x3, y2, x3 + colW, y2 + row2H, 9f * s)
        val gradeStr = String.format("%+.1f%%", cur.car.gradePct)
        val gradeCol = when {
            cur.car.gradePct >= 3.5f -> orange
            cur.car.gradePct <= -3.5f -> cyan
            else -> textPrimary
        }
        drawMetricLabelValue(
            canvas, x3, y2, colW, row2H,
            String.format("GRADE • BRK %.0f", cur.car.brakeBar),
            gradeStr,
            String.format("gas %.0f%%", cur.car.pedalPct),
            gradeCol,
            s
        )

        val y3 = y2 + row2H + gap
        val gH = (y + h - y3).coerceAtLeast(64f)
        drawCvtDrivetrainGraph(canvas, x, y3, w, gH, cur, history, s)
    }

    private fun drawTempCard(
        canvas: Canvas,
        x: Float,
        y: Float,
        w: Float,
        h: Float,
        title: String,
        tempF: Float?,
        warmF: Float,
        hotF: Float,
        critF: Float,
        trend: List<Float>,
        s: Float
    ) {
        drawCard(canvas, x, y, x + w, y + h, 9f * s)
        val color = when {
            tempF == null -> textMuted
            tempF >= critF -> red
            tempF >= hotF -> amber
            tempF >= warmF -> green
            else -> cyan
        }

        // Background 16-min thermal trend sparkline
        if (trend.size >= 2) {
            val sx0 = x + 10f * s
            val sw = (w - 20f * s).coerceAtLeast(24f)
            val syTop = y + h * 0.42f
            val syBot = y + h - 13f * s
            val sh = (syBot - syTop).coerceAtLeast(10f)
            val lo = trend.minOrNull() ?: 0f
            val hi = trend.maxOrNull() ?: 0f
            val span = (hi - lo).coerceAtLeast(6f)
            val step = sw / (trend.size - 1).coerceAtLeast(1).toFloat()
            pathD.reset()
            for (i in trend.indices) {
                val px = sx0 + i * step
                val py = syBot - ((trend[i] - lo) / span).coerceIn(0f, 1f) * sh
                if (i == 0) pathD.moveTo(px, py) else pathD.lineTo(px, py)
            }
            strokePaint.strokeWidth = 2.0f * s
            strokePaint.color = Color.argb(125, Color.red(color), Color.green(color), Color.blue(color))
            canvas.drawPath(pathD, strokePaint)
        }

        val valTxt = if (tempF != null) String.format("%.0f°F", tempF) else "--"
        val baseStatus = when {
            tempF == null -> "no CAN"
            tempF >= critF -> "HOT"
            tempF >= hotF -> "WARM"
            tempF >= warmF -> "OK"
            else -> "COLD"
        }
        val deltaTag = if (trend.size >= 3) {
            val d = (trend.last() - trend.first()).roundToInt()
            when {
                d >= 2 -> " ↑+$d°"
                d <= -2 -> " ↓$d°"
                else -> ""
            }
        } else ""
        drawMetricLabelValue(canvas, x, y, w, h - 7f * s, title, valTxt, "$baseStatus$deltaTag", color, s)

        if (tempF != null) {
            val barH = 6f * s
            val bx = x + 12f * s
            val bw = w - 24f * s
            val by = y + h - 10f * s
            fillPaint.color = Color.rgb(30, 41, 59)
            rectF.set(bx, by, bx + bw, by + barH)
            canvas.drawRoundRect(rectF, 3f * s, 3f * s, fillPaint)

            val frac = ((tempF - 40f) / (critF + 15f - 40f)).coerceIn(0.04f, 1f)
            fillPaint.color = color
            rectF.set(bx, by, bx + bw * frac, by + barH)
            canvas.drawRoundRect(rectF, 3f * s, 3f * s, fillPaint)
        }
    }

    private fun drawCvtDrivetrainGraph(
        canvas: Canvas,
        x: Float,
        y: Float,
        w: Float,
        h: Float,
        cur: TelemetryFrame,
        history: List<TelemetryFrame>,
        s: Float
    ) {
        drawCard(canvas, x, y, x + w, y + h, 9f * s)
        val topPad = 31f * s
        val compact = w < 520f
        val iconW = (if (compact) 42f else 54f) * s

        textPaint.color = textPrimary
        textPaint.textSize = (if (compact) 14.5f else 16f) * s
        textPaint.textAlign = Paint.Align.LEFT
        canvas.drawText(if (compact) "CVT (30s)" else "CVT DRIVETRAIN (30s)", x + 12f * s, y + 22f * s, textPaint)

        // Color-coded legend on right
        textPaint.textSize = 15f * s
        textPaint.textAlign = Paint.Align.RIGHT
        val rx = x + w - 12f * s

        val lockTxt = if (cur.car.cvtLock) "LOCK" else "OPEN"
        textPaint.color = if (cur.car.cvtLock) green else amber
        canvas.drawText(lockTxt, rx, y + 22f * s, textPaint)
        var curX = rx - textPaint.measureText(lockTxt) - 10f * s

        val ratioTxt = if (cur.car.cvtRatio > 0.05f) String.format("Ratio %.2f  |", cur.car.cvtRatio) else "Ratio --  |"
        textPaint.color = violet
        canvas.drawText(ratioTxt, curX, y + 22f * s, textPaint)
        curX -= textPaint.measureText(ratioTxt) + 10f * s

        val trTxt = "Trans ${cur.car.transRpm}  |"
        textPaint.color = amber
        canvas.drawText(trTxt, curX, y + 22f * s, textPaint)
        curX -= textPaint.measureText(trTxt) + 10f * s

        val engTxt = "Eng ${cur.car.rpm}  |"
        textPaint.color = cyan
        canvas.drawText(engTxt, curX, y + 22f * s, textPaint)

        val gy = y + topPad
        val gh = (h - topPad - 10f * s).coerceAtLeast(28f)
        // Left representative icon: Transmission Gear
        drawGearIcon(canvas, x + iconW * 0.52f, gy + gh * 0.5f, min(iconW * 0.40f, gh * 0.38f), cur.car.cvtLock, s)

        val gx = x + iconW
        val gw = w - iconW - 12f * s
        val lockBandH = 8f * s
        val plotH = (gh - lockBandH - 3f * s).coerceAtLeast(20f)
        val lockBandTop = gy + plotH + 3f * s

        strokePaint.color = gridColor
        strokePaint.strokeWidth = 1.3f * s
        canvas.drawLine(gx, gy, gx + gw, gy, strokePaint)
        canvas.drawLine(gx, gy + plotH * 0.5f, gx + gw, gy + plotH * 0.5f, strokePaint)
        canvas.drawLine(gx, gy + plotH, gx + gw, gy + plotH, strokePaint)

        // Ratio secondary scale labels on right edge
        labelPaint.textSize = 11.5f * s
        labelPaint.textAlign = Paint.Align.RIGHT
        labelPaint.color = violet
        canvas.drawText("3.5:1", gx + gw - 3f * s, gy + 12f * s, labelPaint)
        canvas.drawText("0.5:1", gx + gw - 3f * s, gy + plotH - 3f * s, labelPaint)

        if (history.size < 2) return
        val minRpm = 600f
        val maxRpm = max(3200f, history.maxOf { it.car.rpm }.toFloat() + 300f)
        val minRatio = 0.50f
        val maxRatio = 3.50f
        val maxPts = 300
        val count = history.size
        val stepX = gw / (maxPts - 1).toFloat()
        val startIdx = maxPts - count

        pathA.reset() // Engine RPM (solid cyan)
        pathB.reset() // Trans RPM (solid yellow)
        pathC.reset() // CVT Gear Ratio (solid violet)
        var ratioStarted = false

        for (i in 0 until count) {
            val c = history[i].car
            val px = gx + (startIdx + i) * stepX
            val yEng = gy + plotH - ((c.rpm - minRpm) / (maxRpm - minRpm)).coerceIn(0f, 1f) * plotH
            val yTr = gy + plotH - ((c.transRpm - minRpm) / (maxRpm - minRpm)).coerceIn(0f, 1f) * plotH

            // Bottom TC Lock State strip (green = LOCKED, amber = OPEN)
            fillPaint.color = if (c.cvtLock) greenRibbon else amberRibbon
            canvas.drawRect(px - stepX * 0.55f, lockBandTop, px + stepX * 0.55f, lockBandTop + lockBandH, fillPaint)

            if (i == 0) {
                pathA.moveTo(px, yEng)
                pathB.moveTo(px, yTr)
            } else {
                pathA.lineTo(px, yEng)
                pathB.lineTo(px, yTr)
            }

            if (c.cvtRatio > 0.1f) {
                val yRat = gy + plotH - ((c.cvtRatio - minRatio) / (maxRatio - minRatio)).coerceIn(0f, 1f) * plotH
                if (!ratioStarted) {
                    pathC.moveTo(px, yRat)
                    ratioStarted = true
                } else {
                    pathC.lineTo(px, yRat)
                }
            }
        }

        // Solid yellow Trans RPM (user request #6)
        strokePaint.strokeWidth = 3.0f * s
        strokePaint.color = amber
        canvas.drawPath(pathB, strokePaint)

        // Solid cyan Engine RPM
        strokePaint.strokeWidth = 3.2f * s
        strokePaint.color = cyan
        canvas.drawPath(pathA, strokePaint)

        // Solid violet CVT Gear Ratio
        if (ratioStarted) {
            strokePaint.strokeWidth = 2.6f * s
            strokePaint.color = violet
            canvas.drawPath(pathC, strokePaint)
        }
    }

    // -------------------------------------------------------------------------
    // TAB 4: TUNE (Torque vs Stock + Live Tracking + Trip Summary + Safe Toggles)
    // -------------------------------------------------------------------------
    private fun drawTuneTab(
        canvas: Canvas,
        x: Float,
        y: Float,
        w: Float,
        h: Float,
        cur: TelemetryFrame,
        trip: TripSummary,
        eventMarks: Int,
        s: Float
    ) {
        val gap = 6f * s
        val toggleBarH = (40f * s).coerceAtMost(h * 0.16f)
        val mainH = (h - toggleBarH - gap).coerceAtLeast(100f)
        val stackVert = w < h * 1.25f

        val leftX = x
        val leftY = y
        val leftW = if (stackVert) w else (w - gap) * 0.52f
        val leftH = if (stackVert) (mainH - gap) * 0.52f else mainH

        // Left column split: Top = Torque vs Stock (62%), Bottom = Live Steering Tracking (38%)
        val trqH = (leftH - gap) * 0.62f
        val trkH = leftH - gap - trqH

        drawCard(canvas, leftX, leftY, leftX + leftW, leftY + trqH, 9f * s)
        val lx = leftX + 12f * s
        val barW = leftW - 24f * s
        textPaint.color = textPrimary
        textPaint.textSize = 16f * s
        textPaint.textAlign = Paint.Align.LEFT
        canvas.drawText("TORQUE vs STOCK", lx, leftY + 21f * s, textPaint)

        val calCol = if (cur.tune.ltpValid) green else amber
        textPaint.color = calCol
        textPaint.textSize = 15f * s
        textPaint.textAlign = Paint.Align.RIGHT
        canvas.drawText(
            if (cur.tune.ltpValid) "VALID ${cur.tune.calPerc}%" else "LEARN ${cur.tune.calPerc}%",
            leftX + leftW - 12f * s,
            leftY + 21f * s,
            textPaint
        )

        val barY = leftY + 27f * s
        val barH = 6f * s
        fillPaint.color = Color.rgb(30, 41, 59)
        rectF.set(lx, barY, lx + barW, barY + barH)
        canvas.drawRoundRect(rectF, 3f * s, 3f * s, fillPaint)
        fillPaint.color = calCol
        rectF.set(lx, barY, lx + barW * (cur.tune.calPerc / 100f).coerceIn(0f, 1f), barY + barH)
        canvas.drawRoundRect(rectF, 3f * s, 3f * s, fillPaint)

        val kvTop = barY + 18f * s
        val kvStep = ((trqH - (kvTop - leftY) - 4f * s) / 4f).coerceAtLeast(18f * s)
        val rowScale = (kvStep / 33f).coerceIn(0.56f * s, 0.90f * s)
        val dLaf = cur.tune.laf - cur.tune.stockLaf
        val dFric = cur.tune.fric - cur.tune.stockFric
        val dDelay = cur.tune.latDelay - cur.tune.stockDelay

        drawTorqueCompareRow(
            canvas, lx, kvTop, barW, "LAF",
            String.format("%.3f", cur.tune.laf),
            String.format("stk %.2f (%+.2f)", cur.tune.stockLaf, dLaf),
            cyan, if (abs(dLaf) > 0.35f) amber else green, rowScale
        )
        drawTorqueCompareRow(
            canvas, lx, kvTop + kvStep, barW, "Friction",
            String.format("%.3f", cur.tune.fric),
            String.format("stk %.2f (%+.3f)", cur.tune.stockFric, dFric),
            textPrimary, if (abs(dFric) > 0.05f) amber else green, rowScale
        )
        drawTorqueCompareRow(
            canvas, lx, kvTop + kvStep * 2f, barW, "Offset",
            String.format("%+.3f", cur.tune.off),
            "stk 0.00",
            textPrimary, if (abs(cur.tune.off) > 0.50f) amber else textMuted, rowScale
        )
        drawTorqueCompareRow(
            canvas, lx, kvTop + kvStep * 3f, barW, "Delay",
            String.format("%.3fs", cur.tune.latDelay),
            String.format("stk %.2fs (%+.2f)", cur.tune.stockDelay, dDelay),
            amber, textMuted, rowScale
        )

        // Left Bottom: Live Steering Effort & Lat Accel Tracking
        val trkY = leftY + trqH + gap
        drawSteeringTrackingCard(canvas, leftX, trkY, leftW, trkH, cur.comma, s)

        // Right column: Top = Camera Cal (30%), Mid = Trip Summary (40%), Bottom = Comma 4 Health (30%)
        val rx = if (stackVert) x else x + leftW + gap
        val ry = if (stackVert) leftY + leftH + gap else y
        val rightW = if (stackVert) w else w - gap - leftW
        val rightH = if (stackVert) mainH - gap - leftH else mainH

        val camH = (rightH - gap * 2f) * 0.30f
        val tripH = (rightH - gap * 2f) * 0.40f
        val devH = rightH - gap * 2f - camH - tripH

        // Camera Calibration (compact 1-row)
        drawCard(canvas, rx, ry, rx + rightW, ry + camH, 9f * s)
        val camOk = cur.tune.camStatus == "calibrated"
        textPaint.color = textPrimary
        textPaint.textSize = 15f * s
        textPaint.textAlign = Paint.Align.LEFT
        canvas.drawText("CAMERA CAL", rx + 12f * s, ry + 20f * s, textPaint)
        textPaint.color = if (camOk) green else amber
        textPaint.textSize = 14f * s
        textPaint.textAlign = Paint.Align.RIGHT
        canvas.drawText("${cur.tune.camStatus.uppercase()} ${cur.tune.camPerc}%", rx + rightW - 12f * s, ry + 20f * s, textPaint)

        val yawDir = if (cur.tune.camYaw >= 0f) "L" else "R"
        val pitchDir = if (cur.tune.camPitch >= 0f) "DN" else "UP"
        val camRowY = ry + camH - 12f * s
        val cColW = (rightW - 24f * s) / 3f
        labelPaint.textSize = 14.5f * s
        labelPaint.textAlign = Paint.Align.LEFT
        labelPaint.color = if (abs(cur.tune.camYaw) <= 4.0f) green else red
        canvas.drawText(String.format("Y %+.1f°%s", cur.tune.camYaw, yawDir), rx + 12f * s, camRowY, labelPaint)
        labelPaint.textAlign = Paint.Align.CENTER
        labelPaint.color = if (cur.tune.camPitch in -5.0f..9.0f) green else red
        canvas.drawText(String.format("P %+.1f°%s", cur.tune.camPitch, pitchDir), rx + 12f * s + cColW * 1.5f, camRowY, labelPaint)
        labelPaint.textAlign = Paint.Align.RIGHT
        labelPaint.color = if (abs(cur.tune.camRoll) <= 4.0f) textPrimary else amber
        canvas.drawText(String.format("R %+.1f°", cur.tune.camRoll), rx + rightW - 12f * s, camRowY, labelPaint)

        // Trip Session Summary Card
        val tripY = ry + camH + gap
        drawTripSummaryCard(canvas, rx, tripY, rightW, tripH, trip, eventMarks, s)

        // Comma 4 Health Card (compact)
        val devY = tripY + tripH + gap
        drawCard(canvas, rx, devY, rx + rightW, devY + devH, 9f * s)
        textPaint.color = textPrimary
        textPaint.textSize = 15f * s
        textPaint.textAlign = Paint.Align.LEFT
        canvas.drawText("COMMA 4 & LEAD", rx + 12f * s, devY + 20f * s, textPaint)
        val leadStr = if (cur.comma.lead) String.format("%.0fm/%.1fs", cur.comma.leadM, cur.comma.leadS) else "Clear"
        val devRowY = devY + devH - 11f * s
        labelPaint.textSize = 14f * s
        labelPaint.textAlign = Paint.Align.LEFT
        labelPaint.color = if (cur.comma.lead && cur.comma.leadS in 0.1f..1.5f) amber else textPrimary
        canvas.drawText(leadStr, rx + 12f * s, devRowY, labelPaint)
        labelPaint.textAlign = Paint.Align.CENTER
        labelPaint.color = if (cur.tune.cpuC >= 80f) red else if (cur.tune.cpuC >= 68f) amber else green
        canvas.drawText(String.format("%.0f°C %d%%", cur.tune.cpuC, cur.tune.fanPct), rx + rightW * 0.56f, devRowY, labelPaint)
        labelPaint.textAlign = Paint.Align.RIGHT
        labelPaint.color = if (cur.tune.battV in 0.1f..12.1f) red else green
        canvas.drawText(String.format("%.1fV", cur.tune.battV), rx + rightW - 12f * s, devRowY, labelPaint)

        // Bottom Bar: 4 Tappable Safe Mirror Toggles
        val tBarY = y + mainH + gap
        drawMirrorToggleBar(canvas, x, tBarY, w, toggleBarH, cur.toggles, s)
    }

    private fun drawSteeringTrackingCard(
        canvas: Canvas,
        x: Float,
        y: Float,
        w: Float,
        h: Float,
        comma: CommaTelemetry,
        s: Float
    ) {
        drawCard(canvas, x, y, x + w, y + h, 9f * s)
        val pad = 12f * s
        val innerW = w - pad * 2f

        textPaint.color = textPrimary
        textPaint.textSize = 14.5f * s
        textPaint.textAlign = Paint.Align.LEFT
        canvas.drawText("STEER TRACK", x + pad, y + 20f * s, textPaint)

        val latErr = comma.actLat - comma.desLat
        textPaint.color = if (comma.steerSat) red else if (abs(latErr) > 0.35f) amber else cyan
        textPaint.textSize = 13.5f * s
        textPaint.textAlign = Paint.Align.RIGHT
        val statTxt = if (comma.steerSat) "SATURATED" else String.format("Δ%+.2f • %.0f%%", latErr, comma.steerTrq)
        canvas.drawText(statTxt, x + w - pad, y + 20f * s, textPaint)

        // Bar 1: Desired (amber marker) vs Actual (cyan fill) Lat Accel (-2.6..+2.6 m/s²)
        val b1Y = y + h * 0.44f
        val barH = (11f * s).coerceAtMost(h * 0.18f)
        val cx = x + pad + innerW * 0.5f
        fillPaint.color = Color.rgb(30, 41, 59)
        rectF.set(x + pad, b1Y, x + pad + innerW, b1Y + barH)
        canvas.drawRoundRect(rectF, 4f * s, 4f * s, fillPaint)

        val actX = cx + (comma.actLat / 2.6f).coerceIn(-1f, 1f) * (innerW * 0.5f)
        fillPaint.color = cyan
        canvas.drawRect(min(cx, actX), b1Y + 1f, max(cx, actX), b1Y + barH - 1f, fillPaint)

        val desX = cx + (comma.desLat / 2.6f).coerceIn(-1f, 1f) * (innerW * 0.5f)
        strokePaint.color = amber
        strokePaint.strokeWidth = 3f * s
        canvas.drawLine(desX, b1Y - 2f * s, desX, b1Y + barH + 2f * s, strokePaint)

        strokePaint.color = gridColor
        strokePaint.strokeWidth = 1.2f * s
        canvas.drawLine(cx, b1Y, cx, b1Y + barH, strokePaint)

        // Bar 2: Torque Output (-100..+100%) with red saturation zones at ±90%
        val b2Y = y + h - barH - 10f * s
        fillPaint.color = Color.rgb(30, 41, 59)
        rectF.set(x + pad, b2Y, x + pad + innerW, b2Y + barH)
        canvas.drawRoundRect(rectF, 4f * s, 4f * s, fillPaint)

        val satEdgeW = innerW * 0.05f
        fillPaint.color = Color.argb(80, 239, 68, 68)
        canvas.drawRect(x + pad, b2Y, x + pad + satEdgeW, b2Y + barH, fillPaint)
        canvas.drawRect(x + pad + innerW - satEdgeW, b2Y, x + pad + innerW, b2Y + barH, fillPaint)

        val trqX = cx + (comma.steerTrq / 100f).coerceIn(-1f, 1f) * (innerW * 0.5f)
        fillPaint.color = if (comma.steerSat || abs(comma.steerTrq) >= 88f) red else green
        canvas.drawRect(min(cx, trqX), b2Y + 1f, max(cx, trqX), b2Y + barH - 1f, fillPaint)
        strokePaint.color = gridColor
        strokePaint.strokeWidth = 1.2f * s
        canvas.drawLine(cx, b2Y, cx, b2Y + barH, strokePaint)
    }

    private fun drawTripSummaryCard(
        canvas: Canvas,
        x: Float,
        y: Float,
        w: Float,
        h: Float,
        trip: TripSummary,
        eventMarks: Int,
        s: Float
    ) {
        drawCard(canvas, x, y, x + w, y + h, 9f * s)
        val pad = 12f * s
        textPaint.color = textPrimary
        textPaint.textSize = 15f * s
        textPaint.textAlign = Paint.Align.LEFT
        canvas.drawText("TRIP SUMMARY", x + pad, y + 20f * s, textPaint)

        textPaint.color = cyan
        textPaint.textSize = 14f * s
        textPaint.textAlign = Paint.Align.RIGHT
        canvas.drawText(String.format("%.1f mi • %d★", trip.distanceMi, eventMarks), x + w - pad, y + 20f * s, textPaint)

        val row1Y = y + h * 0.58f
        val row2Y = y + h - 10f * s
        labelPaint.textSize = 14f * s

        labelPaint.textAlign = Paint.Align.LEFT
        labelPaint.color = cyan
        canvas.drawText("Long ${trip.longPct}%", x + pad, row1Y, labelPaint)
        labelPaint.textAlign = Paint.Align.RIGHT
        labelPaint.color = violet
        canvas.drawText("Blendful ${trip.blendfulPct}%", x + w - pad, row1Y, labelPaint)

        labelPaint.textSize = 13.5f * s
        labelPaint.textAlign = Paint.Align.LEFT
        labelPaint.color = if (trip.steerSatCount > 0) amber else green
        canvas.drawText(String.format("%.2fG • %d sat", trip.peakLatG, trip.steerSatCount), x + pad, row2Y, labelPaint)
        labelPaint.textAlign = Paint.Align.RIGHT
        val peakCvt = trip.peakCvtF?.let { "${it.roundToInt()}°" } ?: "--"
        val peakOil = trip.peakOilF?.let { "${it.roundToInt()}°" } ?: "--"
        labelPaint.color = textMuted
        canvas.drawText("C$peakCvt O$peakOil", x + w - pad, row2Y, labelPaint)
    }

    private fun drawMirrorToggleBar(
        canvas: Canvas,
        x: Float,
        y: Float,
        w: Float,
        h: Float,
        toggles: TogglesTelemetry,
        s: Float
    ) {
        val items = listOf(
            Triple("strict_zones", "Strict Zones", toggles.strictZones),
            Triple("scc_map", "SCC-Map", toggles.sccMap),
            Triple("scc_vision", "SCC-Vision", toggles.sccVision),
            Triple("cam_signs", "Cam Signs", toggles.camSigns)
        )
        val gap = 6f * s
        val btnW = (w - gap * (items.size - 1)) / items.size
        synchronized(this) {
            toggleHitRects.clear()
            items.forEachIndexed { idx, (key, label, on) ->
                val bx = x + idx * (btnW + gap)
                val r = RectF(bx, y, bx + btnW, y + h)
                toggleHitRects[key] = r
                fillPaint.color = if (on) Color.argb(48, 34, 197, 94) else Color.rgb(20, 27, 40)
                canvas.drawRoundRect(r, 8f * s, 8f * s, fillPaint)
                strokePaint.color = if (on) green else cardBorder
                strokePaint.strokeWidth = if (on) 2.0f * s else 1.2f * s
                canvas.drawRoundRect(r, 8f * s, 8f * s, strokePaint)

                fillPaint.color = if (on) green else Color.rgb(100, 116, 139)
                canvas.drawCircle(bx + 12f * s, r.centerY(), 4.5f * s, fillPaint)

                textPaint.color = if (on) textPrimary else textMuted
                textPaint.textSize = 14f * s
                textPaint.textAlign = Paint.Align.CENTER
                canvas.drawText(trimToWidth(label, btnW - 22f * s, textPaint), r.centerX() + 5f * s, r.centerY() + 5f * s, textPaint)
            }
        }
    }

    // -------------------------------------------------------------------------
    // TAB 4: NAV DEBUG (Phone Maps NotificationListener -> WebSocket -> Comma 4 + Home 1/2 Launch)
    // -------------------------------------------------------------------------
    private fun drawNavTab(
        canvas: Canvas,
        x: Float,
        y: Float,
        w: Float,
        h: Float,
        cur: TelemetryFrame?,
        s: Float,
        home1: SavedPlace?,
        home2: SavedPlace?,
        showHomeButtons: Boolean = true
    ) {
        val gap = 8f * s
        val btnBarH = if (showHomeButtons) (48f * s).coerceAtMost(h * 0.18f) else 0f
        val cardsH = (h - btnBarH - if (showHomeButtons) gap else 0f).coerceAtLeast(120f)
        val stackVert = w < h * 1.38f

        val leftX = x
        val leftY = y
        val leftW = if (stackVert) w else (w - gap) * 0.50f
        val leftH = if (stackVert) (cardsH - gap) * 0.50f else cardsH

        val rightX = if (stackVert) x else x + leftW + gap
        val rightY = if (stackVert) y + leftH + gap else y
        val rightW = if (stackVert) w else w - gap - leftW
        val rightH = if (stackVert) cardsH - gap - leftH else cardsH

        // Card 1: Phone -> Google Maps NotificationListener & Share Bridge
        drawCard(canvas, leftX, leftY, leftX + leftW, leftY + leftH, 10f * s)
        val lx = leftX + 14f * s
        val lInnerW = leftW - 28f * s

        textPaint.color = textPrimary
        textPaint.textSize = 17.5f * s
        textPaint.textAlign = Paint.Align.LEFT
        canvas.drawText("PHONE MAPS BRIDGE", lx, leftY + 24f * s, textPaint)

        val granted = TelemetryClient.isNavListenerGranted()
        val bound = TelemetryClient.listenerConnected
        val permTxt = when {
            granted && bound -> "LISTENER ON"
            granted -> "GRANTED"
            else -> "NO PERM"
        }
        val permCol = when {
            granted && bound -> green
            granted -> amber
            else -> red
        }
        textPaint.color = permCol
        textPaint.textSize = 15f * s
        textPaint.textAlign = Paint.Align.RIGHT
        canvas.drawText(permTxt, leftX + leftW - 14f * s, leftY + 24f * s, textPaint)

        // Raw notification box (2-line wrapped preview)
        val rawBoxY = leftY + 32f * s
        val rawBoxH = (if (stackVert) 34f else 40f) * s
        fillPaint.color = Color.rgb(13, 19, 30)
        rectF.set(lx, rawBoxY, lx + lInnerW, rawBoxY + rawBoxH)
        canvas.drawRoundRect(rectF, 6f * s, 6f * s, fillPaint)
        strokePaint.color = cardBorder
        strokePaint.strokeWidth = 1.2f * s
        canvas.drawRoundRect(rectF, 6f * s, 6f * s, strokePaint)

        val rawTxt = TelemetryClient.lastNavRawText.ifBlank {
            if (!granted) "Tap 'Nav Off' in phone app to grant Notification Access"
            else "Waiting for active Google Maps navigation..."
        }
        labelPaint.color = if (TelemetryClient.lastNavRawText.isNotBlank()) cyan else textMuted
        labelPaint.textSize = 13f * s
        labelPaint.textAlign = Paint.Align.LEFT
        drawTwoLineText(canvas, rawTxt, lx + 8f * s, rawBoxY + 14f * s, lInnerW - 16f * s, 15f * s, labelPaint)

        val kvTop = rawBoxY + rawBoxH + 18f * s
        val kvStep = ((leftH - (kvTop - leftY) - 6f * s) / 4f).coerceAtLeast(19f * s)

        val pMan = TelemetryClient.lastNavManeuver
        val pDistM = TelemetryClient.lastNavDistM
        val pDistStr = if (pDistM > 0f) String.format("%.0fm (%.0fft)", pDistM, pDistM * 3.28084f) else "--"
        val pRoad = TelemetryClient.lastNavRoad.ifBlank { "--" }
        val lastSentMs = TelemetryClient.lastNavSentMs
        val ageStr = if (lastSentMs > 0L) {
            val ageS = (android.os.SystemClock.elapsedRealtime() - lastSentMs) / 1000.0
            String.format("%.1fs ago (#%d)", ageS, TelemetryClient.navNotificationCount)
        } else "never"

        drawKeyValRow(canvas, lx, kvTop, lInnerW, "Parsed Turn", pMan, if (pMan != "none") amber else textMuted, s)
        drawKeyValRow(canvas, lx, kvTop + kvStep, lInnerW, "Parsed Dist", pDistStr, textPrimary, s)
        drawKeyValRow(canvas, lx, kvTop + kvStep * 2f, lInnerW, "Parsed Road", trimToWidth(pRoad, lInnerW * 0.56f, textPaint), textPrimary, s)
        drawKeyValRow(canvas, lx, kvTop + kvStep * 3f, lInnerW, "WS Uplink", ageStr, if (TelemetryClient.lastNavSendOk) green else textMuted, s)

        // Card 2: Comma 4 Live Ack & Control Actions
        val rInnerW = rightW - 28f * s
        drawCard(canvas, rightX, rightY, rightX + rightW, rightY + rightH, 10f * s)

        textPaint.color = textPrimary
        textPaint.textSize = 17.5f * s
        textPaint.textAlign = Paint.Align.LEFT
        canvas.drawText("COMMA 4 NAV ASSIST", rightX + 14f * s, rightY + 24f * s, textPaint)

        if (cur == null) {
            textPaint.color = textMuted
            textPaint.textSize = 18f * s
            textPaint.textAlign = Paint.Align.CENTER
            canvas.drawText("Waiting for Comma 4...", rightX + rightW * 0.5f, rightY + rightH * 0.55f, textPaint)
        } else {
            val c4On = cur.comma.navEnabled
            textPaint.color = if (c4On) green else red
            textPaint.textSize = 15f * s
            textPaint.textAlign = Paint.Align.RIGHT
            canvas.drawText(if (c4On) "TOGGLE ON" else "TOGGLE OFF", rightX + rightW - 14f * s, rightY + 24f * s, textPaint)

            val stBoxY = rightY + 32f * s
            val stBoxH = (if (stackVert) 32f else 40f) * s
            val bannerCol = when {
                cur.comma.navSlowing -> amber
                cur.comma.navFork != "none" -> cyan
                cur.comma.navManeuver != "none" -> green
                else -> textMuted
            }
            fillPaint.color = Color.argb(38, Color.red(bannerCol), Color.green(bannerCol), Color.blue(bannerCol))
            rectF.set(rightX + 14f * s, stBoxY, rightX + rightW - 14f * s, stBoxY + stBoxH)
            canvas.drawRoundRect(rectF, 6f * s, 6f * s, fillPaint)
            strokePaint.color = bannerCol
            strokePaint.strokeWidth = 1.5f * s
            canvas.drawRoundRect(rectF, 6f * s, 6f * s, strokePaint)

            val bannerTxt = when {
                cur.comma.navSlowing -> String.format("PRE-TURN SLOWING → %.0f mph", cur.comma.navCapMph)
                cur.comma.navFork != "none" -> "FORK BIAS ACTIVE: ${cur.comma.navFork}"
                cur.comma.navManeuver != "none" -> "ACK: ${cur.comma.navManeuver} @ ${cur.comma.navDistM.roundToInt()}m"
                else -> "IDLE (No active maneuver)"
            }
            textPaint.color = bannerCol
            textPaint.textSize = 15f * s
            textPaint.textAlign = Paint.Align.CENTER
            canvas.drawText(bannerTxt, rightX + rightW * 0.5f, stBoxY + stBoxH * 0.68f, textPaint)

            val rkTop = stBoxY + stBoxH + 18f * s
            val rkStep = ((rightH - (rkTop - rightY) - 6f * s) / 4f).coerceAtLeast(19f * s)

            val c4ManStr = if (cur.comma.navManeuver != "none") {
                "${cur.comma.navManeuver} @ ${cur.comma.navDistM.roundToInt()}m"
            } else "none"
            val c4CapStr = if (cur.comma.navCapMph > 0.5f) {
                String.format("%.0f mph%s", cur.comma.navCapMph, if (cur.comma.navSlowing) " ACTIVE" else "")
            } else "none"
            val forkMaxM = if (cur.car.vMph >= 55f) 500f else 200f
            val forkReason = when {
                cur.comma.navFork != "none" -> cur.comma.navFork
                cur.comma.navManeuver !in listOf("keep_left", "keep_right", "ramp_left", "ramp_right") -> "none (not fork)"
                cur.car.vMph < 25f -> "none (<25 mph)"
                cur.comma.navDistM > forkMaxM -> "none (>${forkMaxM.roundToInt()}m)"
                else -> "none"
            }
            val destAckStr = if (cur.comma.navDest) "SET (navd)" else "none"

            drawKeyValRow(canvas, rightX + 14f * s, rkTop, rInnerW, "C4 Received", c4ManStr, if (cur.comma.navManeuver != "none") green else textMuted, s)
            drawKeyValRow(canvas, rightX + 14f * s, rkTop + rkStep, rInnerW, "Speed Cap", c4CapStr, if (cur.comma.navSlowing) amber else textPrimary, s)
            drawKeyValRow(canvas, rightX + 14f * s, rkTop + rkStep * 2f, rInnerW, "Fork Desire", forkReason, if (cur.comma.navFork != "none") cyan else textMuted, s)
            drawKeyValRow(canvas, rightX + 14f * s, rkTop + rkStep * 3f, rInnerW, "NavDestination", destAckStr, if (cur.comma.navDest) green else textMuted, s)
        }

        // Bottom Row: Two Big Tappable Home Buttons (shown on phone preview; on AA they live in the native left list)
        synchronized(this) {
            navActionHitRects.clear()
            if (showHomeButtons) {
                val btnY = y + cardsH + gap
                val btnW = (w - gap) * 0.5f
                drawHomeButton(canvas, x, btnY, btnW, btnBarH, 1, home1, s)
                drawHomeButton(canvas, x + btnW + gap, btnY, btnW, btnBarH, 2, home2, s)
            }
        }
    }

    private fun drawHomeButton(
        canvas: Canvas,
        x: Float,
        y: Float,
        w: Float,
        h: Float,
        slot: Int,
        place: SavedPlace?,
        s: Float
    ) {
        val r = RectF(x, y, x + w, y + h)
        navActionHitRects[slot] = r

        val configured = place != null
        val accent = if (configured) cyan else cardBorder
        fillPaint.color = if (configured) Color.rgb(22, 42, 68) else Color.rgb(22, 28, 40)
        canvas.drawRoundRect(r, 10f * s, 10f * s, fillPaint)
        strokePaint.color = accent
        strokePaint.strokeWidth = if (configured) 2.0f * s else 1.4f * s
        canvas.drawRoundRect(r, 10f * s, 10f * s, strokePaint)

        // Small crisp house vector icon on left
        val iconCx = x + 24f * s
        val iconCy = y + h * 0.5f
        val ir = min(13f * s, h * 0.28f)
        strokePaint.color = if (configured) cyan else textMuted
        strokePaint.strokeWidth = 2.4f * s
        pathA.reset()
        pathA.moveTo(iconCx - ir, iconCy)
        pathA.lineTo(iconCx, iconCy - ir * 0.95f)
        pathA.lineTo(iconCx + ir, iconCy)
        pathA.moveTo(iconCx - ir * 0.68f, iconCy - ir * 0.15f)
        pathA.lineTo(iconCx - ir * 0.68f, iconCy + ir * 0.85f)
        pathA.lineTo(iconCx + ir * 0.68f, iconCy + ir * 0.85f)
        pathA.lineTo(iconCx + ir * 0.68f, iconCy - ir * 0.15f)
        canvas.drawPath(pathA, strokePaint)

        val title = place?.label ?: "Home $slot"
        textPaint.color = if (configured) textPrimary else textMuted
        textPaint.textSize = 18.5f * s
        textPaint.textAlign = Paint.Align.LEFT
        canvas.drawText(trimToWidth(title, w - 135f * s, textPaint), x + 46f * s, y + h * 0.63f, textPaint)

        labelPaint.color = if (configured) green else textMuted
        labelPaint.textSize = 14.5f * s
        labelPaint.textAlign = Paint.Align.RIGHT
        canvas.drawText(if (configured) "GO →" else "Set in app", x + w - 14f * s, y + h * 0.62f, labelPaint)
    }

    // -------------------------------------------------------------------------
    // TAB 5: ZONES (Strict Speed Zones + Detected Missing/Mismatch OSM Signs)
    // -------------------------------------------------------------------------
    private fun drawZonesTab(
        canvas: Canvas,
        x: Float,
        y: Float,
        w: Float,
        h: Float,
        latest: TelemetryFrame,
        s: Float
    ) {
        val gap = 8f * s
        val landscape = w >= h * 1.12f
        if (landscape) {
            val colW = (w - gap) * 0.5f
            drawStrictZonesCard(canvas, x, y, colW, h, latest.zones, s)
            drawMissingSignsCard(canvas, x + colW + gap, y, colW, h, latest.zones, s)
        } else {
            val topH = (h - gap) * 0.48f
            val botH = h - gap - topH
            drawStrictZonesCard(canvas, x, y, w, topH, latest.zones, s)
            drawMissingSignsCard(canvas, x, y + topH + gap, w, botH, latest.zones, s)
        }
    }

    private fun drawStrictZonesCard(
        canvas: Canvas,
        x: Float,
        y: Float,
        w: Float,
        h: Float,
        z: ZonesTelemetry,
        s: Float
    ) {
        drawCard(canvas, x, y, x + w, y + h, 10f * s)
        val pad = 12f * s
        val headerY = y + 23f * s

        labelPaint.color = textPrimary
        labelPaint.textSize = 15.5f * s
        labelPaint.textAlign = Paint.Align.LEFT
        canvas.drawText("STRICT SPEED ZONES (${z.items.size})", x + pad, headerY, labelPaint)

        val badgeText = when {
            !z.enabled -> "OFF"
            z.activeName.isNotBlank() && z.snoozed -> "SNOOZED"
            z.activeName.isNotBlank() -> "ACTIVE"
            else -> "ARMED"
        }
        val badgeColor = when {
            !z.enabled -> textMuted
            z.activeName.isNotBlank() && z.snoozed -> amber
            z.activeName.isNotBlank() -> red
            else -> green
        }
        synchronized(this) {
            if (z.enabled && z.activeName.isNotBlank() && !z.snoozed) {
                val btnW = 92f * s
                val btnH = 24f * s
                val r = RectF(x + w - pad - btnW, y + 6f * s, x + w - pad, y + 6f * s + btnH)
                zonesSnoozeRect = r
                fillPaint.color = Color.argb(65, 250, 204, 21)
                canvas.drawRoundRect(r, 6f * s, 6f * s, fillPaint)
                strokePaint.color = amber
                strokePaint.strokeWidth = 1.8f * s
                canvas.drawRoundRect(r, 6f * s, 6f * s, strokePaint)
                textPaint.color = amber
                textPaint.textSize = 13f * s
                textPaint.textAlign = Paint.Align.CENTER
                canvas.drawText("SNOOZE", r.centerX(), r.centerY() + 4.5f * s, textPaint)
            } else {
                zonesSnoozeRect = null
                labelPaint.color = badgeColor
                labelPaint.textSize = 14.5f * s
                labelPaint.textAlign = Paint.Align.RIGHT
                canvas.drawText(badgeText, x + w - pad, headerY, labelPaint)
            }
        }

        val listTop = y + 34f * s
        val listBottom = y + h - 8f * s
        val availH = (listBottom - listTop).coerceAtLeast(30f)

        if (z.items.isEmpty()) {
            labelPaint.color = textMuted
            labelPaint.textSize = 16f * s
            labelPaint.textAlign = Paint.Align.CENTER
            canvas.drawText("No strict zones configured on Comma 4", x + w * 0.5f, listTop + availH * 0.48f, labelPaint)
            return
        }

        val maxRows = ((availH / (48f * s)).toInt()).coerceIn(2, 6)
        val shown = z.items.take(maxRows)
        val rowGap = 6f * s
        val rowH = ((availH - rowGap * (shown.size - 1)) / shown.size).coerceIn(38f * s, 68f * s)

        shown.forEachIndexed { idx, item ->
            val ry = listTop + idx * (rowH + rowGap)
            rectF.set(x + pad * 0.7f, ry, x + w - pad * 0.7f, ry + rowH)
            fillPaint.color = if (item.active) Color.argb(55, 239, 68, 68) else Color.rgb(15, 23, 36)
            canvas.drawRoundRect(rectF, 8f * s, 8f * s, fillPaint)
            strokePaint.color = if (item.active) red else cardBorder
            strokePaint.strokeWidth = if (item.active) 2.2f * s else 1.2f * s
            canvas.drawRoundRect(rectF, 8f * s, 8f * s, strokePaint)

            val rx = rectF.left + 10f * s
            val rRight = rectF.right - 10f * s
            val distText = when {
                item.active && item.limiting -> "CAP ${item.capText.uppercase()}"
                item.active -> "IN ZONE"
                item.distMi >= 0f -> String.format("%.1f mi", item.distMi)
                else -> "—"
            }
            labelPaint.color = if (item.active) red else cyan
            labelPaint.textSize = 15.5f * s
            labelPaint.textAlign = Paint.Align.RIGHT
            val distW = labelPaint.measureText(distText) + 10f * s
            canvas.drawText(distText, rRight, ry + rowH * 0.46f, labelPaint)

            textPaint.color = if (item.active) red else textPrimary
            textPaint.textSize = 17.5f * s
            textPaint.textAlign = Paint.Align.LEFT
            canvas.drawText(trimToWidth(item.name, (rRight - rx - distW).coerceAtLeast(60f), textPaint), rx, ry + rowH * 0.45f, textPaint)

            val radMi = item.radiusM / 1609.344f
            val trigStr = if (item.trigMph > 0) "≤${item.trigMph}" else "any"
            val sub = "$trigStr → ${item.capText}  •  r ${String.format("%.1f", radMi)} mi"
            labelPaint.color = textMuted
            labelPaint.textSize = 13.5f * s
            labelPaint.textAlign = Paint.Align.LEFT
            canvas.drawText(trimToWidth(sub, (rRight - rx).coerceAtLeast(80f), labelPaint), rx, ry + rowH * 0.82f, labelPaint)
        }
    }

    private fun drawMissingSignsCard(
        canvas: Canvas,
        x: Float,
        y: Float,
        w: Float,
        h: Float,
        z: ZonesTelemetry,
        s: Float
    ) {
        drawCard(canvas, x, y, x + w, y + h, 10f * s)
        val pad = 12f * s
        val headerY = y + 23f * s

        labelPaint.color = textPrimary
        labelPaint.textSize = 15.5f * s
        labelPaint.textAlign = Paint.Align.LEFT
        canvas.drawText("MISSING / OSM SIGNS (${z.missingTotal})", x + pad, headerY, labelPaint)

        labelPaint.color = amber
        labelPaint.textSize = 13.5f * s
        labelPaint.textAlign = Paint.Align.RIGHT
        canvas.drawText("CAMERA LOG", x + w - pad, headerY, labelPaint)

        val listTop = y + 34f * s
        val listBottom = y + h - 8f * s
        val availH = (listBottom - listTop).coerceAtLeast(30f)

        if (z.missingSigns.isEmpty()) {
            labelPaint.color = textMuted
            labelPaint.textSize = 16f * s
            labelPaint.textAlign = Paint.Align.CENTER
            canvas.drawText("No missing or mismatched signs logged yet", x + w * 0.5f, listTop + availH * 0.48f, labelPaint)
            return
        }

        val maxRows = ((availH / (48f * s)).toInt()).coerceIn(2, 6)
        val shown = z.missingSigns.take(maxRows)
        val rowGap = 6f * s
        val rowH = ((availH - rowGap * (shown.size - 1)) / shown.size).coerceIn(38f * s, 68f * s)

        shown.forEachIndexed { idx, item ->
            val ry = listTop + idx * (rowH + rowGap)
            rectF.set(x + pad * 0.7f, ry, x + w - pad * 0.7f, ry + rowH)
            fillPaint.color = Color.rgb(15, 23, 36)
            canvas.drawRoundRect(rectF, 8f * s, 8f * s, fillPaint)
            strokePaint.color = cardBorder
            strokePaint.strokeWidth = 1.2f * s
            canvas.drawRoundRect(rectF, 8f * s, 8f * s, strokePaint)

            // Mini yellow-bordered US speed limit badge
            val signH = (rowH - 10f * s).coerceIn(28f * s, 44f * s)
            val signW = signH * 0.92f
            val sx = rectF.left + 8f * s
            val sy = ry + (rowH - signH) * 0.5f
            val signRect = RectF(sx, sy, sx + signW, sy + signH)
            fillPaint.color = Color.rgb(248, 250, 252)
            canvas.drawRoundRect(signRect, 5f * s, 5f * s, fillPaint)
            strokePaint.color = amber
            strokePaint.strokeWidth = 2.2f * s
            canvas.drawRoundRect(signRect, 5f * s, 5f * s, strokePaint)
            textPaint.color = Color.rgb(15, 23, 42)
            textPaint.textSize = (signH * 0.54f).coerceIn(14f * s, 23f * s)
            textPaint.textAlign = Paint.Align.CENTER
            canvas.drawText("${item.mph}", signRect.centerX(), signRect.centerY() + textPaint.textSize * 0.35f, textPaint)

            val tx = signRect.right + 10f * s
            val rRight = rectF.right - 10f * s
            val tagText = if (item.osmMph > 0) "OSM ${item.osmMph}" else "MISSING"
            labelPaint.color = if (item.osmMph > 0) orange else amber
            labelPaint.textSize = 14f * s
            labelPaint.textAlign = Paint.Align.RIGHT
            val tagW = labelPaint.measureText(tagText) + 10f * s
            canvas.drawText(tagText, rRight, ry + rowH * 0.45f, labelPaint)

            textPaint.color = textPrimary
            textPaint.textSize = 16.5f * s
            textPaint.textAlign = Paint.Align.LEFT
            canvas.drawText(trimToWidth(item.road.ifBlank { "Unnamed road" }, (rRight - tx - tagW).coerceAtLeast(60f), textPaint), tx, ry + rowH * 0.45f, textPaint)

            val confPct = (item.conf * 100f).roundToInt()
            val sub = "${item.ts}  •  ${item.frames}f ${confPct}%"
            labelPaint.color = textMuted
            labelPaint.textSize = 13.5f * s
            labelPaint.textAlign = Paint.Align.LEFT
            canvas.drawText(trimToWidth(sub, (rRight - tx).coerceAtLeast(80f), labelPaint), tx, ry + rowH * 0.82f, labelPaint)
        }
    }

    private fun trimToWidth(text: String, maxW: Float, paint: Paint): String {
        if (paint.measureText(text) <= maxW) return text
        var out = text
        while (out.length > 3 && paint.measureText(out + "…") > maxW) {
            out = out.dropLast(1)
        }
        return out + "…"
    }

    private fun drawTwoLineText(
        canvas: Canvas,
        text: String,
        x: Float,
        y: Float,
        maxW: Float,
        lineH: Float,
        paint: Paint
    ) {
        if (paint.measureText(text) <= maxW) {
            canvas.drawText(text, x, y, paint)
            return
        }
        var split = text.length
        while (split > 1 && paint.measureText(text.substring(0, split)) > maxW) {
            split--
        }
        val space = text.lastIndexOf(' ', split)
        val cut = if (space > 4) space else split
        val line1 = text.substring(0, cut).trim()
        val line2 = trimToWidth(text.substring(cut).trim(), maxW, paint)
        canvas.drawText(line1, x, y, paint)
        canvas.drawText(line2, x, y + lineH, paint)
    }

    // -------------------------------------------------------------------------
    // High-Priority Alert Border Flash & Extra Vector Icons
    // -------------------------------------------------------------------------
    private fun drawAlertOverlay(
        canvas: Canvas,
        x: Float,
        y: Float,
        w: Float,
        h: Float,
        latest: TelemetryFrame?,
        s: Float
    ) {
        val alert = resolveActiveAlert(latest)
        if (alert.kind == ActiveAlertKind.NONE) return

        val pulse = (0.55 + 0.45 * sin(System.currentTimeMillis() / 160.0)).toFloat()
        val baseCol = when (alert.kind) {
            ActiveAlertKind.ES_GUARD -> red
            ActiveAlertKind.TORQUE_SAT -> amber
            ActiveAlertKind.CVT_HOT, ActiveAlertKind.OIL_HOT -> orange
            ActiveAlertKind.NONE -> return
        }
        val borderAlpha = (210f * pulse).roundToInt().coerceIn(80, 240)
        strokePaint.color = Color.argb(borderAlpha, Color.red(baseCol), Color.green(baseCol), Color.blue(baseCol))
        strokePaint.strokeWidth = 5.5f * s
        rectF.set(x + 2.5f * s, y + 2.5f * s, x + w - 2.5f * s, y + h - 2.5f * s)
        canvas.drawRoundRect(rectF, 11f * s, 11f * s, strokePaint)

        // Compact high-contrast warning pill near top center
        textPaint.textSize = 14.5f * s
        textPaint.textAlign = Paint.Align.CENTER
        val pillW = textPaint.measureText(alert.label) + 26f * s
        val pillH = 26f * s
        val px = x + (w - pillW) * 0.5f
        val py = y + 4f * s
        rectF.set(px, py, px + pillW, py + pillH)
        fillPaint.color = Color.argb(230, Color.red(baseCol), Color.green(baseCol), Color.blue(baseCol))
        canvas.drawRoundRect(rectF, 8f * s, 8f * s, fillPaint)
        textPaint.color = if (alert.kind == ActiveAlertKind.TORQUE_SAT) Color.rgb(15, 23, 42) else Color.WHITE
        canvas.drawText(alert.label, rectF.centerX(), rectF.centerY() + 5f * s, textPaint)
    }

    private fun drawSpeedIcon(canvas: Canvas, cx: Float, cy: Float, r: Float, speedMph: Float, s: Float) {
        strokePaint.color = cyan
        strokePaint.strokeWidth = 2.4f * s
        rectF.set(cx - r, cy - r, cx + r, cy + r)
        canvas.drawArc(rectF, 150f, 240f, false, strokePaint)
        val frac = (speedMph / 85f).coerceIn(0f, 1f)
        val ang = Math.toRadians((150.0 + frac * 240.0))
        strokePaint.color = amber
        strokePaint.strokeWidth = 2.8f * s
        canvas.drawLine(cx, cy, cx + (cos(ang) * r * 0.78).toFloat(), cy + (sin(ang) * r * 0.78).toFloat(), strokePaint)
        fillPaint.color = textPrimary
        canvas.drawCircle(cx, cy, 3f * s, fillPaint)
    }

    private fun drawSlopeIcon(canvas: Canvas, cx: Float, cy: Float, r: Float, gradePct: Float, s: Float) {
        val angDeg = (-gradePct * 2.5f).coerceIn(-25f, 25f)
        canvas.save()
        canvas.rotate(angDeg, cx, cy)
        strokePaint.color = violet
        strokePaint.strokeWidth = 2.6f * s
        canvas.drawLine(cx - r * 0.95f, cy + r * 0.35f, cx + r * 0.95f, cy + r * 0.35f, strokePaint)
        fillPaint.color = cyan
        rectF.set(cx - r * 0.55f, cy - r * 0.25f, cx + r * 0.55f, cy + r * 0.22f)
        canvas.drawRoundRect(rectF, 4f * s, 4f * s, fillPaint)
        canvas.restore()
    }

    // -------------------------------------------------------------------------
    // Vector Graph Icons (Left Gutter)
    // -------------------------------------------------------------------------
    private fun drawPedalIcon(canvas: Canvas, cx: Float, cy: Float, r: Float, gasOn: Boolean, brkOn: Boolean, s: Float) {
        val color = when {
            brkOn -> red
            gasOn -> cyan
            else -> textMuted
        }
        canvas.save()
        canvas.translate(cx, cy)
        // Pedal stem above
        strokePaint.color = color
        strokePaint.strokeWidth = 3.2f * s
        canvas.drawLine(0f, -r * 1.05f, 0f, -r * 0.55f, strokePaint)
        // Tilted gas pedal pad
        canvas.rotate(-12f)
        rectF.set(-r * 0.55f, -r * 0.65f, r * 0.55f, r * 0.95f)
        fillPaint.color = Color.argb(40, Color.red(color), Color.green(color), Color.blue(color))
        canvas.drawRoundRect(rectF, 5f * s, 5f * s, fillPaint)
        strokePaint.strokeWidth = 2.6f * s
        canvas.drawRoundRect(rectF, 5f * s, 5f * s, strokePaint)
        // Horizontal grip ribs
        strokePaint.strokeWidth = 2.0f * s
        for (k in -1..2) {
            val ry = k * r * 0.34f
            canvas.drawLine(-r * 0.34f, ry, r * 0.34f, ry, strokePaint)
        }
        canvas.restore()
    }

    private fun drawSteeringWheelIcon(canvas: Canvas, cx: Float, cy: Float, r: Float, steerDeg: Float, active: Boolean, s: Float) {
        val color = if (active) cyan else textMuted
        canvas.save()
        canvas.translate(cx, cy)
        canvas.rotate(-steerDeg.coerceIn(-120f, 120f))

        strokePaint.color = color
        strokePaint.strokeWidth = 3.6f * s
        canvas.drawCircle(0f, 0f, r, strokePaint)

        // Center hub
        fillPaint.color = Color.argb(60, Color.red(color), Color.green(color), Color.blue(color))
        canvas.drawCircle(0f, 0f, r * 0.28f, fillPaint)
        strokePaint.strokeWidth = 2.4f * s
        canvas.drawCircle(0f, 0f, r * 0.28f, strokePaint)

        // 3 spokes (left, right, bottom)
        strokePaint.strokeWidth = 3.0f * s
        canvas.drawLine(-r * 0.95f, -r * 0.08f, -r * 0.28f, 0f, strokePaint)
        canvas.drawLine(r * 0.28f, 0f, r * 0.95f, -r * 0.08f, strokePaint)
        canvas.drawLine(0f, r * 0.28f, 0f, r * 0.95f, strokePaint)
        canvas.restore()
    }

    private fun drawGearIcon(canvas: Canvas, cx: Float, cy: Float, r: Float, locked: Boolean, s: Float) {
        val color = if (locked) green else amber
        canvas.save()
        canvas.translate(cx, cy)
        strokePaint.color = color
        strokePaint.strokeWidth = 2.8f * s
        // 8 gear teeth around perimeter
        val teeth = 8
        for (i in 0 until teeth) {
            val ang = i * (2.0 * PI / teeth)
            val x1 = (cos(ang) * r * 0.72f).toFloat()
            val y1 = (sin(ang) * r * 0.72f).toFloat()
            val x2 = (cos(ang) * r * 1.05f).toFloat()
            val y2 = (sin(ang) * r * 1.05f).toFloat()
            canvas.drawLine(x1, y1, x2, y2, strokePaint)
        }
        fillPaint.color = Color.argb(40, Color.red(color), Color.green(color), Color.blue(color))
        canvas.drawCircle(0f, 0f, r * 0.74f, fillPaint)
        canvas.drawCircle(0f, 0f, r * 0.74f, strokePaint)
        strokePaint.strokeWidth = 2.4f * s
        canvas.drawCircle(0f, 0f, r * 0.30f, strokePaint)
        canvas.restore()
    }

    // -------------------------------------------------------------------------
    // Drawing helpers
    // -------------------------------------------------------------------------
    private fun drawCard(canvas: Canvas, l: Float, t: Float, r: Float, b: Float, radius: Float) {
        rectF.set(l, t, r, b)
        fillPaint.color = cardColor
        canvas.drawRoundRect(rectF, radius, radius, fillPaint)
        strokePaint.color = cardBorder
        strokePaint.strokeWidth = 1.5f
        canvas.drawRoundRect(rectF, radius, radius, strokePaint)
    }

    private fun drawMetricLabelValue(
        canvas: Canvas,
        x: Float,
        y: Float,
        w: Float,
        h: Float,
        label: String,
        value: String,
        sub: String,
        valColor: Int,
        s: Float
    ) {
        labelPaint.color = textMuted
        labelPaint.textSize = 14.5f * s
        labelPaint.textAlign = Paint.Align.LEFT
        canvas.drawText(label, x + 11f * s, y + 20f * s, labelPaint)

        textPaint.color = valColor
        textPaint.textSize = (h * 0.54f).coerceIn(25f * s, 44f * s)
        textPaint.textAlign = Paint.Align.LEFT
        canvas.drawText(value, x + 11f * s, y + h - 10f * s, textPaint)

        if (sub.isNotBlank()) {
            labelPaint.color = textMuted
            labelPaint.textSize = 15.5f * s
            labelPaint.textAlign = Paint.Align.RIGHT
            canvas.drawText(sub, x + w - 10f * s, y + h - 10f * s, labelPaint)
        }
    }

    private fun drawKeyValRow(
        canvas: Canvas,
        x: Float,
        y: Float,
        w: Float,
        key: String,
        value: String,
        valColor: Int,
        s: Float
    ) {
        labelPaint.color = textMuted
        labelPaint.textSize = 18f * s
        labelPaint.textAlign = Paint.Align.LEFT
        canvas.drawText(key, x, y, labelPaint)

        textPaint.color = valColor
        textPaint.textSize = 21f * s
        textPaint.textAlign = Paint.Align.RIGHT
        canvas.drawText(value, x + w, y, textPaint)
    }

    private fun drawTorqueCompareRow(
        canvas: Canvas,
        x: Float,
        y: Float,
        w: Float,
        key: String,
        liveVal: String,
        compareSub: String,
        valColor: Int,
        deltaColor: Int,
        s: Float
    ) {
        labelPaint.color = textMuted
        labelPaint.textSize = 18.5f * s
        labelPaint.textAlign = Paint.Align.LEFT
        canvas.drawText(key, x, y + 12f * s, labelPaint)

        textPaint.color = valColor
        textPaint.textSize = 22f * s
        textPaint.textAlign = Paint.Align.RIGHT
        canvas.drawText(liveVal, x + w, y + 6f * s, textPaint)

        labelPaint.color = deltaColor
        labelPaint.textSize = 14.5f * s
        labelPaint.textAlign = Paint.Align.RIGHT
        canvas.drawText(compareSub, x + w, y + 23f * s, labelPaint)
    }
}
