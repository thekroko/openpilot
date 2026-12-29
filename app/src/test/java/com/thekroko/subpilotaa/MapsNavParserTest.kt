package com.thekroko.subpilotaa

import org.junit.Assert.assertEquals
import org.junit.Assert.assertNotNull
import org.junit.Test

class MapsNavParserTest {

    @Test
    fun etaArriveInSubTextDoesNotTriggerArriveManeuver() {
        val parsed = MapsNavParser.parseFields(
            title = "2.4 mi",
            text = "Continue on State Route 1",
            subText = "45 min · 32 mi · Arrive 12:30 PM"
        )
        assertNotNull(parsed)
        assertEquals("straight", parsed!!.maneuver)
        assertEquals(2.4 * 1609.344, parsed.distM, 1.0)
    }

    @Test
    fun earlyHighwayExitBannerClassifiesAsRampRight() {
        val parsed = MapsNavParser.parseFields(
            title = "0.4 mi",
            text = "Exit 10 toward Main St",
            subText = "12 min · 8.1 mi · Arrive 12:28 PM"
        )
        assertNotNull(parsed)
        assertEquals("ramp_right", parsed!!.maneuver)
        assertEquals(0.4 * 1609.344, parsed.distM, 1.0)
        assertEquals("Main St", parsed.road)
    }

    @Test
    fun leftExitClassifiesAsRampLeft() {
        val parsed = MapsNavParser.parseFields(
            title = "0.3 mi",
            text = "Exit 10B on the left toward I-10 N",
            subText = "15 min · 10 mi · Arrive 12:30 PM"
        )
        assertNotNull(parsed)
        assertEquals("ramp_left", parsed!!.maneuver)
    }

    @Test
    fun primaryClauseBeforeThenWins() {
        val parsed = MapsNavParser.parseFields(
            title = "0.3 mi",
            text = "Exit 10 toward Main St · Then turn left onto Main St"
        )
        assertNotNull(parsed)
        assertEquals("ramp_right", parsed!!.maneuver)
    }

    @Test
    fun explicitArrivalPhraseStillMatchesArrive() {
        val parsed = MapsNavParser.parseFields(
            title = "200 ft",
            text = "Arrive at Home on the right",
            subText = "1 min · 200 ft · Arrive 12:30 PM"
        )
        assertNotNull(parsed)
        assertEquals("arrive", parsed!!.maneuver)
        assertEquals(200.0 * 0.3048, parsed.distM, 0.5)
    }

    @Test
    fun roundaboutTakesPriorityOverExitWord() {
        val parsed = MapsNavParser.parseFields(
            title = "500 ft",
            text = "At the roundabout, take the 2nd exit onto Highway 1"
        )
        assertNotNull(parsed)
        assertEquals("roundabout", parsed!!.maneuver)
    }

    @Test
    fun takeTheRampClassifiesAsRampRightAndMergeStaysStraight() {
        val ramp = MapsNavParser.parseFields(
            title = "0.3 mi",
            text = "Take the ramp to Oakville",
            subText = "35 min · 22 mi · Arrive 3:03 PM"
        )
        assertNotNull(ramp)
        assertEquals("ramp_right", ramp!!.maneuver)

        val merge = MapsNavParser.parseFields(
            title = "0.1 mi",
            text = "Merge onto I-10 S",
            subText = "35 min · 22 mi · Arrive 3:03 PM"
        )
        assertNotNull(merge)
        assertEquals("straight", merge!!.maneuver)
        assertEquals("I-10 S", merge.road)
    }

    @Test
    fun roadExtractionPrefersOntoOverOnTheRight() {
        val parsed = MapsNavParser.parseFields(
            title = "10 mi",
            text = "Turn right after Corner Market (on the right) onto Oak Ave",
            subText = "20 min · 12 mi · Arrive 3:03 PM"
        )
        assertNotNull(parsed)
        assertEquals("turn_right", parsed!!.maneuver)
        assertEquals("Oak Ave", parsed.road)
    }

    @Test
    fun limiterShadeLeavesE2eAndManualUnshaded() {
        assertEquals(LimiterShade.NONE, resolveLimiterShade("E2E Model"))
        assertEquals(LimiterShade.NONE, resolveLimiterShade("Manual"))
        assertEquals(LimiterShade.CURVE, resolveLimiterShade("SCC-Map"))
        assertEquals(LimiterShade.CURVE, resolveLimiterShade("SCC-Vision"))
        assertEquals(LimiterShade.STRICT_LIMIT, resolveLimiterShade("Strict 35"))
        assertEquals(LimiterShade.STRICT_LIMIT, resolveLimiterShade("Speed Limit"))
        assertEquals(LimiterShade.LEAD, resolveLimiterShade("Lead Car"))
        assertEquals(LimiterShade.NAV_TURN, resolveLimiterShade("Nav Turn"))
        assertEquals(LimiterShade.CRUISE, resolveLimiterShade("Cruise"))
        assertEquals(LimiterShade.STOCK_ACC, resolveLimiterShade("Stock ACC"))
        assertEquals(LimiterShade.ES_GUARD, resolveLimiterShade("E2E Model", esGuard = true))
        assertEquals(LimiterShade.ES_GUARD, resolveLimiterShade("Cruise", esAeb = 1))
    }

    @Test
    fun demoGeneratorPopulatesLaneWidthAndPosition() {
        val gen = DemoTelemetryGenerator()
        val f = gen.nextFrame()
        assertEquals(true, f.comma.laneValid)
        assertEquals(true, f.comma.laneW > 2.5f && f.comma.laneW < 4.5f)
    }

    @Test
    fun tripTrackerAndThermalHistoryAndAlertsWork() {
        val tracker = TripTracker()
        val thermal = ThermalHistory(capacity = 10, intervalS = 5.0)
        val base = TelemetryFrame(
            t = 10.0,
            car = CarTelemetry(vMph = 60f, aEgo = -1.5f, cvtF = 180f, oilF = 205f),
            comma = CommaTelemetry(longActive = true, latActive = true, bfTrust = 90f, actLat = 1.962f, steerSat = true)
        )
        tracker.record(base)
        thermal.pushIfDue(base)
        tracker.record(base.copy(t = 11.0, comma = base.comma.copy(steerSat = true))) // same sat event
        thermal.pushIfDue(base.copy(t = 12.0)) // skipped (<5s)
        thermal.pushIfDue(base.copy(t = 16.0, car = base.car.copy(cvtF = 215f))) // accepted (>=5s)

        val snap = tracker.snapshot()
        assertEquals(100, snap.longPct)
        assertEquals(100, snap.blendfulPct)
        assertEquals(1, snap.steerSatCount)
        assertEquals(0.2f, snap.peakLatG, 0.01f)
        assertEquals(2, thermal.snapshot().size)

        assertEquals(ActiveAlertKind.TORQUE_SAT, resolveActiveAlert(base).kind)
        assertEquals(ActiveAlertKind.ES_GUARD, resolveActiveAlert(base.copy(comma = base.comma.copy(esGuard = true))).kind)
        assertEquals(ActiveAlertKind.CVT_HOT, resolveActiveAlert(base.copy(car = base.car.copy(cvtF = 215f), comma = base.comma.copy(steerSat = false))).kind)
        assertEquals(ActiveAlertKind.OIL_HOT, resolveActiveAlert(base.copy(car = base.car.copy(oilF = 235f), comma = base.comma.copy(steerSat = false))).kind)
        assertEquals(ActiveAlertKind.NONE, resolveActiveAlert(base.copy(comma = base.comma.copy(steerSat = false))).kind)

        // Verify backward timestamp jump (Comma 4 reboot) resets TripTracker and ThermalHistory cleanly
        val afterReboot = base.copy(t = 1.0, car = CarTelemetry(vMph = 10f, cvtF = 90f, oilF = 95f), comma = CommaTelemetry(longActive = false, bfTrust = 0f))
        tracker.record(afterReboot)
        thermal.pushIfDue(afterReboot)
        assertEquals(0, tracker.snapshot().longPct)
        assertEquals(1, thermal.snapshot().size)
    }
}
