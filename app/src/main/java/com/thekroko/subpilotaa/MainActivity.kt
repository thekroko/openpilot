package com.thekroko.subpilotaa

import android.content.Context
import android.content.Intent
import android.graphics.Canvas
import android.graphics.Color
import android.graphics.Rect
import android.os.Bundle
import android.os.Handler
import android.os.Looper
import android.provider.Settings
import android.text.InputType
import android.view.Gravity
import android.view.MotionEvent
import android.view.View
import android.view.ViewGroup
import android.widget.Button
import android.widget.EditText
import android.widget.LinearLayout
import android.widget.TextView
import android.widget.Toast
import androidx.appcompat.app.AppCompatActivity

class MainActivity : AppCompatActivity() {
    private val handler = Handler(Looper.getMainLooper())
    private var activeTab = DashboardTab.COMMA
    private lateinit var previewView: DashboardPreviewView
    private lateinit var ipInput: EditText
    private lateinit var demoBtn: Button
    private lateinit var navPermBtn: Button
    private lateinit var statusLine: TextView
    private val tabButtons = mutableMapOf<DashboardTab, Button>()

    private val refreshTick = object : Runnable {
        override fun run() {
            previewView.invalidate()
            updateStatusText()
            handler.postDelayed(this, 66L)
        }
    }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        TelemetryClient.initAndStart(this)

        val d = resources.displayMetrics.density
        val pad = (10 * d).toInt()

        val root = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setBackgroundColor(Color.rgb(11, 15, 23))
            setPadding(pad, (28 * d).toInt(), pad, pad)
        }

        // Row 1: IP input + Connect + Demo toggle
        val topBar = LinearLayout(this).apply {
            orientation = LinearLayout.HORIZONTAL
            gravity = Gravity.CENTER_VERTICAL
        }

        ipInput = EditText(this).apply {
            hint = "Comma 4 IP (auto UDP :8766)"
            setText(TelemetryClient.manualIp.ifBlank { TelemetryClient.activeIp })
            setTextColor(Color.WHITE)
            setHintTextColor(Color.rgb(148, 163, 184))
            setBackgroundColor(Color.rgb(20, 27, 40))
            setPadding((10 * d).toInt(), (8 * d).toInt(), (10 * d).toInt(), (8 * d).toInt())
            inputType = InputType.TYPE_CLASS_TEXT or InputType.TYPE_TEXT_VARIATION_URI
            isSingleLine = true
            layoutParams = LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f).apply {
                marginEnd = (6 * d).toInt()
            }
        }
        topBar.addView(ipInput)

        val connectBtn = Button(this).apply {
            text = "Connect"
            setTextColor(Color.WHITE)
            setBackgroundColor(Color.rgb(37, 99, 235))
            setOnClickListener {
                TelemetryClient.setManualIp(ipInput.text.toString())
                updateDemoButton()
            }
            layoutParams = LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.WRAP_CONTENT,
                ViewGroup.LayoutParams.WRAP_CONTENT
            ).apply { marginEnd = (6 * d).toInt() }
        }
        topBar.addView(connectBtn)

        demoBtn = Button(this).apply {
            setOnClickListener {
                TelemetryClient.setDemoMode(!TelemetryClient.demoMode)
                updateDemoButton()
            }
            layoutParams = LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.WRAP_CONTENT,
                ViewGroup.LayoutParams.WRAP_CONTENT
            ).apply { marginEnd = (6 * d).toInt() }
        }
        updateDemoButton()
        topBar.addView(demoBtn)

        navPermBtn = Button(this).apply {
            setOnClickListener {
                try {
                    startActivity(Intent(Settings.ACTION_NOTIFICATION_LISTENER_SETTINGS))
                } catch (_: Exception) {
                    Toast.makeText(this@MainActivity, "Open Settings → Notification access → subpilot AA", Toast.LENGTH_LONG).show()
                }
            }
        }
        updateNavPermButton()
        topBar.addView(navPermBtn)
        root.addView(topBar)

        // Row 2: Status line
        statusLine = TextView(this).apply {
            textSize = 12f
            setTextColor(Color.rgb(148, 163, 184))
            setPadding(0, (6 * d).toInt(), 0, (6 * d).toInt())
        }
        root.addView(statusLine)

        // Row 3: Tab bar
        val tabBar = LinearLayout(this).apply {
            orientation = LinearLayout.HORIZONTAL
            layoutParams = LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT,
                ViewGroup.LayoutParams.WRAP_CONTENT
            ).apply { bottomMargin = (6 * d).toInt() }
        }
        for (tab in DashboardTab.entries) {
            val btn = Button(this).apply {
                text = tab.label
                setOnClickListener {
                    activeTab = tab
                    previewView.activeTab = tab
                    updateTabButtons()
                    previewView.invalidate()
                }
                layoutParams = LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f).apply {
                    marginEnd = if (tab != DashboardTab.entries.last()) (6 * d).toInt() else 0
                }
            }
            tabButtons[tab] = btn
            tabBar.addView(btn)
        }
        updateTabButtons()
        root.addView(tabBar)

        // Row 4: Full live Canvas preview (exact same renderer used on Android Auto!)
        previewView = DashboardPreviewView(this).apply {
            activeTab = this@MainActivity.activeTab
            onSwipeTab = { delta ->
                activeTab = if (delta > 0) activeTab.next() else activeTab.prev()
                this.activeTab = activeTab
                updateTabButtons()
                invalidate()
            }
            layoutParams = LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT,
                0,
                1f
            )
        }
        root.addView(previewView)
        setContentView(root)
        handleShareIntent(intent)
    }

    override fun onNewIntent(intent: Intent) {
        super.onNewIntent(intent)
        setIntent(intent)
        handleShareIntent(intent)
    }

    private fun handleShareIntent(intent: Intent?) {
        if (intent == null) return
        val raw = when (intent.action) {
            Intent.ACTION_SEND -> intent.getStringExtra(Intent.EXTRA_TEXT)
            Intent.ACTION_VIEW -> intent.dataString
            else -> null
        } ?: return
        if (raw.isBlank()) return
        Toast.makeText(this, "Resolving shared destination for Comma 4...", Toast.LENGTH_SHORT).show()
        ShareDestinationResolver.resolveAsync(this, raw) { dest ->
            runOnUiThread {
                if (dest != null) {
                    TelemetryClient.setPendingNavDestination(dest.lat, dest.lon, dest.name)
                    Toast.makeText(
                        this,
                        "Sent to Comma 4: ${dest.name} (${String.format("%.4f, %.4f", dest.lat, dest.lon)})",
                        Toast.LENGTH_LONG
                    ).show()
                    updateStatusText()
                } else {
                    Toast.makeText(this, "Could not resolve coordinates from shared Maps link", Toast.LENGTH_LONG).show()
                }
            }
        }
    }

    override fun onResume() {
        super.onResume()
        updateNavPermButton()
        handler.removeCallbacks(refreshTick)
        handler.post(refreshTick)
    }

    override fun onPause() {
        super.onPause()
        handler.removeCallbacks(refreshTick)
    }

    private fun updateDemoButton() {
        if (TelemetryClient.demoMode) {
            demoBtn.text = "Live"
            demoBtn.setBackgroundColor(Color.rgb(217, 119, 6))
            demoBtn.setTextColor(Color.WHITE)
        } else {
            demoBtn.text = "Demo"
            demoBtn.setBackgroundColor(Color.rgb(51, 65, 85))
            demoBtn.setTextColor(Color.WHITE)
        }
    }

    private fun updateTabButtons() {
        for ((tab, btn) in tabButtons) {
            if (tab == activeTab) {
                btn.setBackgroundColor(Color.rgb(14, 165, 233))
                btn.setTextColor(Color.BLACK)
            } else {
                btn.setBackgroundColor(Color.rgb(30, 41, 59))
                btn.setTextColor(Color.rgb(226, 232, 240))
            }
        }
    }

    private fun updateNavPermButton() {
        val granted = MapsNavParser.isListenerEnabled(this)
        if (granted) {
            navPermBtn.text = "Nav ✓"
            navPermBtn.setBackgroundColor(Color.rgb(22, 163, 74))
            navPermBtn.setTextColor(Color.WHITE)
        } else {
            navPermBtn.text = "Nav Off"
            navPermBtn.setBackgroundColor(Color.rgb(180, 83, 9))
            navPermBtn.setTextColor(Color.WHITE)
        }
    }

    private fun updateStatusText() {
        val ip = TelemetryClient.activeIp.ifBlank { "auto-discovering" }
        val err = TelemetryClient.lastError
        val nav = TelemetryClient.lastNavSummary
        val dest = TelemetryClient.pendingDestLabel
        statusLine.text = buildString {
            append("Status: ").append(TelemetryClient.status.name)
            append("  •  Target: ").append(ip)
            if (nav.isNotBlank()) {
                append("  •  Maps: ").append(nav.take(36))
            } else if (dest.isNotBlank()) {
                append("  •  Dest: ").append(dest.take(36))
            } else if (err.isNotBlank() && TelemetryClient.status != ConnectionStatus.LIVE) {
                append("  •  ").append(err)
            }
        }
    }
}

class DashboardPreviewView(context: Context) : View(context) {
    private val renderer = DashboardRenderer()
    private val drawBounds = Rect()
    private var touchDownX = 0f
    private var touchDownY = 0f
    var activeTab: DashboardTab = DashboardTab.COMMA
    var onSwipeTab: ((Int) -> Unit)? = null

    override fun onTouchEvent(event: MotionEvent): Boolean {
        when (event.actionMasked) {
            MotionEvent.ACTION_DOWN -> {
                touchDownX = event.x
                touchDownY = event.y
                return true
            }
            MotionEvent.ACTION_UP -> {
                val dx = event.x - touchDownX
                val dy = event.y - touchDownY
                if (kotlin.math.abs(dx) > 70f && kotlin.math.abs(dx) > kotlin.math.abs(dy)) {
                    onSwipeTab?.invoke(if (dx < 0f) 1 else -1)
                    return true
                }
            }
        }
        return super.onTouchEvent(event)
    }

    override fun onDraw(canvas: Canvas) {
        super.onDraw(canvas)
        drawBounds.set(0, 0, width, height)
        renderer.draw(
            canvas = canvas,
            bounds = drawBounds,
            tab = activeTab,
            status = TelemetryClient.status,
            ip = TelemetryClient.activeIp,
            history = TelemetryClient.history.snapshot(),
            density = resources.displayMetrics.density,
            showInlineTabs = false
        )
    }
}
