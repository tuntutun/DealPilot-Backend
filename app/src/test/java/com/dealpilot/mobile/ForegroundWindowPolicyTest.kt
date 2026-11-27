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

    @Test fun diagnosticsDistinguishOurCardFromSystemShortcutWithoutExemptingEither() {
        val shop = InputWindow(1, 0, 0, 0, 1280, 2772, 1, "com.taobao.taobao")
        val own = InputWindow(2, 2, 50, 1400, 1100, 2000, 4, "com.dealpilot.mobile")
        val shortcut = InputWindow(3, 3, 1123, 1450, 1280, 1800, 4, "com.android.systemui")
        val windows = listOf(shop, own, shortcut)
        assertEquals(listOf(own), ForegroundWindowPolicy.blockingWindows(1, 600, 1600, windows, true))
        assertEquals(listOf(shortcut), ForegroundWindowPolicy.blockingWindows(1, 1200, 1600, windows, true))
        assertTrue(ForegroundWindowPolicy.pointCovered(1, 600, 1600, windows, true))
        assertFalse(ForegroundWindowPolicy.pointCovered(1, 600, 1600, listOf(shop, shortcut), true))
        assertTrue(ForegroundWindowPolicy.pointCovered(1, 1200, 1600, listOf(shop, shortcut), true))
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
    private fun node(id: String, top: Int, text: String) = JSONObject().put("resourceId", id).put("className", "android.view.View")
        .put("text", text).put("bounds", JSONObject().put("left", 0).put("top", top).put("right", 100).put("bottom", top + 50))
    @Test fun countdownTextIsStableButScrolledControlsAreNot() {
        val before = JSONArray(listOf(node("price", 100, "剩余 00:10"), node("buy", 900, "领券")))
        val ticking = JSONArray(listOf(node("price", 100, "剩余 00:09"), node("buy", 900, "领券")))
        val scrolled = JSONArray(listOf(node("price", 40, "剩余 00:09"), node("buy", 840, "领券")))
        assertTrue(ForegroundWindowPolicy.sameLayout(before, ticking))
        assertFalse(ForegroundWindowPolicy.sameLayout(before, scrolled))
    }
    @Test fun aSameShopPopupReceivesAScreenshotTapButOtherWindowsStillBlock() {
        val base = InputWindow(10, 0, 0, 0, 1080, 2400, ForegroundWindowPolicy.APPLICATION_WINDOW, "com.taobao.taobao")
        val popup = InputWindow(11, 1, 100, 800, 980, 1600, ForegroundWindowPolicy.APPLICATION_WINDOW, "com.taobao.taobao")
        val keyboard = InputWindow(12, 2, 0, 1600, 1080, 2400, 2, null)
        val otherApp = InputWindow(13, 3, 900, 300, 1080, 500, ForegroundWindowPolicy.APPLICATION_WINDOW, "com.example.chat")
        val windows = listOf(base, popup, keyboard, otherApp)
        assertFalse(ForegroundWindowPolicy.pointCovered(10, 500, 1200, windows, allowSameAppPopups = true))
        assertTrue(ForegroundWindowPolicy.pointCovered(10, 500, 1200, windows))
        assertTrue(ForegroundWindowPolicy.pointCovered(10, 500, 2000, windows, allowSameAppPopups = true))
        assertTrue(ForegroundWindowPolicy.pointCovered(10, 950, 400, windows, allowSameAppPopups = true))
    }
    @Test fun aRotatingBannerDoesNotBlockInputButAScrollDoes() {
        val still = (0 until 40).map { node("item$it", 400 + it * 40, "商品$it") }
        val before = JSONArray(still + listOf(node("banner", 100, "a"), node("banner_dot", 300, "")))
        val banner = JSONArray(still + listOf(node("banner", 120, "b"), node("banner_dot", 310, "")))
        val scrolled = JSONArray((0 until 40).map { node("item$it", 380 + it * 40, "商品$it") } + listOf(node("banner", 80, "a"), node("banner_dot", 280, "")))
        assertTrue(ForegroundWindowPolicy.layoutSettled(before, banner))
        assertFalse(ForegroundWindowPolicy.layoutSettled(before, scrolled))
        assertFalse(ForegroundWindowPolicy.layoutSettled(JSONArray(listOf(node("a", 0, ""))), JSONArray(listOf(node("a", 10, "")))))
    }
}
