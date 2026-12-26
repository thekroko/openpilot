package com.thekroko.subpilotaa

import android.content.Intent
import android.content.pm.ApplicationInfo
import android.graphics.Rect
import android.os.Handler
import android.os.Looper
import android.view.Surface
import androidx.car.app.AppManager
import androidx.car.app.CarAppService
import androidx.car.app.CarContext
import androidx.car.app.Screen
import androidx.car.app.Session
import androidx.car.app.SurfaceCallback
import androidx.car.app.SurfaceContainer
import androidx.car.app.model.Action
import androidx.car.app.model.ActionStrip
import androidx.car.app.model.CarColor
import androidx.car.app.model.CarIcon
import androidx.car.app.model.Template
import androidx.car.app.navigation.model.NavigationTemplate
import androidx.car.app.validation.HostValidator
import androidx.core.graphics.drawable.IconCompat
import androidx.lifecycle.DefaultLifecycleObserver
import androidx.lifecycle.LifecycleOwner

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
    private var stableArea: Rect = Rect()
    private var isResumed: Boolean = false

    private val renderTick = object : Runnable {
        override fun run() {
            if (!isResumed) return
            drawFrame()
            handler.postDelayed(this, 66L) // ~15 fps smooth updates for 10 Hz telemetry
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
        this.stableArea = Rect(stableArea)
        drawFrame()
    }

    override fun onSurfaceDestroyed(surfaceContainer: SurfaceContainer) {
        surface = null
    }

    override fun onClick(x: Float, y: Float) {
        val hit = renderer.hitTestTab(x, y)
        if (hit != null) {
            selectTab(hit)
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
        // Prefer visibleArea so dashboard expands cleanly when Android Auto auto-hides its ActionStrip,
        // eliminating empty blank space while our inline header tab switcher stays visible 100% of the time.
        val drawRect = when {
            !visibleArea.isEmpty -> Rect(visibleArea)
            else -> Rect(0, 0, surfaceWidth, surfaceHeight)
        }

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
                    showInlineTabs = true
                )
            }
        } catch (_: Exception) {
            // Surface can be released asynchronously by head unit
        } finally {
            if (canvas != null) {
                try {
                    srf.unlockCanvasAndPost(canvas)
                } catch (_: Exception) {
                }
            }
        }
    }

    private fun iconAction(resId: Int, tab: DashboardTab): Action {
        val tint = if (activeTab == tab) CarColor.BLUE else CarColor.DEFAULT
        val icon = CarIcon.Builder(IconCompat.createWithResource(carContext, resId))
            .setTint(tint)
            .build()
        return Action.Builder()
            .setIcon(icon)
            .setOnClickListener { selectTab(tab) }
            .build()
    }

    override fun onGetTemplate(): Template {
        // Android Auto NavigationTemplate ActionStrip permits max 4 actions & max 1 text label.
        val strip = ActionStrip.Builder()
            .addAction(
                Action.Builder()
                    .setTitle(activeTab.label)
                    .setOnClickListener { selectTab(activeTab.next()) }
                    .build()
            )
            .addAction(iconAction(R.drawable.ic_tab_comma, DashboardTab.COMMA))
            .addAction(iconAction(R.drawable.ic_tab_car, DashboardTab.CAR))
            .addAction(iconAction(R.drawable.ic_tab_tune, DashboardTab.TUNE))
            .build()

        return NavigationTemplate.Builder()
            .setActionStrip(strip)
            .build()
    }
}
