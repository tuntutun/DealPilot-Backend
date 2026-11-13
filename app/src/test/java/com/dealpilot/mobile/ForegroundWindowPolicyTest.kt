package com.dealpilot.mobile

import org.json.JSONArray
import org.json.JSONObject
import org.junit.Assert.*
import org.junit.Test

class ForegroundWindowPolicyTest {
    @Test fun systemAccessibilityShortcutBlocksTheActualOfferTap() {
        val windows = listOf(InputWindow(2807, 0, 0, 0, 1280, 2772), InputWindow(2748, 3, 1123, 1659, 1280, 1816))
        assertTrue(ForegroundWindowPolicy.pointCovered(2807, 1198, 1697, windows))
        assertFalse(ForegroundWindowPolicy.pointCovered(2807, 1000, 1697, windows))
        assertTrue(ForegroundWindowPolicy.pointCovered(-1, 1000, 1697, windows))
    }
    @Test fun activeAccessibilityOverlayDoesNotReplaceTheFocusedShop() {
        assertEquals(10, ForegroundWindowPolicy.select(listOf(
            ObservedWindow(10, true, true, false, 0),
            ObservedWindow(20, false, false, true, 5)
        )))
    }
    @Test fun keyboardAndSystemWindowsDoNotBecomeShopEvidence() {
        assertEquals(10, ForegroundWindowPolicy.select(listOf(
            ObservedWindow(10, true, false, false, 0),
            ObservedWindow(20, false, true, true, 8)
        )))
    }
    @Test fun workbenchAsRealForegroundIsPreserved() {
        assertEquals(30, ForegroundWindowPolicy.select(listOf(
            ObservedWindow(10, true, false, false, 0),
            ObservedWindow(30, true, true, true, 1)
        )))
    }
    @Test fun onlyOverlayNeverFallsBackToAnAppRoot() {
        assertNull(ForegroundWindowPolicy.select(listOf(ObservedWindow(20, false, true, true, 8))))
    }
    @Test fun ownHiddenStatusOverlayIsNotAnObstructionButOtherOverlaysAre() {
        val own = WindowBox(503, 247, 1080, 550)
        assertTrue(ForegroundWindowPolicy.isOwnOverlay(4, WindowBox(503, 247, 1080, 550), 4, own))
        assertFalse(ForegroundWindowPolicy.isOwnOverlay(4, WindowBox(1123, 1659, 1280, 1816), 4, own))
        assertFalse(ForegroundWindowPolicy.isOwnOverlay(3, WindowBox(503, 247, 1080, 550), 4, own))
        assertFalse(ForegroundWindowPolicy.isOwnOverlay(4, WindowBox(503, 247, 1080, 550), 4, null))
    }
    private fun node(id: String, top: Int, text: String) = JSONObject().put("resourceId", id).put("className", "android.view.View")
        .put("text", text).put("bounds", JSONObject().put("left", 0).put("top", top).put("right", 100).put("bottom", top + 50))
    @Test fun countdownTextIsStableButScrolledControlsAreNot() {
        val before = JSONArray(listOf(node("price", 100, "剩余 00:10"), node("buy", 900, "领券")))
        val ticking = JSONArray(listOf(node("price", 100, "剩余 00:09"), node("buy", 900, "领券")))
        val scrolled = JSONArray(listOf(node("price", 40, "剩余 00:09"), node("buy", 840, "领券")))
        assertTrue(ForegroundWindowPolicy.sameLayout(before, ticking))
        assertFalse(ForegroundWindowPolicy.sameLayout(before, scrolled))
    }
}
