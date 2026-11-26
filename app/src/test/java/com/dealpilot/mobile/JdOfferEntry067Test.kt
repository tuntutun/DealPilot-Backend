package com.dealpilot.mobile

import org.json.JSONObject
import org.junit.Assert.*
import org.junit.Test

/** Native guard replay of a saved detail tree; it does not perform an Android click. */
class JdOfferEntry067Test {
    private fun fixture(): JSONObject = javaClass.classLoader!!
        .getResourceAsStream("jd-offer-entry-067/entry.json")!!
        .bufferedReader().use { JSONObject(it.readText()) }
    private fun detail() = fixture().getJSONObject("state")
    private fun nodes(state: JSONObject): List<JSONObject> = state.getJSONArray("targets").let { rows ->
        (0 until rows.length()).map { rows.getJSONObject(it) }
    }
    private fun arrow(state: JSONObject) = nodes(state).single { it.optString("ref") == "n42" }
    private fun permits(current: JSONObject, expected: JSONObject) = GuidedSurface.permits(
        "tap", "OPEN_DISCOUNT_PANEL", current, expected, "com.dealpilot.mobile", true,
        boundNavigationTarget = true)

    @Test fun actualUnlabelledArrowPassesTheExistingSemanticNavigationGuards() {
        val state = detail()
        val target = arrow(state)
        val caption = fixture().getJSONArray("records").getJSONObject(1)
        assertEquals("可再亨:8国家贴息 24期息费5折", caption.getString("text"))
        assertTrue(nodes(state).none { it.optString("text").contains("可再享") })
        assertEquals("", target.getString("text"))
        assertEquals("n31", target.getString("parentRef"))
        assertTrue(target.getBoolean("clickable"))
        assertFalse(GuidedSurface.namedOfferChevron(target.getString("text")))

        // PhoneAccessibilityService first binds this exact native node, then
        // calls permits. Without visual_entry, the bound node uses ACTION_CLICK;
        // the named-chevron pixel-tap fallback is not involved.
        val rebound = nodes(detail()).filter { GuidedSurface.exactTarget(target, it) }
        assertEquals(1, rebound.size)
        assertEquals("n42", rebound.single().getString("ref"))
        assertNull(GuidedSurface.captureFailure(state))
        assertTrue(permits(detail(), state))
        assertFalse(CommerceControlPolicy.blockedAction("tap", "查看优惠明细", "OPEN_DISCOUNT_PANEL"))
    }

    @Test fun movedDisabledOrRelabelledNativeArrowCannotRebind() {
        val expected = arrow(detail())
        val moved = arrow(detail())
        moved.getJSONObject("bounds").put("left", 1204)
        assertFalse(GuidedSurface.exactTarget(expected, moved))
        assertFalse(GuidedSurface.exactTarget(expected, arrow(detail()).put("enabled", false)))
        assertFalse(GuidedSurface.exactTarget(expected, arrow(detail()).put("text", "立即领取")))
        assertFalse(GuidedSurface.exactTarget(expected, arrow(detail()).put("className", "android.widget.Button")))
    }

    @Test fun contentChangesAndProtectedSurfacesStillRejectOfferNavigation() {
        val expected = detail()
        val changed = detail()
        nodes(changed).single { it.optString("text") == "24期息费5折" }.put("text", "24期息费8折")
        assertFalse(permits(changed, expected))
        assertFalse(permits(detail().put("protectedShop", true), expected))
        assertFalse(permits(detail().put("screenReady", false), expected))
        val checkout = detail()
        arrow(checkout).put("text", "确认订单")
        assertFalse(permits(checkout, expected))
    }

    @Test fun savedArrowPointIsFreeOfCommerceControlsAndClaimTextIsBlocked() {
        val state = detail()
        val box = arrow(state).getJSONObject("bounds")
        val x = (box.getInt("left") + box.getInt("right")) / 2
        val y = (box.getInt("top") + box.getInt("bottom")) / 2
        assertEquals(1215, x)
        assertEquals(1610, y)
        val maxArea = state.getInt("width").toLong() * state.getInt("height") * 2 / 5
        // Replay the saved subset of textsAt's point/area gate. The actual
        // service traverses the fresh, uncapped AccessibilityNodeInfo tree.
        val localTexts = nodes(state).filter { node ->
            val b = node.getJSONObject("bounds")
            x >= b.getInt("left") && x < b.getInt("right") &&
                y >= b.getInt("top") && y < b.getInt("bottom") &&
                (b.getInt("right") - b.getInt("left")).toLong() *
                (b.getInt("bottom") - b.getInt("top")) <= maxArea
        }.map { it.optString("text") }
        assertFalse(CommerceControlPolicy.blockedControls(localTexts))
        assertTrue(CommerceControlPolicy.blockedControls(localTexts + "立即领取"))
        assertTrue(CommerceControlPolicy.blockedAction("tap", "领取补贴购买", "OPEN_DISCOUNT_PANEL"))
        assertTrue(CommerceControlPolicy.blockedAction("tap", "加入购物车", "OPEN_DISCOUNT_PANEL"))
    }
}
