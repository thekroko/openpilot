package com.thekroko.subpilotaa

import android.content.Context
import android.net.wifi.WifiManager
import android.os.Handler
import android.os.Looper
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.Response
import okhttp3.WebSocket
import okhttp3.WebSocketListener
import org.json.JSONObject
import java.net.DatagramPacket
import java.net.DatagramSocket
import java.net.InetSocketAddress
import java.util.concurrent.CopyOnWriteArraySet
import java.util.concurrent.TimeUnit
import java.util.concurrent.atomic.AtomicBoolean

object TelemetryClient {
    const val DEFAULT_PORT = 8765
    const val UDP_DISCOVERY_PORT = 8766
    private const val PREFS_NAME = "subpilot_aa_prefs"
    private const val KEY_LAST_IP = "last_ip"
    private const val KEY_MANUAL_IP = "manual_ip"

    private val mainHandler = Handler(Looper.getMainLooper())
    private val listeners = CopyOnWriteArraySet<() -> Unit>()
    private val started = AtomicBoolean(false)

    val history = TelemetryHistory(300)
    private val demoGen = DemoTelemetryGenerator()

    @Volatile var status: ConnectionStatus = ConnectionStatus.DISCONNECTED
        private set
    @Volatile var activeIp: String = ""
        private set
    @Volatile var manualIp: String = ""
        private set
    @Volatile var demoMode: Boolean = false
        private set
    @Volatile var lastError: String = ""
        private set
    @Volatile var lastNavSummary: String = ""
        private set
    @Volatile var pendingDestLabel: String = ""
        private set

    private var activeNavManeuverJson: String? = null
    private var activeNavIsActive: Boolean = false
    private var pendingDestJson: String? = null

    private var appContext: Context? = null
    private var ws: WebSocket? = null
    private var udpThread: Thread? = null
    private var udpSocket: DatagramSocket? = null
    private var multicastLock: WifiManager.MulticastLock? = null
    private var reconnectScheduled = false

    private val httpClient: OkHttpClient by lazy {
        OkHttpClient.Builder()
            .connectTimeout(4, TimeUnit.SECONDS)
            .readTimeout(0, TimeUnit.MILLISECONDS)
            .pingInterval(5, TimeUnit.SECONDS)
            .build()
    }

    private val demoRunnable = object : Runnable {
        override fun run() {
            if (!demoMode) return
            history.push(demoGen.nextFrame())
            notifyListeners()
            mainHandler.postDelayed(this, 100L)
        }
    }

    private val reconnectRunnable = Runnable {
        reconnectScheduled = false
        if (!demoMode && started.get()) {
            connectCurrentTarget()
        }
    }

    private val navHeartbeatRunnable = object : Runnable {
        override fun run() {
            val payload = activeNavManeuverJson
            if (activeNavIsActive && !payload.isNullOrBlank()) {
                sendText(payload)
                mainHandler.postDelayed(this, 2000L)
            }
        }
    }

    fun sendText(json: String): Boolean {
        return try {
            ws?.send(json) ?: false
        } catch (_: Exception) {
            false
        }
    }

    fun updateNavManeuver(json: String, summary: String) {
        val isActive = json.contains("\"active\":true")
        activeNavIsActive = isActive
        activeNavManeuverJson = if (isActive) json else null
        lastNavSummary = if (isActive) summary else ""
        sendText(json)
        mainHandler.removeCallbacks(navHeartbeatRunnable)
        if (isActive) {
            mainHandler.postDelayed(navHeartbeatRunnable, 2000L)
        }
        notifyListeners()
    }

    fun setPendingNavDestination(lat: Double, lon: Double, placeName: String) {
        val payload = JSONObject().apply {
            put("type", "nav_destination")
            put("lat", lat)
            put("lon", lon)
            put("place_name", placeName)
        }.toString()
        pendingDestJson = payload
        pendingDestLabel = "$placeName (${String.format("%.4f, %.4f", lat, lon)})"
        if (sendText(payload)) {
            pendingDestJson = null
        }
        notifyListeners()
    }

    fun clearNavDestination() {
        pendingDestJson = null
        pendingDestLabel = ""
        sendText("{\"type\":\"nav_destination\",\"clear\":true}")
        notifyListeners()
    }

    fun initAndStart(context: Context) {
        val ctx = context.applicationContext
        appContext = ctx
        val prefs = ctx.getSharedPreferences(PREFS_NAME, Context.MODE_PRIVATE)
        if (manualIp.isBlank()) {
            manualIp = prefs.getString(KEY_MANUAL_IP, "")?.trim() ?: ""
        }
        if (activeIp.isBlank()) {
            activeIp = manualIp.ifBlank { prefs.getString(KEY_LAST_IP, "")?.trim() ?: "" }
        }
        if (started.compareAndSet(false, true)) {
            startUdpDiscovery(ctx)
            if (!demoMode) {
                connectCurrentTarget()
            }
        }
    }

    fun addListener(listener: () -> Unit) {
        listeners.add(listener)
    }

    fun removeListener(listener: () -> Unit) {
        listeners.remove(listener)
    }

    fun setManualIp(ip: String) {
        val clean = ip.trim()
        manualIp = clean
        appContext?.getSharedPreferences(PREFS_NAME, Context.MODE_PRIVATE)
            ?.edit()?.putString(KEY_MANUAL_IP, clean)?.apply()
        if (clean.isNotBlank()) {
            activeIp = clean
            if (demoMode) {
                setDemoMode(false)
            } else {
                reconnectNow()
            }
        } else {
            reconnectNow()
        }
    }

    fun setDemoMode(enabled: Boolean) {
        if (demoMode == enabled) return
        demoMode = enabled
        history.clear()
        if (enabled) {
            cancelSocket()
            status = ConnectionStatus.DEMO
            lastError = ""
            // Pre-fill a few seconds so graphs look alive immediately
            repeat(80) { history.push(demoGen.nextFrame()) }
            mainHandler.removeCallbacks(demoRunnable)
            mainHandler.post(demoRunnable)
        } else {
            mainHandler.removeCallbacks(demoRunnable)
            status = ConnectionStatus.SEARCHING
            connectCurrentTarget()
        }
        notifyListeners()
    }

    fun reconnectNow() {
        if (demoMode) return
        cancelSocket()
        connectCurrentTarget()
    }

    private fun cancelSocket() {
        mainHandler.removeCallbacks(reconnectRunnable)
        reconnectScheduled = false
        try {
            ws?.close(1000, "reconnecting")
        } catch (_: Exception) {
        }
        ws = null
    }

    private fun connectCurrentTarget() {
        if (demoMode) return
        val ip = manualIp.ifBlank { activeIp }
        if (ip.isBlank()) {
            status = ConnectionStatus.SEARCHING
            lastError = "Listening for Comma 4 on UDP :$UDP_DISCOVERY_PORT"
            notifyListeners()
            return
        }
        cancelSocket()
        status = ConnectionStatus.CONNECTING
        lastError = ""
        notifyListeners()

        val url = "ws://$ip:$DEFAULT_PORT/ws"
        val req = Request.Builder().url(url).build()
        ws = httpClient.newWebSocket(req, object : WebSocketListener() {
            override fun onOpen(webSocket: WebSocket, response: Response) {
                if (demoMode || webSocket !== ws) return
                status = ConnectionStatus.LIVE
                activeIp = ip
                lastError = ""
                appContext?.getSharedPreferences(PREFS_NAME, Context.MODE_PRIVATE)
                    ?.edit()?.putString(KEY_LAST_IP, ip)?.apply()
                // Flush any shared NavDestination or active Maps maneuver on connect
                pendingDestJson?.let {
                    if (webSocket.send(it)) {
                        pendingDestJson = null
                    }
                }
                if (activeNavIsActive) {
                    activeNavManeuverJson?.let { webSocket.send(it) }
                }
                notifyListeners()
            }

            override fun onMessage(webSocket: WebSocket, text: String) {
                if (demoMode || webSocket !== ws) return
                val frame = TelemetryParser.parse(text) ?: return
                history.push(frame)
                if (status != ConnectionStatus.LIVE) {
                    status = ConnectionStatus.LIVE
                }
                notifyListeners()
            }

            override fun onClosed(webSocket: WebSocket, code: Int, reason: String) {
                if (webSocket !== ws || demoMode) return
                status = ConnectionStatus.SEARCHING
                scheduleReconnect()
                notifyListeners()
            }

            override fun onFailure(webSocket: WebSocket, t: Throwable, response: Response?) {
                if (webSocket !== ws || demoMode) return
                status = ConnectionStatus.SEARCHING
                lastError = t.message ?: "Connection failed"
                scheduleReconnect()
                notifyListeners()
            }
        })
    }

    private fun scheduleReconnect() {
        if (reconnectScheduled || demoMode) return
        reconnectScheduled = true
        mainHandler.postDelayed(reconnectRunnable, 2000L)
    }

    private fun startUdpDiscovery(context: Context) {
        if (udpThread != null) return
        try {
            val wm = context.applicationContext.getSystemService(Context.WIFI_SERVICE) as? WifiManager
            multicastLock = wm?.createMulticastLock("subpilot_udp_discovery")?.apply {
                setReferenceCounted(false)
                acquire()
            }
        } catch (_: Exception) {
        }

        udpThread = Thread({
            while (started.get()) {
                try {
                    val sock = DatagramSocket(null).apply {
                        reuseAddress = true
                        broadcast = true
                        soTimeout = 3000
                        bind(InetSocketAddress(UDP_DISCOVERY_PORT))
                    }
                    udpSocket = sock
                    val buf = ByteArray(512)
                    val packet = DatagramPacket(buf, buf.size)
                    while (started.get()) {
                        try {
                            sock.receive(packet)
                            val text = String(packet.data, 0, packet.length, Charsets.UTF_8)
                            val obj = JSONObject(text)
                            if (obj.optInt("subpilot_telemetry", 0) == 1) {
                                val senderIp = packet.address?.hostAddress?.trim() ?: continue
                                if (senderIp.isNotBlank() && manualIp.isBlank()) {
                                    val changed = senderIp != activeIp
                                    activeIp = senderIp
                                    if (!demoMode && (changed || status != ConnectionStatus.LIVE)) {
                                        mainHandler.post {
                                            if (!demoMode && status != ConnectionStatus.LIVE) {
                                                connectCurrentTarget()
                                            }
                                        }
                                    }
                                }
                            }
                        } catch (_: java.net.SocketTimeoutException) {
                            // Normal polling timeout
                        } catch (_: Exception) {
                            // Ignore malformed UDP packets
                        }
                    }
                } catch (_: Exception) {
                    try {
                        Thread.sleep(2000L)
                    } catch (_: InterruptedException) {
                        break
                    }
                } finally {
                    try {
                        udpSocket?.close()
                    } catch (_: Exception) {
                    }
                    udpSocket = null
                }
            }
        }, "subpilot-udp-discovery").apply {
            isDaemon = true
            start()
        }
    }

    private fun notifyListeners() {
        for (l in listeners) {
            try {
                l.invoke()
            } catch (_: Exception) {
            }
        }
    }
}
