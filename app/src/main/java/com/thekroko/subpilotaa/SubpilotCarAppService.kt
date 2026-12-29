package com.thekroko.subpilotaa

import android.content.Intent
import android.content.pm.ApplicationInfo
import android.graphics.Rect
import android.net.Uri
import android.os.Handler
import android.os.Looper
import android.os.SystemClock
import android.view.Surface
import androidx.car.app.AppManager
import androidx.car.app.CarAppService
import androidx.car.app.CarContext
import androidx.car.app.CarToast
import androidx.car.app.HostException
import androidx.car.app.Screen
import androidx.car.app.Session
import androidx.car.app.SurfaceCallback
import androidx.car.app.SurfaceContainer
import androidx.car.app.annotations.ExperimentalCarApi
import androidx.car.app.constraints.ConstraintManager
import androidx.car.app.model.Action
import androidx.car.app.model.ActionStrip
import androidx.car.app.model.CarColor
import androidx.car.app.model.CarIcon
import androidx.car.app.model.Header
import androidx.car.app.model.ItemList
import androidx.car.app.model.ListTemplate
import androidx.car.app.model.Row
import androidx.car.app.model.Template
import androidx.car.app.navigation.model.MapController
import androidx.car.app.navigation.model.MapWithContentTemplate
import androidx.car.app.navigation.model.PanModeListener
import androidx.car.app.validation.HostValidator
import androidx.core.graphics.drawable.IconCompat
import androidx.lifecycle.DefaultLifecycleObserver
import androidx.lifecycle.LifecycleOwner
import kotlin.math.abs

class SubpilotCarAppService : CarAppService() {
    override fun createHostValidator(): HostValidator {
        return if ((applicationInfo.flags and ApplicationInfo.FLAG_DEBUGGABLE) != 0) {
            HostValidator.ALLOW_ALL_HOSTS_VALIDATOR
        } else {
            HostValidator.Builder(applicationContext)
                .addAllowedHosts(androidx.car.app.R.array.hosts_allowlist_sample)
                .build()
        }
    }

    override fun onCreateSession(): Session = SubpilotSession()
}

class SubpilotSession : Session() {
    override fun onCreateScreen(intent: Intent): Screen = DashboardScreen(carContext)
}

class DashboardScreen(carContext: CarContext) : Screen(carContext), SurfaceCallback, DefaultLifecycleObserver {
    private val renderer = DashboardRenderer()
    private val handler = Handler(Looper.getMainLooper())

    private var activeTab: DashboardTab = DashboardTab.COMMA
    private var surface: Surface? = null
    private var surfaceWidth: Int = 0
    private var surfaceHeight: Int = 0
    private var surfaceDpi: Int = 160
    private var visibleArea: Rect = Rect()
    private var isResumed: Boolean = false

    // Horizontal swipe state (supports both onFling and slow drag via onScroll)
    private var scrollAccumX: Float = 0f
    private var lastScrollEventMs: Long = 0L
    private var lastSwipeSwitchMs: Long = 0L
    private var lastSnoozeBtnVisible: Boolean = false
    private var lastSnoozeInvalidateMs: Long = 0L

    private val renderTick = object : Runnable {
        override fun run() {
            if (!isResumed) return
            val latestZones = TelemetryClient.history.latest()?.zones
            val snoozeVis = latestZones != null && latestZones.enabled && latestZones.activeName.isNotBlank() && !latestZones.snoozed
            val nowMs = SystemClock.uptimeMillis()
            if (snoozeVis != lastSnoozeBtnVisible && (nowMs - lastSnoozeInvalidateMs) >= 1500L) {
                lastSnoozeBtnVisible = snoozeVis
                lastSnoozeInvalidateMs = nowMs
                invalidate()
            }
            drawFrame()
            handler.postDelayed(this, 66L)
        }
    }

    init {
        lifecycle.addObserver(this)
        TelemetryClient.initAndStart(carContext)
        carContext.getCarService(AppManager::class.java).setSurfaceCallback(this)
    }

    override fun onResume(owner: LifecycleOwner) {
        isResumed = true
        handler.removeCallbacks(renderTick)
        handler.post(renderTick)
    }

    override fun onPause(owner: LifecycleOwner) {
        isResumed = false
        handler.removeCallbacks(renderTick)
    }

    override fun onDestroy(owner: LifecycleOwner) {
        isResumed = false
        handler.removeCallbacks(renderTick)
        surface = null
    }

    override fun onSurfaceAvailable(surfaceContainer: SurfaceContainer) {
        surface = surfaceContainer.surface
        surfaceWidth = surfaceContainer.width
        surfaceHeight = surfaceContainer.height
        surfaceDpi = surfaceContainer.dpi.coerceAtLeast(120)
        drawFrame()
    }

    override fun onVisibleAreaChanged(visibleArea: Rect) {
        this.visibleArea = Rect(visibleArea)
        drawFrame()
    }

    override fun onStableAreaChanged(stableArea: Rect) {
        // Ignored intentionally: we use full top (y = 0) + visibleArea.bottom so no dead top band remains.
    }

    override fun onSurfaceDestroyed(surfaceContainer: SurfaceContainer) {
        surface = null
    }

    override fun onClick(x: Float, y: Float) {
        val hit = renderer.hitTestTab(x, y)
        if (hit != null) {
            selectTab(hit)
            return
        }
        if (activeTab == DashboardTab.NAV) {
            val homeSlot = renderer.hitTestNavAction(x, y)
            if (homeSlot == 1 || homeSlot == 2) {
                launchSavedHome(homeSlot)
                return
            }
        }
        if (activeTab == DashboardTab.TUNE) {
            val key = renderer.hitTestToggle(x, y)
            if (key != null) {
                val cur = TelemetryClient.history.latest()?.toggles ?: TogglesTelemetry()
                val nextVal = when (key) {
                    "strict_zones" -> !cur.strictZones
                    "scc_map" -> !cur.sccMap
                    "scc_vision" -> !cur.sccVision
                    "cam_signs" -> !cur.camSigns
                    else -> return
                }
                if (TelemetryClient.setToggle(key, nextVal)) {
                    CarToast.makeText(carContext, "$key → ${if (nextVal) "ON" else "OFF"}", CarToast.LENGTH_SHORT).show()
                } else {
                    CarToast.makeText(carContext, "Not connected to Comma 4", CarToast.LENGTH_SHORT).show()
                }
                return
            }
        }
        if (activeTab == DashboardTab.ZONES && renderer.hitTestZonesSnooze(x, y)) {
            val zName = TelemetryClient.history.latest()?.zones?.activeName ?: ""
            val label = zName.ifBlank { "strict zone" }
            if (TelemetryClient.snoozeStrictZone(zName)) {
                CarToast.makeText(carContext, "Snoozed $label for this pass", CarToast.LENGTH_SHORT).show()
            } else {
                CarToast.makeText(carContext, "Not connected to Comma 4", CarToast.LENGTH_SHORT).show()
            }
        }
    }

    private fun launchSavedHome(slot: Int) {
        val place = SavedPlacesStore.getHome(carContext, slot)
        if (place == null) {
            CarToast.makeText(carContext, "Set Home $slot in phone app first", CarToast.LENGTH_SHORT).show()
            return
        }
        TelemetryClient.setPendingNavDestination(place.lat, place.lon, place.label)
        CarToast.makeText(carContext, "Navigating to ${place.label} (C4 + Maps)", CarToast.LENGTH_SHORT).show()
        try {
            val navIntent = Intent(CarContext.ACTION_NAVIGATE, Uri.parse("geo:${place.lat},${place.lon}"))
            carContext.startCarApp(navIntent)
        } catch (_: HostException) {
            CarToast.makeText(carContext, "Sent to Comma 4 (start Maps manually)", CarToast.LENGTH_SHORT).show()
        } catch (_: Exception) {
        }
    }

    override fun onFling(velocityX: Float, velocityY: Float) {
        if (abs(velocityX) < 300f || abs(velocityX) <= abs(velocityY)) return
        val now = SystemClock.uptimeMillis()
        if (now - lastSwipeSwitchMs < 350L) return
        lastSwipeSwitchMs = now
        scrollAccumX = 0f
        if (velocityX < 0f) {
            selectTab(activeTab.next())
        } else {
            selectTab(activeTab.prev())
        }
    }

    override fun onScroll(distanceX: Float, distanceY: Float) {
        val now = SystemClock.uptimeMillis()
        if (now - lastSwipeSwitchMs < 350L) return
        if (now - lastScrollEventMs > 450L) {
            scrollAccumX = 0f
        }
        lastScrollEventMs = now
        if (abs(distanceX) > abs(distanceY)) {
            scrollAccumX += distanceX
            val threshold = (surfaceWidth * 0.14f).coerceIn(85f, 160f)
            if (scrollAccumX >= threshold) {
                lastSwipeSwitchMs = now
                scrollAccumX = 0f
                selectTab(activeTab.next())
            } else if (scrollAccumX <= -threshold) {
                lastSwipeSwitchMs = now
                scrollAccumX = 0f
                selectTab(activeTab.prev())
            }
        }
    }

    private fun selectTab(tab: DashboardTab) {
        if (activeTab == tab) return
        activeTab = tab
        invalidate()
        drawFrame()
    }

    private fun drawFrame() {
        val srf = surface ?: return
        if (!srf.isValid || surfaceWidth <= 0 || surfaceHeight <= 0) return

        val density = surfaceDpi / 160f
        // Always start at top = 0 so Android Auto's stuck visibleArea.top (~90px dead band after
        // ActionStrip auto-hides) is reclaimed 100%, while still respecting visibleArea.bottom for the dock!
        val left = if (!visibleArea.isEmpty) visibleArea.left else 0
        val right = if (!visibleArea.isEmpty) visibleArea.right else surfaceWidth
        val bottom = if (!visibleArea.isEmpty) visibleArea.bottom else surfaceHeight
        val drawRect = Rect(left, 0, right, bottom)

        var canvas: android.graphics.Canvas? = null
        try {
            canvas = srf.lockCanvas(null)
            if (canvas != null) {
                renderer.draw(
                    canvas = canvas,
                    bounds = drawRect,
                    tab = activeTab,
                    status = TelemetryClient.status,
                    ip = TelemetryClient.activeIp,
                    history = TelemetryClient.history.snapshot(),
                    density = density,
                    showInlineTabs = false,
                    home1 = SavedPlacesStore.getHome(carContext, 1),
                    home2 = SavedPlacesStore.getHome(carContext, 2),
                    thermalHistory = TelemetryClient.thermalHistory.snapshot(),
                    trip = TelemetryClient.tripTracker.snapshot(),
                    eventMarks = TelemetryClient.eventMarkCount
                )
            }
        } catch (_: Exception) {
        } finally {
            if (canvas != null) {
                try {
                    srf.unlockCanvasAndPost(canvas)
                } catch (_: Exception) {
                }
            }
        }
    }

    private fun buildTabRow(tab: DashboardTab, subtitle: String, iconRes: Int): Row {
        val selected = activeTab == tab
        val icon = CarIcon.Builder(IconCompat.createWithResource(carContext, iconRes))
            .setTint(if (selected) CarColor.BLUE else CarColor.DEFAULT)
            .build()
        val title = if (selected) "● ${tab.label}" else tab.label
        return Row.Builder()
            .setTitle(title)
            .addText(subtitle)
            .setImage(icon, Row.IMAGE_TYPE_ICON)
            .setOnClickListener { selectTab(tab) }
            .build()
    }

    @OptIn(ExperimentalCarApi::class)
    override fun onGetTemplate(): Template {
        // Using CATEGORY_POI + MapWithContentTemplate lets Google Maps stay actively navigating
        // while subpilot AA is open (Android Auto only kicks Google Maps out for CATEGORY_NAVIGATION apps).
        val maxListItems = try {
            carContext.getCarService(ConstraintManager::class.java)
                .getContentLimit(ConstraintManager.CONTENT_LIMIT_TYPE_LIST)
                .coerceAtLeast(6)
        } catch (_: Exception) {
            6
        }
        val listBuilder = ItemList.Builder()
            .addItem(buildTabRow(DashboardTab.COMMA, "Throttle • Brake • Lane", R.drawable.ic_tab_comma))
            .addItem(buildTabRow(DashboardTab.SPEED, "Speed • Accel • Grade", R.drawable.ic_tab_speed))
            .addItem(buildTabRow(DashboardTab.CAR, "Temps • RPM • CVT", R.drawable.ic_tab_car))
            .addItem(buildTabRow(DashboardTab.TUNE, "Torque • Trip • Toggles", R.drawable.ic_tab_tune))
            .addItem(buildTabRow(DashboardTab.NAV, "Live Maps Bridge", R.drawable.ic_tab_nav))
            .addItem(buildTabRow(DashboardTab.ZONES, "Strict Zones • OSM Signs", R.drawable.ic_tab_zones))
        var itemCount = 6

        val home1 = SavedPlacesStore.getHome(carContext, 1)
        if (home1 != null && itemCount < maxListItems) {
            listBuilder.addItem(
                Row.Builder()
                    .setTitle("Go: ${home1.label}")
                    .addText("Send to C4 + Maps")
                    .setOnClickListener { launchSavedHome(1) }
                    .build()
            )
            itemCount++
        }
        val home2 = SavedPlacesStore.getHome(carContext, 2)
        if (home2 != null && itemCount < maxListItems) {
            listBuilder.addItem(
                Row.Builder()
                    .setTitle("Go: ${home2.label}")
                    .addText("Send to C4 + Maps")
                    .setOnClickListener { launchSavedHome(2) }
                    .build()
            )
        }

        val contentTemplate = ListTemplate.Builder()
            .setHeader(Header.Builder().setTitle("subpilot").build())
            .setSingleList(listBuilder.build())
            .build()

        // Always-available 1-tap Mark Event button (+ dynamic Snooze button when a Strict Zone is active)
        val markIcon = CarIcon.Builder(IconCompat.createWithResource(carContext, R.drawable.ic_mark_event))
            .setTint(CarColor.YELLOW)
            .build()
        val actionStripBuilder = ActionStrip.Builder()
            .addAction(
                Action.Builder()
                    .setTitle("Mark")
                    .setIcon(markIcon)
                    .setOnClickListener {
                        if (TelemetryClient.markEvent("aa")) {
                            CarToast.makeText(
                                carContext,
                                "Marked event #${TelemetryClient.eventMarkCount} on Comma 4",
                                CarToast.LENGTH_SHORT
                            ).show()
                        } else {
                            CarToast.makeText(
                                carContext,
                                "Not connected to Comma 4",
                                CarToast.LENGTH_SHORT
                            ).show()
                        }
                    }
                    .build()
            )
        val latestZones = TelemetryClient.history.latest()?.zones
        if (latestZones != null && latestZones.enabled && latestZones.activeName.isNotBlank() && !latestZones.snoozed) {
            val snoozeIcon = CarIcon.Builder(IconCompat.createWithResource(carContext, R.drawable.ic_snooze))
                .setTint(CarColor.YELLOW)
                .build()
            actionStripBuilder.addAction(
                Action.Builder()
                    .setTitle("Snooze")
                    .setIcon(snoozeIcon)
                    .setOnClickListener {
                        val zName = TelemetryClient.history.latest()?.zones?.activeName ?: ""
                        val label = zName.ifBlank { "strict zone" }
                        if (TelemetryClient.snoozeStrictZone(zName)) {
                            CarToast.makeText(carContext, "Snoozed $label for this pass", CarToast.LENGTH_SHORT).show()
                        } else {
                            CarToast.makeText(carContext, "Not connected to Comma 4", CarToast.LENGTH_SHORT).show()
                        }
                    }
                    .build()
            )
        }
        val actionStrip = actionStripBuilder.build()

        // Action.PAN in MapController unlocks horizontal swipe gestures on the custom right Canvas
        val mapController = MapController.Builder()
            .setMapActionStrip(
                ActionStrip.Builder()
                    .addAction(Action.PAN)
                    .build()
            )
            .setPanModeListener(PanModeListener { _ -> })
            .build()

        return MapWithContentTemplate.Builder()
            .setContentTemplate(contentTemplate)
            .setActionStrip(actionStrip)
            .setMapController(mapController)
            .build()
    }
}
