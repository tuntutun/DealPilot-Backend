package com.dealpilot.mobile

import org.json.JSONObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Assert.assertFalse
import org.junit.Test

class OverlayLayoutTest {
    private fun guidance(stage: String, status: String) = OverlayGuidance.from(JSONObject()
        .put("guided", true).put("stage", stage).put("status", status))

    @Test fun automaticReadingUsesTheCompactStripButHumanSelectionDoesNot() {
        assertEquals(OverlayLayout.BUSY, OverlayLayout.from(guidance("read_offers", "RUNNING"), expanded = true))
        assertEquals(OverlayLayout.BUSY, OverlayLayout.from(guidance("cart_reading", "HUMAN_WAIT"), expanded = true))
        assertEquals(OverlayLayout.GUIDANCE, OverlayLayout.from(guidance("cart_select", "HUMAN_WAIT"), expanded = true))
    }

    @Test fun stopConfirmationAndMenuRemainAccessibleDuringReadingAndWhenCollapsed() {
        val reading = guidance("read_cart", "RUNNING")
        assertEquals(OverlayLayout.GUIDANCE, OverlayLayout.from(reading, expanded = false, menu = true))
        assertEquals(OverlayLayout.GUIDANCE, OverlayLayout.from(reading, expanded = false, confirmation = true))
    }

    @Test fun failureFeedbackAndManualRecoveryAreNeverHiddenByTheBusyStrip() {
        assertEquals(OverlayLayout.GUIDANCE, OverlayLayout.from(guidance("read_cart", "ERROR"), expanded = true))
        assertEquals(OverlayLayout.GUIDANCE, OverlayLayout.from(guidance("read_cart", "RUNNING"), expanded = true, feedback = true))
        assertEquals(OverlayLayout.GUIDANCE, OverlayLayout.from(guidance("offers_wait", "HUMAN_WAIT"), expanded = true, manual = true))
    }

    @Test fun explicitCollapseIsPreservedForReading() {
        assertEquals(OverlayLayout.COLLAPSED, OverlayLayout.from(guidance("read_offers", "RUNNING"), expanded = false))
        assertEquals(OverlayLayout.COLLAPSED, OverlayLayout.from(guidance("offers_wait", "HUMAN_WAIT"), expanded = false, manual = true))
    }

    @Test fun compactCardKeepsOfferRetryAndPausedResumeActionsVisible() {
        val offers = guidance("offers_wait", "HUMAN_WAIT")
        val paused = guidance("pick", "PAUSED")
        assertTrue(OverlayLayout.from(offers, expanded = false).showsAction(offers))
        assertTrue(OverlayLayout.from(offers, expanded = false).showsRecovery(offers))
        assertTrue(OverlayLayout.from(paused, expanded = false).showsAction(paused))
        val reading = guidance("read_offers", "RUNNING")
        assertFalse(OverlayLayout.from(reading, expanded = false).showsAction(reading))
        assertFalse(OverlayLayout.from(reading, expanded = false).showsRecovery(reading))
        val normal = guidance("pick", "HUMAN_WAIT")
        assertTrue(OverlayLayout.from(normal, expanded = false).showsAction(normal))
        assertFalse(OverlayLayout.from(normal, expanded = false).showsRecovery(normal))
    }
}
