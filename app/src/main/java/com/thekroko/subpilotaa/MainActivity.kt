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
import androidx.appcompat.app.AlertDialog
import androidx.appcompat.app.AppCompatActivity

class MainActivity : AppCompatActivity() {
    private val handler = Handler(Looper.getMainLooper())
    private var activeTab = DashboardTab.COMMA
    private lateinit var previewView: DashboardPreviewView
    private lateinit var ipInput: EditText
    private lateinit var demoBtn: Button
    private lateinit var navPermBtn: Button
    private lateinit var home1Btn: Button
    private lateinit var home2Btn: Button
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

        // Row 2: Home 1 & Home 2 quick-launch bar (tap = Go C4 + Maps, long-press = Edit)
        val homeBar = LinearLayout(this).apply {
            orientation = LinearLayout.HORIZONTAL
            layoutParams = LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT,
                ViewGroup.LayoutParams.WRAP_CONTENT
            ).apply { topMargin = (6 * d).toInt() }
        }
        home1Btn = Button(this).apply {
            setOnClickListener { onHomeButtonClick(1) }
            setOnLongClickListener { showEditHomeDialog(1); true }
            layoutParams = LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f).apply {
                marginEnd = (6 * d).toInt()
            }
        }
        home2Btn = Button(this).apply {
            setOnClickListener { onHomeButtonClick(2) }
            setOnLongClickListener { showEditHomeDialog(2); true }
            layoutParams = LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f).apply {
                marginEnd = (6 * d).toInt()
            }
        }
        val markBtn = Button(this).apply {
            text = "★ Mark"
            setTextColor(Color.rgb(15, 23, 42))
            setBackgroundColor(Color.rgb(250, 204, 21))
            setOnClickListener {
                if (TelemetryClient.markEvent("phone")) {
                    Toast.makeText(this@MainActivity, "Marked event #${TelemetryClient.eventMarkCount} on Comma 4", Toast.LENGTH_SHORT).show()
                } else {
                    Toast.makeText(this@MainActivity, "Not connected to Comma 4", Toast.LENGTH_SHORT).show()
                }
            }
            layoutParams = LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.WRAP_CONTENT,
                ViewGroup.LayoutParams.WRAP_CONTENT
            )
        }
        homeBar.addView(home1Btn)
        homeBar.addView(home2Btn)
        homeBar.addView(markBtn)
        updateHomeButtons()
        root.addView(homeBar)

        // Row 3: Status line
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
                textSize = 12f
                minWidth = 0
                minimumWidth = 0
                setPadding((4 * d).toInt(), (6 * d).toInt(), (4 * d).toInt(), (6 * d).toInt())
                setOnClickListener {
                    activeTab = tab
                    previewView.activeTab = tab
                    updateTabButtons()
                    previewView.invalidate()
                }
                layoutParams = LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f).apply {
                    marginEnd = if (tab != DashboardTab.entries.last()) (4 * d).toInt() else 0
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
                    AlertDialog.Builder(this)
                        .setTitle(dest.name)
                        .setMessage(String.format("%.5f, %.5f\nSend to Comma 4 & start Google Maps, or save as a Home button?", dest.lat, dest.lon))
                        .setPositiveButton("Go Now (C4 + Maps)") { _, _ ->
                            TelemetryClient.setPendingNavDestination(dest.lat, dest.lon, dest.name)
                            SavedPlacesStore.launchPhoneMapsNavigation(this, dest.lat, dest.lon)
                            updateStatusText()
                        }
                        .setNeutralButton("Save Home 1") { _, _ ->
                            SavedPlacesStore.saveHome(this, 1, SavedPlace(dest.name.take(22), dest.lat, dest.lon, dest.name))
                            TelemetryClient.setPendingNavDestination(dest.lat, dest.lon, dest.name)
                            updateHomeButtons()
                            Toast.makeText(this, "Saved Home 1: ${dest.name}", Toast.LENGTH_SHORT).show()
                        }
                        .setNegativeButton("Save Home 2") { _, _ ->
                            SavedPlacesStore.saveHome(this, 2, SavedPlace(dest.name.take(22), dest.lat, dest.lon, dest.name))
                            TelemetryClient.setPendingNavDestination(dest.lat, dest.lon, dest.name)
                            updateHomeButtons()
                            Toast.makeText(this, "Saved Home 2: ${dest.name}", Toast.LENGTH_SHORT).show()
                        }
                        .show()
                } else {
                    Toast.makeText(this, "Could not resolve coordinates from shared Maps link", Toast.LENGTH_LONG).show()
                }
            }
        }
    }

    private fun onHomeButtonClick(slot: Int) {
        val place = SavedPlacesStore.getHome(this, slot)
        if (place == null) {
            showEditHomeDialog(slot)
            return
        }
        TelemetryClient.setPendingNavDestination(place.lat, place.lon, place.label)
        Toast.makeText(this, "C4 + Maps → ${place.label}", Toast.LENGTH_SHORT).show()
        SavedPlacesStore.launchPhoneMapsNavigation(this, place.lat, place.lon)
        updateStatusText()
    }

    private fun showEditHomeDialog(slot: Int) {
        val cur = SavedPlacesStore.getHome(this, slot)
        val d = resources.displayMetrics.density
        val box = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setPadding((18 * d).toInt(), (12 * d).toInt(), (18 * d).toInt(), (4 * d).toInt())
        }
        val labelEt = EditText(this).apply {
            hint = "Label (e.g. Home / VT Home)"
            setText(cur?.label ?: "Home $slot")
            isSingleLine = true
        }
        val addrEt = EditText(this).apply {
            hint = "Address, Google Maps link, or lat, lon"
            setText(cur?.address?.ifBlank { if (cur != null) "${cur.lat}, ${cur.lon}" else "" } ?: "")
            isSingleLine = true
        }
        box.addView(labelEt)
        box.addView(addrEt)

        AlertDialog.Builder(this)
            .setTitle("Configure Home $slot (long-press to edit)")
            .setView(box)
            .setPositiveButton("Save") { _, _ ->
                val lbl = labelEt.text.toString().trim().ifBlank { "Home $slot" }
                val query = addrEt.text.toString().trim()
                if (query.isBlank()) return@setPositiveButton
                Toast.makeText(this, "Resolving $lbl...", Toast.LENGTH_SHORT).show()
                ShareDestinationResolver.resolveAsync(this, query) { dest ->
                    runOnUiThread {
                        if (dest != null) {
                            SavedPlacesStore.saveHome(this, slot, SavedPlace(lbl, dest.lat, dest.lon, query))
                            updateHomeButtons()
                            Toast.makeText(this, "Saved $lbl (${String.format("%.4f, %.4f", dest.lat, dest.lon)})", Toast.LENGTH_LONG).show()
                        } else {
                            Toast.makeText(this, "Could not resolve address/coordinates", Toast.LENGTH_LONG).show()
                        }
                    }
                }
            }
            .setNegativeButton("Cancel", null)
            .show()
    }

    private fun updateHomeButtons() {
        val h1 = SavedPlacesStore.getHome(this, 1)
        val h2 = SavedPlacesStore.getHome(this, 2)
        home1Btn.text = if (h1 != null) "⌂ ${h1.label}" else "Set Home 1"
        home1Btn.setBackgroundColor(if (h1 != null) Color.rgb(22, 42, 68) else Color.rgb(30, 41, 59))
        home1Btn.setTextColor(Color.WHITE)

        home2Btn.text = if (h2 != null) "⌂ ${h2.label}" else "Set Home 2"
        home2Btn.setBackgroundColor(if (h2 != null) Color.rgb(22, 42, 68) else Color.rgb(30, 41, 59))
        home2Btn.setTextColor(Color.WHITE)
    }

    override fun onResume() {
        super.onResume()
        updateNavPermButton()
        updateHomeButtons()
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
                if (kotlin.math.abs(dx) < 24f && kotlin.math.abs(dy) < 24f) {
                    if (activeTab == DashboardTab.TUNE) {
                        val key = renderer.hitTestToggle(event.x, event.y)
                        if (key != null) {
                            val cur = TelemetryClient.history.latest()?.toggles ?: TogglesTelemetry()
                            val nextVal = when (key) {
                                "strict_zones" -> !cur.strictZones
                                "scc_map" -> !cur.sccMap
                                "scc_vision" -> !cur.sccVision
                                "cam_signs" -> !cur.camSigns
                                else -> false
                            }
                            if (TelemetryClient.setToggle(key, nextVal)) {
                                Toast.makeText(context, "$key → ${if (nextVal) "ON" else "OFF"}", Toast.LENGTH_SHORT).show()
                            } else {
                                Toast.makeText(context, "Not connected to Comma 4", Toast.LENGTH_SHORT).show()
                            }
                            return true
                        }
                    }
                    if (activeTab == DashboardTab.ZONES && renderer.hitTestZonesSnooze(event.x, event.y)) {
                        val zName = TelemetryClient.history.latest()?.zones?.activeName ?: ""
                        if (TelemetryClient.snoozeStrictZone(zName)) {
                            Toast.makeText(context, "Snoozed $zName for this pass", Toast.LENGTH_SHORT).show()
                        } else {
                            Toast.makeText(context, "Not connected to Comma 4", Toast.LENGTH_SHORT).show()
                        }
                        return true
                    }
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
            showInlineTabs = false,
            home1 = SavedPlacesStore.getHome(context, 1),
            home2 = SavedPlacesStore.getHome(context, 2),
            thermalHistory = TelemetryClient.thermalHistory.snapshot(),
            trip = TelemetryClient.tripTracker.snapshot(),
            eventMarks = TelemetryClient.eventMarkCount
        )
    }
}
