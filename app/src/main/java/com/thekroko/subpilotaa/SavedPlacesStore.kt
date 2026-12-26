package com.thekroko.subpilotaa

import android.content.Context
import android.content.Intent
import android.net.Uri

data class SavedPlace(
    val label: String,
    val lat: Double,
    val lon: Double,
    val address: String = ""
)

object SavedPlacesStore {
    private const val PREFS = "subpilot_saved_places"

    fun getHome(context: Context, slot: Int): SavedPlace? {
        val p = context.applicationContext.getSharedPreferences(PREFS, Context.MODE_PRIVATE)
        val has = p.getBoolean("home_${slot}_set", false)
        if (!has) return null
        val label = p.getString("home_${slot}_label", "Home $slot")?.ifBlank { "Home $slot" } ?: "Home $slot"
        val lat = java.lang.Double.longBitsToDouble(p.getLong("home_${slot}_lat", 0L))
        val lon = java.lang.Double.longBitsToDouble(p.getLong("home_${slot}_lon", 0L))
        val addr = p.getString("home_${slot}_addr", "") ?: ""
        if (lat == 0.0 && lon == 0.0) return null
        return SavedPlace(label, lat, lon, addr)
    }

    fun saveHome(context: Context, slot: Int, place: SavedPlace) {
        val p = context.applicationContext.getSharedPreferences(PREFS, Context.MODE_PRIVATE)
        p.edit()
            .putBoolean("home_${slot}_set", true)
            .putString("home_${slot}_label", place.label.ifBlank { "Home $slot" })
            .putLong("home_${slot}_lat", java.lang.Double.doubleToRawLongBits(place.lat))
            .putLong("home_${slot}_lon", java.lang.Double.doubleToRawLongBits(place.lon))
            .putString("home_${slot}_addr", place.address)
            .apply()
    }

    fun launchPhoneMapsNavigation(context: Context, lat: Double, lon: Double): Boolean {
        return try {
            val navUri = Uri.parse("google.navigation:q=$lat,$lon")
            val intent = Intent(Intent.ACTION_VIEW, navUri).apply {
                setPackage("com.google.android.apps.maps")
                addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
            }
            context.startActivity(intent)
            true
        } catch (_: Exception) {
            try {
                val geoIntent = Intent(Intent.ACTION_VIEW, Uri.parse("geo:$lat,$lon?q=$lat,$lon")).apply {
                    addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
                }
                context.startActivity(geoIntent)
                true
            } catch (_: Exception) {
                false
            }
        }
    }
}
