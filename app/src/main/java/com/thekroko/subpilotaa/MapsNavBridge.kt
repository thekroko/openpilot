package com.thekroko.subpilotaa

import android.app.Notification
import android.content.ComponentName
import android.content.Context
import android.location.Geocoder
import android.provider.Settings
import android.service.notification.NotificationListenerService
import android.service.notification.StatusBarNotification
import okhttp3.OkHttpClient
import okhttp3.Request
import org.json.JSONObject
import java.util.Locale
import java.util.concurrent.TimeUnit
import java.util.regex.Pattern

object MapsNavParser {
    private val DIST_REGEX = Pattern.compile(
        """(\d+(?:\.\d+)?)\s*(mi|miles?|ft|feet|yd|yds|yards?|km|m)\b""",
        Pattern.CASE_INSENSITIVE
    )
    private val ROAD_PRIMARY_REGEX = Pattern.compile(
        """\b(?:onto|toward|towards)\s+([A-Za-z0-9 .'\-/]{2,42})""",
        Pattern.CASE_INSENSITIVE
    )
    private val ROAD_FALLBACK_REGEX = Pattern.compile(
        """\bon\s+(?!the\s+(?:left|right)\b)([A-Za-z0-9 .'\-/]{2,42})""",
        Pattern.CASE_INSENSITIVE
    )
    private val EXIT_REGEX = Pattern.compile(
        """(?i)(?:^|\b)exit(?:\s+(?:\d+[a-z]?|onto|toward|towards|for|to|at)\b|\s*[-–—:])"""
    )
    private val RAMP_REGEX = Pattern.compile(
        """(?i)\b(?:take\s+(?:the\s+)?ramp|ramp\s+(?:to|onto|for|toward|towards))\b"""
    )
    private val ETA_LINE_REGEX = Pattern.compile(
        """(?i)(?:\barrive\s+\d{1,2}:\d{2}\b|\b\d{1,2}:\d{2}\s*(?:am|pm)?\s*eta\b|\b\d+\s*(?:hr|hrs|hour|hours|min)\b.*\b\d+(?:\.\d+)?\s*(?:mi|km)\b)"""
    )
    private val ETA_SUFFIX_REGEX = Pattern.compile(
        """(?i)\s*(?:·|\||—|-)\s*(?:arrive\s+\d{1,2}:\d{2}|\d{1,2}:\d{2}\s*(?:am|pm)?\s*eta|\d+\s*(?:hr|hrs|min)\b).*$"""
    )
    private val THEN_SPLIT_REGEX = Pattern.compile("""(?i)\s*(?:·|\||,|;)?\s*\bthen\b""")

    data class ParsedManeuver(
        val active: Boolean,
        val maneuver: String,
        val distM: Double,
        val road: String,
        val text: String
    ) {
        fun toJson(): String {
            return JSONObject().apply {
                put("type", "nav_maneuver")
                put("active", active)
                put("maneuver", maneuver)
                put("dist_m", distM)
                put("road", road)
                put("text", text)
            }.toString()
        }
    }

    fun parseDistanceMeters(text: String): Double? {
        val m = DIST_REGEX.matcher(text)
        if (!m.find()) return null
        val value = m.group(1)?.toDoubleOrNull() ?: return null
        val unit = (m.group(2) ?: "").lowercase(Locale.US)
        return when {
            unit.startsWith("mi") -> value * 1609.344
            unit.startsWith("ft") || unit.startsWith("feet") -> value * 0.3048
            unit.startsWith("yd") || unit.startsWith("yard") -> value * 0.9144
            unit == "km" -> value * 1000.0
            unit == "m" -> value
            else -> null
        }
    }

    private fun cleanInstructionField(raw: String?): String {
        val trimmed = raw?.trim().orEmpty()
        if (trimmed.isBlank()) return ""
        if (ETA_LINE_REGEX.matcher(trimmed).find() && !trimmed.contains("turn", ignoreCase = true) && !trimmed.contains("exit", ignoreCase = true)) {
            return ""
        }
        return ETA_SUFFIX_REGEX.matcher(trimmed).replaceAll("").trim()
    }

    fun classifyManeuver(instruction: String): String {
        val primary = THEN_SPLIT_REGEX.split(instruction, 2).firstOrNull()?.trim().orEmpty().ifBlank { instruction }
        val s = primary.lowercase(Locale.US)
        return when {
            s.contains("u-turn") || s.contains("u turn") -> "uturn"
            s.contains("roundabout") || s.contains("traffic circle") || s.contains("rotary") -> "roundabout"
            (s.contains("exit") || s.contains("ramp") || s.contains("merge")) && s.contains("left") -> "ramp_left"
            (s.contains("exit") || s.contains("ramp") || s.contains("merge")) && s.contains("right") -> "ramp_right"
            s.contains("take exit") || s.contains("take the exit") || EXIT_REGEX.matcher(primary).find() || RAMP_REGEX.matcher(primary).find() -> "ramp_right"
            s.contains("keep left") || s.contains("slight left") || s.contains("bear left") || s.contains("stay left") -> "keep_left"
            s.contains("keep right") || s.contains("slight right") || s.contains("bear right") || s.contains("stay right") -> "keep_right"
            s.contains("turn left") || s.contains("sharp left") || s.contains("left onto") || s.contains("left toward") -> "turn_left"
            s.contains("turn right") || s.contains("sharp right") || s.contains("right onto") || s.contains("right toward") -> "turn_right"
            s.contains("arrive at") || s.contains("arriving at") || s.contains("your destination") ||
                s.contains("destination is") || s.contains("destination on") || s.contains("you have arrived") -> "arrive"
            s.contains("continue") || s.contains("head ") || s.contains("straight") -> "straight"
            else -> "straight"
        }
    }

    fun extractRoad(instruction: String): String {
        val primary = THEN_SPLIT_REGEX.split(instruction, 2).firstOrNull()?.trim().orEmpty().ifBlank { instruction }
        for (pat in listOf(ROAD_PRIMARY_REGEX, ROAD_FALLBACK_REGEX)) {
            val m = pat.matcher(primary)
            if (m.find()) {
                return (m.group(1) ?: "").trim().trimEnd('.', ',', ';', ')').take(44)
            }
        }
        return ""
    }

    fun parseFields(
        title: String?,
        text: String?,
        subText: String? = null,
        bigText: String? = null,
        textLines: List<String> = emptyList()
    ): ParsedManeuver? {
        // Deliberately exclude subText (Google Maps puts "45 min · 32 mi · Arrive 12:30 PM" there).
        val titleClean = cleanInstructionField(title)
        val textClean = cleanInstructionField(text)
        val bigClean = cleanInstructionField(bigText)
        val parts = LinkedHashSet<String>()
        if (titleClean.isNotBlank()) parts.add(titleClean)
        if (textClean.isNotBlank()) parts.add(textClean)
        if (bigClean.isNotBlank()) parts.add(bigClean)
        for (ln in textLines) {
            val cleaned = cleanInstructionField(ln)
            if (cleaned.isNotBlank()) parts.add(cleaned)
        }

        val instruction = parts.joinToString(" · ")
        if (instruction.isBlank()) return null

        // Prefer live step distance from title/text before falling back to bigText/lines
        val distM = parseDistanceMeters(titleClean)
            ?: parseDistanceMeters(textClean)
            ?: parseDistanceMeters(bigClean)
            ?: parseDistanceMeters(instruction)
            ?: return null
        val maneuver = classifyManeuver(instruction)
        val road = extractRoad(instruction)
        return ParsedManeuver(
            active = true,
            maneuver = maneuver,
            distM = distM,
            road = road,
            text = instruction.take(80)
        )
    }

    fun parseNotification(sbn: StatusBarNotification): ParsedManeuver? {
        val notif = sbn.notification ?: return null
        val extras = notif.extras ?: return null
        val lines = extras.getCharSequenceArray(Notification.EXTRA_TEXT_LINES)
            ?.mapNotNull { it?.toString() }
            ?: emptyList()
        return parseFields(
            title = extras.getCharSequence(Notification.EXTRA_TITLE)?.toString(),
            text = extras.getCharSequence(Notification.EXTRA_TEXT)?.toString(),
            subText = extras.getCharSequence(Notification.EXTRA_SUB_TEXT)?.toString(),
            bigText = extras.getCharSequence(Notification.EXTRA_BIG_TEXT)?.toString(),
            textLines = lines
        )
    }

    fun isListenerEnabled(context: Context): Boolean {
        val flat = Settings.Secure.getString(context.contentResolver, "enabled_notification_listeners") ?: return false
        val cn = ComponentName(context, MapsNotificationListener::class.java).flattenToString()
        return flat.contains(cn) || flat.contains(context.packageName)
    }
}

class MapsNotificationListener : NotificationListenerService() {
    companion object {
        private const val GOOGLE_MAPS_PKG = "com.google.android.apps.maps"
    }

    override fun onListenerConnected() {
        super.onListenerConnected()
        TelemetryClient.initAndStart(applicationContext)
        TelemetryClient.setListenerConnected(true)
        try {
            val active = activeNotifications ?: return
            for (sbn in active) {
                if (sbn.packageName == GOOGLE_MAPS_PKG && sbn.isOngoing) {
                    val parsed = MapsNavParser.parseNotification(sbn)
                    if (parsed != null) {
                        TelemetryClient.updateNavManeuver(
                            parsed.toJson(), parsed.text, parsed.maneuver, parsed.distM.toFloat(), parsed.road
                        )
                        return
                    }
                }
            }
        } catch (_: Exception) {
        }
    }

    override fun onListenerDisconnected() {
        super.onListenerDisconnected()
        TelemetryClient.setListenerConnected(false)
    }

    override fun onNotificationPosted(sbn: StatusBarNotification?) {
        if (sbn == null || sbn.packageName != GOOGLE_MAPS_PKG) return
        if (!sbn.isOngoing) return
        TelemetryClient.initAndStart(applicationContext)
        TelemetryClient.setListenerConnected(true)
        val parsed = MapsNavParser.parseNotification(sbn) ?: return
        TelemetryClient.updateNavManeuver(
            parsed.toJson(), parsed.text, parsed.maneuver, parsed.distM.toFloat(), parsed.road
        )
    }

    override fun onNotificationRemoved(sbn: StatusBarNotification?) {
        if (sbn == null || sbn.packageName != GOOGLE_MAPS_PKG) return
        if (!sbn.isOngoing) return
        val clearJson = JSONObject().apply {
            put("type", "nav_maneuver")
            put("active", false)
            put("maneuver", "none")
            put("dist_m", 0.0)
        }.toString()
        TelemetryClient.updateNavManeuver(clearJson, "", "none", 0f, "")
    }
}

object ShareDestinationResolver {
    private val URL_REGEX = Pattern.compile("""https?://\S+""")
    private val BANG_3D4D = Pattern.compile("""!3d(-?\d+\.\d+)!4d(-?\d+\.\d+)""")
    private val AT_LATLON = Pattern.compile("""@(-?\d+\.\d+),(-?\d+\.\d+)""")
    private val Q_LATLON = Pattern.compile("""[?&](?:q|query|ll|daddr)=(-?\d+\.\d+)(?:%2C|,)(-?\d+\.\d+)""")
    private val GEO_LATLON = Pattern.compile("""geo:(-?\d+\.\d+),(-?\d+\.\d+)""")
    private val BARE_LATLON = Pattern.compile("""^\s*(-?\d+\.\d+)\s*,\s*(-?\d+\.\d+)\s*$""")

    private val httpClient: OkHttpClient by lazy {
        OkHttpClient.Builder()
            .followRedirects(true)
            .followSslRedirects(true)
            .connectTimeout(6, TimeUnit.SECONDS)
            .readTimeout(6, TimeUnit.SECONDS)
            .build()
    }

    data class ResolvedDest(val lat: Double, val lon: Double, val name: String)

    private fun extractLatLon(text: String): Pair<Double, Double>? {
        for (pat in listOf(BANG_3D4D, Q_LATLON, GEO_LATLON, AT_LATLON, BARE_LATLON)) {
            val m = pat.matcher(text)
            if (m.find()) {
                val lat = m.group(1)?.toDoubleOrNull()
                val lon = m.group(2)?.toDoubleOrNull()
                if (lat != null && lon != null && lat in -90.0..90.0 && lon in -180.0..180.0 && !(lat == 0.0 && lon == 0.0)) {
                    return Pair(lat, lon)
                }
            }
        }
        return null
    }

    fun resolveAsync(context: Context, rawText: String, onResult: (ResolvedDest?) -> Unit) {
        val appCtx = context.applicationContext
        Thread({
            val result = resolveBlocking(appCtx, rawText)
            onResult(result)
        }, "subpilot-dest-resolve").start()
    }

    @Suppress("DEPRECATION")
    private fun resolveBlocking(context: Context, rawText: String): ResolvedDest? {
        val cleaned = rawText.trim()
        if (cleaned.isBlank()) return null

        // Pull human-readable place name (text before the URL, if any)
        val urlMatch = URL_REGEX.matcher(cleaned)
        val firstUrl = if (urlMatch.find()) urlMatch.group(0) else null
        val placeLabel = if (firstUrl != null) {
            cleaned.replace(firstUrl, "").trim().lines().firstOrNull()?.trim().orEmpty().take(72)
        } else {
            cleaned.lines().firstOrNull()?.trim().orEmpty().take(72)
        }

        // 1. Direct coordinates in shared text or geo: URI
        extractLatLon(cleaned)?.let { (lat, lon) ->
            return ResolvedDest(lat, lon, placeLabel.ifBlank { "Shared pin" })
        }

        // 2. Follow maps.app.goo.gl / goo.gl redirect to extract final URL coordinates
        if (firstUrl != null) {
            try {
                val req = Request.Builder()
                    .url(firstUrl)
                    .header("User-Agent", "Mozilla/5.0 (Linux; Android 14) AppleWebKit/537.36")
                    .build()
                httpClient.newCall(req).execute().use { resp ->
                    val finalUrl = resp.request.url.toString()
                    extractLatLon(finalUrl)?.let { (lat, lon) ->
                        return ResolvedDest(lat, lon, placeLabel.ifBlank { "Google Maps pin" })
                    }
                    val bodySnippet = resp.body?.string()?.take(32768).orEmpty()
                    extractLatLon(bodySnippet)?.let { (lat, lon) ->
                        return ResolvedDest(lat, lon, placeLabel.ifBlank { "Google Maps pin" })
                    }
                }
            } catch (_: Exception) {
            }
        }

        // 3. Fallback: Android Geocoder for plain text address
        if (placeLabel.length >= 4 && Geocoder.isPresent()) {
            try {
                val list = Geocoder(context, Locale.getDefault()).getFromLocationName(placeLabel, 1)
                val first = list?.firstOrNull()
                if (first != null) {
                    return ResolvedDest(first.latitude, first.longitude, placeLabel)
                }
            } catch (_: Exception) {
            }
        }
        return null
    }
}
