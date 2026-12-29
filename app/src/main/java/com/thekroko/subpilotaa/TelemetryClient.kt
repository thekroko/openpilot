package com.thekroko.subpilotaa

import android.content.Context
import android.net.ConnectivityManager
import android.net.LinkProperties
import android.net.Network
import android.net.NetworkCapabilities
import android.net.NetworkRequest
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
import java.net.Inet4Address
import java.net.InetSocketAddress
import java.util.concurrent.CopyOnWriteArraySet
import java.util.concurrent.TimeUnit
import java.util.concurrent.atomic.AtomicBoolean

object TelemetryClient {
    const val DEFAULT_PORT = 8765
    const val UDP_DISCOVERY_PORT = 8766
    const val COMMA_AP_IP = "192.168.43.1"
    private const val PREFS_NAME = "subpilot_aa_prefs"
    private const val KEY_LAST_IP = "last_ip"
    private const val KEY_MANUAL_IP = "manual_ip"

    private val mainHandler = Handler(Looper.getMainLooper())
    private val listeners = CopyOnWriteArraySet<() -> Unit>()
    private val started = AtomicBoolean(false)

    val history = TelemetryHistory(300)
    val thermalHistory = ThermalHistory(200, 5.0)
    val tripTracker = TripTracker()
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
    @Volatile var lastNavManeuver: String = "none"
        private set
    @Volatile var lastNavDistM: Float = 0f
        private set
    @Volatile var lastNavRoad: String = ""
        private set
    @Volatile var lastNavRawText: String = ""
        private set
    @Volatile var lastNavSentMs: Long = 0L
        private set
    @Volatile var lastNavSendOk: Boolean = false
        private set
    @Volatile var listenerConnected: Boolean = false
        private set
    @Volatile var navNotificationCount: Int = 0
        private set
    @Volatile var pendingDestLabel: String = ""
        private set
    @Volatile var pendingDestSent: Boolean = false
        private set
    @Volatile var eventMarkCount: Int = 0
        private set
    @Volatile var lastEventMarkMs: Long = 0L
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
    @Volatile private var wifiNetwork: Network? = null
    @Volatile private var wifiHttpClient: OkHttpClient? = null
    @Volatile private var detectedCommaApIp: String = ""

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
            val f = demoGen.nextFrame()
            history.push(f)
            thermalHistory.pushIfDue(f)
            tripTracker.record(f)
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

    fun isNavListenerGranted(): Boolean {
        val ctx = appContext ?: return false
        return MapsNavParser.isListenerEnabled(ctx)
    }

    fun setListenerConnected(connected: Boolean) {
        listenerConnected = connected
        notifyListeners()
    }

    fun updateNavManeuver(
        json: String,
        summary: String,
        maneuver: String = "none",
        distM: Float = 0f,
        road: String = ""
    ) {
        val isActive = json.contains("\"active\":true")
        activeNavIsActive = isActive
        activeNavManeuverJson = if (isActive) json else null
        lastNavSummary = if (isActive) summary else ""
        lastNavManeuver = if (isActive) maneuver else "none"
        lastNavDistM = if (isActive) distM else 0f
        lastNavRoad = if (isActive) road else ""
        lastNavRawText = if (isActive) summary else ""
        if (isActive) navNotificationCount++
        lastNavSendOk = sendText(json)
        if (lastNavSendOk) {
            lastNavSentMs = android.os.SystemClock.elapsedRealtime()
        }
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
        pendingDestSent = sendText(payload)
        if (pendingDestSent) {
            pendingDestJson = null
        }
        notifyListeners()
    }

    fun clearNavDestination() {
        pendingDestJson = null
        pendingDestLabel = ""
        pendingDestSent = false
        sendText("{\"type\":\"nav_destination\",\"clear\":true}")
        notifyListeners()
    }

    fun markEvent(source: String = "aa", note: String = "driver_mark"): Boolean {
        val payload = JSONObject().apply {
            put("type", "mark_event")
            put("wall", System.currentTimeMillis() / 1000.0)
            put("source", source)
            put("note", note)
        }.toString()
        val ok = sendText(payload)
        if (ok) {
            eventMarkCount++
            lastEventMarkMs = android.os.SystemClock.elapsedRealtime()
            notifyListeners()
        }
        return ok
    }

    fun snoozeStrictZone(zoneName: String = "", durationS: Int = 300): Boolean {
        val payload = JSONObject().apply {
            put("type", "snooze_strict_zone")
            if (zoneName.isNotBlank()) put("name", zoneName)
            put("duration_s", durationS)
        }.toString()
        return sendText(payload)
    }

    fun setToggle(key: String, value: Boolean): Boolean {
        val payload = JSONObject().apply {
            put("type", "set_toggle")
            put("key", key)
            put("value", value)
        }.toString()
        return sendText(payload)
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
            startWifiNetworkMonitor(ctx)
            startUdpDiscovery(ctx)
            if (!demoMode) {
                connectCurrentTarget()
            }
        }
    }

    private fun startWifiNetworkMonitor(context: Context) {
        try {
            val cm = context.getSystemService(Context.CONNECTIVITY_SERVICE) as? ConnectivityManager ?: return
            // Explicitly remove NET_CAPABILITY_INTERNET so Android delivers the Comma 4's
            // local no-internet Hotspot AP (192.168.43.1) while keeping 5G/LTE as default internet!
            val req = NetworkRequest.Builder()
                .addTransportType(NetworkCapabilities.TRANSPORT_WIFI)
                .removeCapability(NetworkCapabilities.NET_CAPABILITY_INTERNET)
                .build()
            cm.registerNetworkCallback(req, object : ConnectivityManager.NetworkCallback() {
                override fun onAvailable(network: Network) {
                    wifiNetwork = network
                    wifiHttpClient = httpClient.newBuilder()
                        .socketFactory(network.socketFactory)
                        .build()
                    val lp = cm.getLinkProperties(network)
                    inspectWifiLinkProperties(lp)
                }

                override fun onLinkPropertiesChanged(network: Network, linkProperties: LinkProperties) {
                    if (wifiNetwork == null || wifiNetwork == network) {
                        wifiNetwork = network
                        wifiHttpClient = httpClient.newBuilder()
                            .socketFactory(network.socketFactory)
                            .build()
                        inspectWifiLinkProperties(linkProperties)
                    }
                }

                override fun onLost(network: Network) {
                    if (wifiNetwork == network) {
                        wifiNetwork = null
                        wifiHttpClient = null
                        if (detectedCommaApIp.isNotBlank()) {
                            detectedCommaApIp = ""
                        }
                    }
                }
            })
        } catch (_: Exception) {
        }
    }

    private fun inspectWifiLinkProperties(lp: LinkProperties?) {
        if (lp == null) return
        val onCommaApSubnet = lp.linkAddresses.any { la ->
            val addr = la.address
            addr is Inet4Address && (addr.hostAddress ?: "").startsWith("192.168.43.")
        }
        val prevAp = detectedCommaApIp
        detectedCommaApIp = if (onCommaApSubnet) COMMA_AP_IP else ""
        if (onCommaApSubnet && manualIp.isBlank() && (prevAp != COMMA_AP_IP || status != ConnectionStatus.LIVE)) {
            activeIp = COMMA_AP_IP
            mainHandler.post {
                if (!demoMode && status != ConnectionStatus.LIVE) {
                    connectCurrentTarget()
                }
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
        thermalHistory.clear()
        tripTracker.reset()
        if (enabled) {
            cancelSocket()
            status = ConnectionStatus.DEMO
            lastError = ""
            // Pre-fill a few seconds so graphs & thermal sparkline look alive immediately
            repeat(120) {
                val f = demoGen.nextFrame()
                history.push(f)
                thermalHistory.pushIfDue(f)
                tripTracker.record(f)
            }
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
        val ip = manualIp.ifBlank { detectedCommaApIp.ifBlank { activeIp } }
        if (ip.isBlank()) {
            status = ConnectionStatus.SEARCHING
            lastError = "Listening for Comma 4 (AP 192.168.43.1 / UDP :$UDP_DISCOVERY_PORT)"
            notifyListeners()
            return
        }
        cancelSocket()
        status = ConnectionStatus.CONNECTING
        lastError = ""
        notifyListeners()

        val url = "ws://$ip:$DEFAULT_PORT/ws"
        val req = Request.Builder().url(url).build()
        // Bind to TRANSPORT_WIFI when connecting to Comma 4's no-internet AP (192.168.43.x) so 5G/LTE stays default for Maps/music
        val clientToUse = if (ip.startsWith("192.168.43.") && wifiHttpClient != null) wifiHttpClient!! else httpClient
        ws = clientToUse.newWebSocket(req, object : WebSocketListener() {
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
                        pendingDestSent = true
                    }
                }
                if (activeNavIsActive) {
                    activeNavManeuverJson?.let {
                        if (webSocket.send(it)) {
                            lastNavSendOk = true
                            lastNavSentMs = android.os.SystemClock.elapsedRealtime()
                        }
                    }
                }
                notifyListeners()
            }

            override fun onMessage(webSocket: WebSocket, text: String) {
                if (demoMode || webSocket !== ws) return
                val frame = TelemetryParser.parse(text) ?: return
                history.push(frame)
                thermalHistory.pushIfDue(frame)
                tripTracker.record(frame)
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
