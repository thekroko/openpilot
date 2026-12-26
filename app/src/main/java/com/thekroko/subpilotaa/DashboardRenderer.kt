package com.thekroko.subpilotaa

import android.graphics.Canvas
import android.graphics.Color
import android.graphics.DashPathEffect
import android.graphics.Paint
import android.graphics.Path
import android.graphics.Rect
import android.graphics.RectF
import android.graphics.Typeface
import kotlin.math.abs
import kotlin.math.max
import kotlin.math.min
import kotlin.math.roundToInt

/**
 * Pure Android Canvas renderer shared by both Android Auto SurfaceCallback and Phone preview.
 * High-contrast dark automotive palette optimized for 8" Subaru Ascent widescreen displays.
 */
class DashboardRenderer {
    // Palette
    private val bgColor = Color.rgb(11, 15, 23)
    private val cardColor = Color.rgb(20, 27, 40)
    private val cardBorder = Color.rgb(38, 50, 72)
    private val gridColor = Color.argb(70, 148, 163, 184)
    private val textPrimary = Color.rgb(241, 245, 249)
    private val textMuted = Color.rgb(148, 163, 184)
    private val cyan = Color.rgb(56, 189, 248)
    private val cyanFill = Color.argb(55, 56, 189, 248)
    private val green = Color.rgb(34, 197, 94)
    private val amber = Color.rgb(250, 204, 21)
    private val orange = Color.rgb(251, 146, 60)
    private val red = Color.rgb(239, 68, 68)
    private val redFill = Color.argb(60, 239, 68, 68)
    private val slateLine = Color.rgb(148, 163, 184)

    private val fillPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply { style = Paint.Style.FILL }
    private val strokePaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        style = Paint.Style.STROKE
        strokeCap = Paint.Cap.ROUND
        strokeJoin = Paint.Join.ROUND
    }
    private val dashedPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        style = Paint.Style.STROKE
        strokeCap = Paint.Cap.ROUND
        pathEffect = DashPathEffect(floatArrayOf(10f, 7f), 0f)
    }
    private val textPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        typeface = Typeface.create(Typeface.SANS_SERIF, Typeface.BOLD)
    }
    private val labelPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        typeface = Typeface.create(Typeface.SANS_SERIF, Typeface.NORMAL)
    }
    private val pathA = Path()
    private val pathB = Path()
    private val pathC = Path()
    private val pathD = Path()
    private val rectF = RectF()

    fun draw(
        canvas: Canvas,
        bounds: Rect,
        tab: DashboardTab,
        status: ConnectionStatus,
        ip: String,
        history: List<TelemetryFrame>,
        density: Float = 1f
    ) {
        canvas.drawColor(bgColor)
        val pad = (10f * density).coerceAtLeast(8f)
        val left = bounds.left + pad
        val top = bounds.top + pad
        val right = bounds.right - pad
        val bottom = bounds.bottom - pad
        val w = right - left
        val h = bottom - top
        if (w < 120f || h < 120f) return

        val latest = history.lastOrNull()
        val scale = (min(w / 760f, h / 380f)).coerceIn(0.65f, 1.65f)

        // Top compact status bar
        val headerH = 40f * scale
        drawStatusHeader(canvas, left, top, w, headerH, tab, status, ip, latest, scale)

        val bodyTop = top + headerH + 8f * scale
        val bodyH = (bottom - bodyTop).coerceAtLeast(80f)

        if (latest == null) {
            drawWaitingOverlay(canvas, left, bodyTop, w, bodyH, status, ip, scale)
            return
        }

        when (tab) {
            DashboardTab.COMMA -> drawCommaTab(canvas, left, bodyTop, w, bodyH, latest, history, scale)
            DashboardTab.CAR -> drawCarTab(canvas, left, bodyTop, w, bodyH, latest, history, scale)
            DashboardTab.TUNE -> drawTuneTab(canvas, left, bodyTop, w, bodyH, latest, scale)
        }
    }

    private fun drawStatusHeader(
        canvas: Canvas,
        x: Float,
        y: Float,
        w: Float,
        h: Float,
        tab: DashboardTab,
        status: ConnectionStatus,
        ip: String,
        latest: TelemetryFrame?,
        s: Float
    ) {
        drawCard(canvas, x, y, x + w, y + h, 10f * s)

        val cy = y + h * 0.5f
        // Connection dot + status text
        val dotColor = when (status) {
            ConnectionStatus.LIVE -> green
            ConnectionStatus.DEMO -> amber
            ConnectionStatus.CONNECTING -> cyan
            else -> red
        }
        fillPaint.color = dotColor
        canvas.drawCircle(x + 16f * s, cy, 6f * s, fillPaint)

        val statusTxt = when (status) {
            ConnectionStatus.LIVE -> "LIVE"
            ConnectionStatus.DEMO -> "DEMO"
            ConnectionStatus.CONNECTING -> "SYNC"
            ConnectionStatus.SEARCHING -> "WAIT"
            ConnectionStatus.DISCONNECTED -> "OFF"
        }
        textPaint.color = dotColor
        textPaint.textSize = 14f * s
        textPaint.textAlign = Paint.Align.LEFT
        canvas.drawText(statusTxt, x + 28f * s, cy + 5f * s, textPaint)

        // Tab title
        textPaint.color = textPrimary
        textPaint.textSize = 17f * s
        canvas.drawText(tab.label.uppercase(), x + 86f * s, cy + 6f * s, textPaint)

        // Center road name
        val road = latest?.comma?.road?.takeIf { it.isNotBlank() } ?: if (ip.isNotBlank()) ip else "UDP :8766"
        labelPaint.color = textMuted
        labelPaint.textSize = 14f * s
        labelPaint.textAlign = Paint.Align.CENTER
        val trimmedRoad = if (road.length > 26) road.take(25) + "…" else road
        canvas.drawText(trimmedRoad, x + w * 0.53f, cy + 5f * s, labelPaint)

        // Right mode pill (ALPHA / ACC / MANUAL)
        if (latest != null) {
            val mode = latest.comma.longMode
            val pillColor = when {
                latest.comma.esGuard -> red
                mode == "ALPHA" && latest.comma.longActive -> cyan
                mode == "ACC" && latest.comma.enabled -> green
                latest.comma.madsActive -> Color.rgb(59, 130, 246)
                else -> Color.rgb(71, 85, 105)
            }
            val pillW = 94f * s
            val pillH = h - 12f * s
            val px = x + w - pillW - 8f * s
            val py = y + 6f * s
            fillPaint.color = Color.argb(45, Color.red(pillColor), Color.green(pillColor), Color.blue(pillColor))
            rectF.set(px, py, px + pillW, py + pillH)
            canvas.drawRoundRect(rectF, 7f * s, 7f * s, fillPaint)
            strokePaint.color = pillColor
            strokePaint.strokeWidth = 1.6f * s
            canvas.drawRoundRect(rectF, 7f * s, 7f * s, strokePaint)

            textPaint.color = pillColor
            textPaint.textSize = 14f * s
            textPaint.textAlign = Paint.Align.CENTER
            val label = if (latest.comma.esGuard) "ES GUARD" else mode
            canvas.drawText(label, px + pillW * 0.5f, cy + 5f * s, textPaint)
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
        val cy = y + h * 0.45f
        textPaint.color = textPrimary
        textPaint.textSize = 22f * s
        textPaint.textAlign = Paint.Align.CENTER
        val headline = if (status == ConnectionStatus.CONNECTING) {
            "Connecting to Comma 4 ($ip)..."
        } else {
            "Waiting for Comma 4 telemetry..."
        }
        canvas.drawText(headline, cx, cy, textPaint)

        labelPaint.color = textMuted
        labelPaint.textSize = 15f * s
        labelPaint.textAlign = Paint.Align.CENTER
        canvas.drawText("Connect Comma 4 to phone Wi-Fi hotspot (auto-discovers UDP :8766)", cx, cy + 30f * s, labelPaint)
        canvas.drawText("Or tap Demo in the phone app to preview live graphs", cx, cy + 54f * s, labelPaint)
    }

    // -------------------------------------------------------------------------
    // TAB 1: COMMA 4 (Speed/Limiter strip + EyeSight vs Comma Graph + Blendful Graph)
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
        val gap = 8f * s
        val stripH = (h * 0.21f).coerceIn(54f * s, 74f * s)
        drawCommaMetricStrip(canvas, x, y, w, stripH, cur, s)

        val graphsTop = y + stripH + gap
        val graphsH = h - stripH - gap
        val g1H = (graphsH - gap) * 0.52f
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
        val gap = 8f * s
        val col1W = w * 0.24f // Speed
        val col2W = w * 0.20f // Cruise / Target
        val col3W = w * 0.18f // Speed Limit Sign
        val col4W = w - col1W - col2W - col3W - gap * 3f // Active Limiter

        // 1. Speed
        drawCard(canvas, x, y, x + col1W, y + h, 10f * s)
        drawMetricLabelValue(
            canvas, x, y, col1W, h,
            "SPEED", "${cur.car.vMph.roundToInt()}", "mph", textPrimary, s
        )

        // 2. Set / Target
        val x2 = x + col1W + gap
        drawCard(canvas, x2, y, x2 + col2W, y + h, 10f * s)
        val cruiseStr = if (cur.comma.vCruise > 0f) "${cur.comma.vCruise.roundToInt()}" else "--"
        val tgtStr = if (cur.comma.vTarget > 0f && abs(cur.comma.vTarget - cur.comma.vCruise) >= 1.5f) {
            "→${cur.comma.vTarget.roundToInt()}"
        } else "set"
        drawMetricLabelValue(canvas, x2, y, col2W, h, "CRUISE", cruiseStr, tgtStr, cyan, s)

        // 3. Speed Limit sign (white sign with yellow outer border when sl_src == "camera")
        val x3 = x2 + col2W + gap
        drawCard(canvas, x3, y, x3 + col3W, y + h, 10f * s)
        val isCam = cur.comma.slSrc == "camera"
        val sl = cur.comma.speedLimit
        val signH = h - 10f * s
        val signW = (signH * 0.85f).coerceAtMost(col3W - 14f * s)
        val sx = x3 + (col3W - signW) * 0.5f
        val sy = y + 5f * s

        if (sl > 0) {
            rectF.set(sx, sy, sx + signW, sy + signH)
            fillPaint.color = Color.WHITE
            canvas.drawRoundRect(rectF, 6f * s, 6f * s, fillPaint)
            strokePaint.color = if (isCam) amber else Color.rgb(30, 41, 59)
            strokePaint.strokeWidth = if (isCam) 3.2f * s else 2f * s
            canvas.drawRoundRect(rectF, 6f * s, 6f * s, strokePaint)

            textPaint.color = Color.BLACK
            textPaint.textAlign = Paint.Align.CENTER
            textPaint.textSize = 8.5f * s
            canvas.drawText(if (isCam) "CAM LIMIT" else "LIMIT", sx + signW * 0.5f, sy + 12f * s, textPaint)

            val over10 = cur.car.vMph >= (sl + 10)
            textPaint.color = if (over10) Color.rgb(220, 38, 38) else Color.BLACK
            textPaint.textSize = (signH * 0.48f).coerceAtMost(26f * s)
            canvas.drawText("$sl", sx + signW * 0.5f, sy + signH - 8f * s, textPaint)
        } else {
            drawMetricLabelValue(canvas, x3, y, col3W, h, "LIMIT", "--", "none", textMuted, s)
        }

        // 4. Speed Limiter Attribution
        val x4 = x3 + col3W + gap
        drawCard(canvas, x4, y, x4 + col4W, y + h, 10f * s)
        val lim = cur.comma.limiter
        val limColor = when (lim) {
            "ES Guard" -> red
            "SCC-Vision", "SCC-Map", "Speed Limit" -> amber
            "Lead Car" -> orange
            "E2E Model" -> Color.rgb(192, 132, 252)
            "Cruise" -> cyan
            "Stock ACC" -> green
            else -> textMuted
        }
        labelPaint.color = textMuted
        labelPaint.textSize = 11f * s
        labelPaint.textAlign = Paint.Align.LEFT
        canvas.drawText("SPEED LIMITER", x4 + 12f * s, y + 17f * s, labelPaint)

        textPaint.color = limColor
        textPaint.textSize = 21f * s
        textPaint.textAlign = Paint.Align.LEFT
        canvas.drawText(lim, x4 + 12f * s, y + h - 12f * s, textPaint)

        if (cur.comma.lead) {
            labelPaint.color = if (cur.comma.leadS in 0.1f..1.5f) amber else textMuted
            labelPaint.textSize = 12f * s
            labelPaint.textAlign = Paint.Align.RIGHT
            canvas.drawText(
                String.format("Lead %.0fm (%.1fs)", cur.comma.leadM, cur.comma.leadS),
                x4 + col4W - 10f * s,
                y + 17f * s,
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
        drawCard(canvas, x, y, x + w, y + h, 10f * s)

        // Header + Legend
        val topPad = 24f * s
        textPaint.color = textPrimary
        textPaint.textSize = 13f * s
        textPaint.textAlign = Paint.Align.LEFT
        canvas.drawText("THROTTLE & BRAKE: COMMA 4 vs EYESIGHT", x + 12f * s, y + 17f * s, textPaint)

        val opThrPct = ((cur.comma.opThr - 1818).coerceAtLeast(0) * 100f / 6262f).coerceIn(0f, 100f)
        val esThrPct = ((cur.comma.esThr - 1818).coerceAtLeast(0) * 100f / 6262f).coerceIn(0f, 100f)
        val opBrkPct = (cur.comma.opBrk * 100f / 6000f).coerceIn(0f, 100f)
        val esBrkPct = (cur.comma.esBrk * 100f / 6000f).coerceIn(0f, 100f)

        labelPaint.textSize = 11.5f * s
        labelPaint.textAlign = Paint.Align.RIGHT
        val rx = x + w - 12f * s
        labelPaint.color = red
        val brkTxt = String.format("OP Brk %.0f%%  ES %.0f%%", opBrkPct, esBrkPct)
        canvas.drawText(brkTxt, rx, y + 17f * s, labelPaint)
        val brkW = labelPaint.measureText(brkTxt)

        labelPaint.color = cyan
        canvas.drawText(
            String.format("OP Thr %.0f%%  ES %.0f%%  |  ", opThrPct, esThrPct),
            rx - brkW,
            y + 17f * s,
            labelPaint
        )

        val gx = x + 12f * s
        val gy = y + topPad
        val gw = w - 24f * s
        val gh = (h - topPad - 10f * s).coerceAtLeast(24f)
        val midY = gy + gh * 0.56f // top 56% = throttle (up), bottom 44% = brake (down)

        // Grid & zero line
        strokePaint.color = gridColor
        strokePaint.strokeWidth = 1f * s
        canvas.drawLine(gx, midY, gx + gw, midY, strokePaint)
        canvas.drawLine(gx, gy, gx + gw, gy, strokePaint)
        canvas.drawLine(gx, gy + gh, gx + gw, gy + gh, strokePaint)

        if (history.size < 2) return
        val maxPts = 300
        val count = history.size
        val stepX = gw / (maxPts - 1).toFloat()
        val startIdx = maxPts - count

        pathA.reset() // OP throttle
        pathB.reset() // ES throttle (dashed)
        pathC.reset() // OP brake
        pathD.reset() // ES brake (dashed)

        for (i in 0 until count) {
            val f = history[i].comma
            val px = gx + (startIdx + i) * stepX
            val opT = ((f.opThr - 1818).coerceAtLeast(0) / 4500f).coerceIn(0f, 1f)
            val esT = ((f.esThr - 1818).coerceAtLeast(0) / 4500f).coerceIn(0f, 1f)
            val opB = (f.opBrk / 4500f).coerceIn(0f, 1f)
            val esB = (f.esBrk / 4500f).coerceIn(0f, 1f)

            val yOpT = midY - opT * (midY - gy - 3f * s)
            val yEsT = midY - esT * (midY - gy - 3f * s)
            val yOpB = midY + opB * (gy + gh - midY - 3f * s)
            val yEsB = midY + esB * (gy + gh - midY - 3f * s)

            if (f.esGuard || f.esAeb > 0) {
                fillPaint.color = redFill
                canvas.drawRect(px - stepX * 0.5f, gy, px + stepX * 0.5f, gy + gh, fillPaint)
            }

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

        dashedPaint.strokeWidth = 2.0f * s
        dashedPaint.color = amber
        canvas.drawPath(pathB, dashedPaint)
        dashedPaint.color = orange
        canvas.drawPath(pathD, dashedPaint)

        strokePaint.strokeWidth = 2.6f * s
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
        drawCard(canvas, x, y, x + w, y + h, 10f * s)

        val topPad = 24f * s
        textPaint.color = textPrimary
        textPaint.textSize = 13f * s
        textPaint.textAlign = Paint.Align.LEFT
        canvas.drawText("MODEL vs BLENDFUL LAT ACCEL (m/s²)", x + 12f * s, y + 17f * s, textPaint)

        // Blendful trust + Steer torque right legend
        val bfOn = cur.comma.bfTrust > 1f || abs(cur.comma.bfLat) > 0.01f
        labelPaint.textSize = 11.5f * s
        labelPaint.textAlign = Paint.Align.RIGHT
        val rx = x + w - 12f * s
        val trqStr = String.format("Trq %.0f%%%s", cur.comma.steerTrq, if (cur.comma.steerSat) " SAT" else "")
        labelPaint.color = if (cur.comma.steerSat) red else textMuted
        canvas.drawText(trqStr, rx, y + 17f * s, labelPaint)
        val trqW = labelPaint.measureText(trqStr)

        val bfStr = when {
            cur.comma.bfAround -> "GOING AROUND  |  "
            bfOn -> String.format("Blendful %.0f%% (Δ%+.2f)  |  ", cur.comma.bfTrust, cur.comma.bfLat)
            else -> "Blendful OFF  |  "
        }
        labelPaint.color = when {
            cur.comma.bfAround -> amber
            bfOn -> cyan
            else -> textMuted
        }
        canvas.drawText(bfStr, rx - trqW, y + 17f * s, labelPaint)

        val gx = x + 12f * s
        val gy = y + topPad
        val gw = w - 24f * s
        val gh = (h - topPad - 10f * s).coerceAtLeast(24f)
        val midY = gy + gh * 0.5f

        strokePaint.color = gridColor
        strokePaint.strokeWidth = 1f * s
        canvas.drawLine(gx, midY, gx + gw, midY, strokePaint)
        canvas.drawLine(gx, gy, gx + gw, gy, strokePaint)
        canvas.drawLine(gx, gy + gh, gx + gw, gy + gh, strokePaint)

        if (history.size < 2) return
        val maxLat = 2.6f // +/- 2.6 m/s^2 scale
        val maxPts = 300
        val count = history.size
        val stepX = gw / (maxPts - 1).toFloat()
        val startIdx = maxPts - count

        pathA.reset() // Raw Model
        pathB.reset() // Combined (Post-Blendful)
        pathC.reset() // Actual Car Lat Accel

        for (i in 0 until count) {
            val f = history[i].comma
            val px = gx + (startIdx + i) * stepX
            val yMod = midY - (f.modLat / maxLat).coerceIn(-1f, 1f) * (gh * 0.46f)
            val yComb = midY - (f.combLat / maxLat).coerceIn(-1f, 1f) * (gh * 0.46f)
            val yAct = midY - (f.actLat / maxLat).coerceIn(-1f, 1f) * (gh * 0.46f)

            if (abs(f.bfLat) > 0.02f) {
                fillPaint.color = cyanFill
                val yTop = min(yMod, yComb)
                val yBot = max(yMod, yComb)
                canvas.drawRect(px - stepX * 0.5f, yTop, px + stepX * 0.5f, yBot, fillPaint)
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

        dashedPaint.strokeWidth = 2.0f * s
        dashedPaint.color = amber
        canvas.drawPath(pathA, dashedPaint)

        strokePaint.strokeWidth = 1.8f * s
        strokePaint.color = green
        canvas.drawPath(pathC, strokePaint)

        strokePaint.strokeWidth = 2.7f * s
        strokePaint.color = cyan
        canvas.drawPath(pathB, strokePaint)
    }

    // -------------------------------------------------------------------------
    // TAB 2: CAR / CVT (Oil, CVT, Coolant Temps + RPM/TC Slip/Ratio + RPM Graph)
    // -------------------------------------------------------------------------
    private fun drawCarTab(
        canvas: Canvas,
        x: Float,
        y: Float,
        w: Float,
        h: Float,
        cur: TelemetryFrame,
        history: List<TelemetryFrame>,
        s: Float
    ) {
        val gap = 8f * s
        val row1H = (h * 0.28f).coerceIn(66f * s, 94f * s)
        val row2H = (h * 0.25f).coerceIn(58f * s, 82f * s)
        val colW = (w - gap * 2f) / 3f

        // Row 1: Oil Temp, CVT Fluid Temp, Coolant Temp
        drawTempCard(canvas, x, y, colW, row1H, "ENGINE OIL", cur.car.oilF, 140f, 225f, 245f, s)
        drawTempCard(canvas, x + colW + gap, y, colW, row1H, "CVT FLUID", cur.car.cvtF, 95f, 200f, 225f, s)
        drawTempCard(canvas, x + (colW + gap) * 2f, y, colW, row1H, "COOLANT", cur.car.coolantF, 150f, 210f, 225f, s)

        // Row 2: Gear/CVT Ratio, Engine/Trans RPM + TC Slip, Grade & Pedals
        val y2 = y + row1H + gap
        drawCard(canvas, x, y2, x + colW, y2 + row2H, 10f * s)
        val lockTxt = if (cur.car.cvtLock) "LOCK" else "OPEN"
        val ratioStr = if (cur.car.cvtRatio > 0.05f) String.format("%.2f:1", cur.car.cvtRatio) else "--"
        drawMetricLabelValue(
            canvas, x, y2, colW, row2H,
            "CVT GEAR  •  $lockTxt",
            "${cur.car.gear}  $ratioStr",
            "",
            if (cur.car.cvtLock) green else amber,
            s
        )

        val x2 = x + colW + gap
        drawCard(canvas, x2, y2, x2 + colW, y2 + row2H, 10f * s)
        val slipColor = when {
            cur.car.tcSlip > 280 -> orange
            cur.car.tcSlip > 120 -> amber
            else -> cyan
        }
        drawMetricLabelValue(
            canvas, x2, y2, colW, row2H,
            "RPM  /  TC SLIP",
            "${cur.car.rpm}",
            String.format("%+d", cur.car.tcSlip),
            slipColor,
            s
        )

        val x3 = x2 + colW + gap
        drawCard(canvas, x3, y2, x3 + colW, y2 + row2H, 10f * s)
        val gradeStr = String.format("%+.1f%%", cur.car.gradePct)
        val gradeCol = when {
            cur.car.gradePct >= 3.5f -> orange
            cur.car.gradePct <= -3.5f -> cyan
            else -> textPrimary
        }
        drawMetricLabelValue(
            canvas, x3, y2, colW, row2H,
            String.format("GRADE  •  BRK %.0f bar", cur.car.brakeBar),
            gradeStr,
            String.format("gas %.0f%%", cur.car.pedalPct),
            gradeCol,
            s
        )

        // Row 3: Scrolling RPM & Trans RPM Graph
        val y3 = y2 + row2H + gap
        val gH = (y + h - y3).coerceAtLeast(60f)
        drawRpmGraph(canvas, x, y3, w, gH, cur, history, s)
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
        s: Float
    ) {
        drawCard(canvas, x, y, x + w, y + h, 10f * s)
        val color = when {
            tempF == null -> textMuted
            tempF >= critF -> red
            tempF >= hotF -> amber
            tempF >= warmF -> green
            else -> cyan
        }
        val valTxt = if (tempF != null) String.format("%.0f°", tempF) else "--"
        val statusTxt = when {
            tempF == null -> "no CAN"
            tempF >= critF -> "HOT"
            tempF >= hotF -> "WARM"
            tempF >= warmF -> "OK"
            else -> "COLD"
        }
        drawMetricLabelValue(canvas, x, y, w, h, title, valTxt, statusTxt, color, s)

        // Subtle temperature progress bar at bottom of card
        if (tempF != null) {
            val barH = 5f * s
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

    private fun drawRpmGraph(
        canvas: Canvas,
        x: Float,
        y: Float,
        w: Float,
        h: Float,
        cur: TelemetryFrame,
        history: List<TelemetryFrame>,
        s: Float
    ) {
        drawCard(canvas, x, y, x + w, y + h, 10f * s)
        val topPad = 24f * s
        textPaint.color = textPrimary
        textPaint.textSize = 13f * s
        textPaint.textAlign = Paint.Align.LEFT
        canvas.drawText("ENGINE RPM (cyan) vs TRANS RPM (dashed) — 30s", x + 12f * s, y + 17f * s, textPaint)

        labelPaint.color = textMuted
        labelPaint.textSize = 12f * s
        labelPaint.textAlign = Paint.Align.RIGHT
        canvas.drawText(
            "Eng ${cur.car.rpm}  |  Trans ${cur.car.transRpm}  |  Slip ${cur.car.tcSlip}",
            x + w - 12f * s,
            y + 17f * s,
            labelPaint
        )

        val gx = x + 12f * s
        val gy = y + topPad
        val gw = w - 24f * s
        val gh = (h - topPad - 10f * s).coerceAtLeast(24f)

        strokePaint.color = gridColor
        strokePaint.strokeWidth = 1f * s
        canvas.drawLine(gx, gy, gx + gw, gy, strokePaint)
        canvas.drawLine(gx, gy + gh * 0.5f, gx + gw, gy + gh * 0.5f, strokePaint)
        canvas.drawLine(gx, gy + gh, gx + gw, gy + gh, strokePaint)

        if (history.size < 2) return
        val minRpm = 600f
        val maxRpm = max(3200f, history.maxOf { it.car.rpm }.toFloat() + 300f)
        val maxPts = 300
        val count = history.size
        val stepX = gw / (maxPts - 1).toFloat()
        val startIdx = maxPts - count

        pathA.reset()
        pathB.reset()
        for (i in 0 until count) {
            val c = history[i].car
            val px = gx + (startIdx + i) * stepX
            val yEng = gy + gh - ((c.rpm - minRpm) / (maxRpm - minRpm)).coerceIn(0f, 1f) * gh
            val yTr = gy + gh - ((c.transRpm - minRpm) / (maxRpm - minRpm)).coerceIn(0f, 1f) * gh
            if (i == 0) {
                pathA.moveTo(px, yEng)
                pathB.moveTo(px, yTr)
            } else {
                pathA.lineTo(px, yEng)
                pathB.lineTo(px, yTr)
            }
        }
        dashedPaint.strokeWidth = 2.0f * s
        dashedPaint.color = slateLine
        canvas.drawPath(pathB, dashedPaint)

        strokePaint.strokeWidth = 2.6f * s
        strokePaint.color = cyan
        canvas.drawPath(pathA, strokePaint)
    }

    // -------------------------------------------------------------------------
    // TAB 3: TUNE (Live Torque Cal, Lat Delay, Lead Radar, Comma 4 Health)
    // -------------------------------------------------------------------------
    private fun drawTuneTab(
        canvas: Canvas,
        x: Float,
        y: Float,
        w: Float,
        h: Float,
        cur: TelemetryFrame,
        s: Float
    ) {
        val gap = 10f * s
        val leftW = (w - gap) * 0.52f
        val rightW = w - gap - leftW

        // Left Card: Live Lateral Torque Parameters
        drawCard(canvas, x, y, x + leftW, y + h, 12f * s)
        val lx = x + 16f * s
        textPaint.color = textPrimary
        textPaint.textSize = 15f * s
        textPaint.textAlign = Paint.Align.LEFT
        canvas.drawText("LIVE TORQUE CALIBRATION", lx, y + 26f * s, textPaint)

        val calCol = if (cur.tune.ltpValid) green else amber
        textPaint.color = calCol
        textPaint.textAlign = Paint.Align.RIGHT
        canvas.drawText(
            if (cur.tune.ltpValid) "VALID (${cur.tune.calPerc}%)" else "LEARNING (${cur.tune.calPerc}%)",
            x + leftW - 16f * s,
            y + 26f * s,
            textPaint
        )

        // Progress bar
        val barY = y + 38f * s
        val barW = leftW - 32f * s
        val barH = 10f * s
        fillPaint.color = Color.rgb(30, 41, 59)
        rectF.set(lx, barY, lx + barW, barY + barH)
        canvas.drawRoundRect(rectF, 5f * s, 5f * s, fillPaint)
        fillPaint.color = calCol
        rectF.set(lx, barY, lx + barW * (cur.tune.calPerc / 100f).coerceIn(0f, 1f), barY + barH)
        canvas.drawRoundRect(rectF, 5f * s, 5f * s, fillPaint)

        val kvTop = barY + 26f * s
        val kvStep = ((h - (kvTop - y) - 14f * s) / 4f).coerceAtLeast(32f * s)
        drawKeyValRow(canvas, lx, kvTop, barW, "Lat Accel Factor (LAF)", String.format("%.3f", cur.tune.laf), cyan, s)
        drawKeyValRow(canvas, lx, kvTop + kvStep, barW, "Friction Coeff", String.format("%.3f", cur.tune.fric), textPrimary, s)
        drawKeyValRow(canvas, lx, kvTop + kvStep * 2f, barW, "Lat Accel Offset", String.format("%+.3f m/s²", cur.tune.off), textPrimary, s)
        drawKeyValRow(canvas, lx, kvTop + kvStep * 3f, barW, "Effective Lat Delay", String.format("%.3f s", cur.tune.latDelay), amber, s)

        // Right Column: Lead Radar (top) + Device Health (bottom)
        val rx = x + leftW + gap
        val topH = (h - gap) * 0.48f
        val botH = h - gap - topH

        // Top Right: Lead Radar
        drawCard(canvas, rx, y, rx + rightW, y + topH, 12f * s)
        textPaint.color = textPrimary
        textPaint.textSize = 15f * s
        textPaint.textAlign = Paint.Align.LEFT
        canvas.drawText("LEAD RADAR", rx + 16f * s, y + 26f * s, textPaint)

        if (cur.comma.lead) {
            val gapCol = when {
                cur.comma.leadS in 0.1f..1.1f -> red
                cur.comma.leadS in 1.1f..1.8f -> amber
                else -> green
            }
            textPaint.color = gapCol
            textPaint.textSize = 34f * s
            textPaint.textAlign = Paint.Align.LEFT
            canvas.drawText(String.format("%.1f m", cur.comma.leadM), rx + 16f * s, y + topH * 0.64f, textPaint)

            textPaint.color = textPrimary
            textPaint.textSize = 22f * s
            textPaint.textAlign = Paint.Align.RIGHT
            canvas.drawText(String.format("%.2f s", cur.comma.leadS), rx + rightW - 16f * s, y + topH * 0.60f, textPaint)

            labelPaint.color = textMuted
            labelPaint.textSize = 13f * s
            labelPaint.textAlign = Paint.Align.LEFT
            canvas.drawText(
                String.format("Lead speed: %.0f mph  •  Steer: %+.1f°", cur.comma.leadMph, cur.car.steerDeg),
                rx + 16f * s,
                y + topH - 14f * s,
                labelPaint
            )
        } else {
            textPaint.color = textMuted
            textPaint.textSize = 22f * s
            textPaint.textAlign = Paint.Align.LEFT
            canvas.drawText("Clear Road", rx + 16f * s, y + topH * 0.62f, textPaint)
        }

        // Bottom Right: Comma 4 Health
        val by = y + topH + gap
        drawCard(canvas, rx, by, rx + rightW, by + botH, 12f * s)
        textPaint.color = textPrimary
        textPaint.textSize = 15f * s
        textPaint.textAlign = Paint.Align.LEFT
        canvas.drawText("COMMA 4 DEVICE", rx + 16f * s, by + 26f * s, textPaint)

        val dTop = by + 50f * s
        val dStep = ((botH - 58f * s) / 3f).coerceAtLeast(24f * s)
        val dW = rightW - 32f * s
        val cpuCol = when {
            cur.tune.cpuC >= 80f -> red
            cur.tune.cpuC >= 68f -> amber
            else -> green
        }
        val battCol = when {
            cur.tune.battV in 0.1f..12.1f -> red
            cur.tune.battV in 12.1f..12.6f -> amber
            else -> green
        }
        drawKeyValRow(canvas, rx + 16f * s, dTop, dW, "CPU Temp", String.format("%.1f °C", cur.tune.cpuC), cpuCol, s)
        drawKeyValRow(canvas, rx + 16f * s, dTop + dStep, dW, "Fan Speed", "${cur.tune.fanPct}%", textPrimary, s)
        drawKeyValRow(canvas, rx + 16f * s, dTop + dStep * 2f, dW, "12V Battery", String.format("%.2f V", cur.tune.battV), battCol, s)
    }

    // -------------------------------------------------------------------------
    // Drawing helpers
    // -------------------------------------------------------------------------
    private fun drawCard(canvas: Canvas, l: Float, t: Float, r: Float, b: Float, radius: Float) {
        rectF.set(l, t, r, b)
        fillPaint.color = cardColor
        canvas.drawRoundRect(rectF, radius, radius, fillPaint)
        strokePaint.color = cardBorder
        strokePaint.strokeWidth = 1.4f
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
        labelPaint.textSize = 11f * s
        labelPaint.textAlign = Paint.Align.LEFT
        canvas.drawText(label, x + 12f * s, y + 18f * s, labelPaint)

        textPaint.color = valColor
        textPaint.textSize = (h * 0.42f).coerceIn(18f * s, 30f * s)
        textPaint.textAlign = Paint.Align.LEFT
        canvas.drawText(value, x + 12f * s, y + h - 16f * s, textPaint)

        if (sub.isNotBlank()) {
            labelPaint.color = textMuted
            labelPaint.textSize = 12f * s
            labelPaint.textAlign = Paint.Align.RIGHT
            canvas.drawText(sub, x + w - 10f * s, y + h - 16f * s, labelPaint)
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
        labelPaint.textSize = 14f * s
        labelPaint.textAlign = Paint.Align.LEFT
        canvas.drawText(key, x, y, labelPaint)

        textPaint.color = valColor
        textPaint.textSize = 16f * s
        textPaint.textAlign = Paint.Align.RIGHT
        canvas.drawText(value, x + w, y, textPaint)
    }
}
