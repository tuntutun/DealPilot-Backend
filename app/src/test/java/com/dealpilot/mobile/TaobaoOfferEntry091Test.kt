package com.dealpilot.mobile

import org.json.JSONObject
import org.junit.Assert.*
import org.junit.Test

/** Native guard replay only: the nested carousel requires no Android policy change. */
class TaobaoOfferEntry091Test {
    private fun detail(): JSONObject = javaClass.classLoader!!
        .getResourceAsStream("taobao-offer-entry-091/entry.json")!!.bufferedReader()
        .use { JSONObject(it.readText()).getJSONObject("state") }
    private fun nodes(state: JSONObject): List<JSONObject> = state.getJSONArray("targets").let { rows ->
        (0 until rows.length()).map { rows.getJSONObject(it) }
    }
    private fun arrow(state: JSONObject) = nodes(state).single { it.optString("ref") == "n29" }
    private fun permits(current: JSONObject, expected: JSONObject) = GuidedSurface.permits(
        "tap", "OPEN_DISCOUNT_PANEL", current, expected, "com.dealpilot.mobile", true,
        boundNavigationTarget = true)

    @Test fun actualNamedArrowAlreadyPassesNativeNavigationAndVisualEntryGuards() {
        val state=detail();val target=arrow(state);val b=target.getJSONObject("bounds")
        assertNull(GuidedSurface.captureFailure(state))
        assertTrue(permits(detail(),state))
        assertEquals(1,nodes(detail()).count { GuidedSurface.exactTarget(target,it) })
        assertTrue(GuidedSurface.namedOfferChevron(target.getString("text")))
        assertFalse(target.getBoolean("clickable"))
        // The existing service's visual_entry gate uses this exact narrow live
        // arrow; it does not reimpose the Python offer-text nesting limit.
        assertTrue(b.getInt("left") >= state.getInt("width")*.7)
        assertTrue(b.getInt("right")-b.getInt("left") <= state.getInt("width")*.1)
        assertTrue(b.getInt("bottom")-b.getInt("top") <= state.getInt("height")*.06)
        assertEquals(1197,(b.getInt("left")+b.getInt("right"))/2)
        assertEquals(1669,(b.getInt("top")+b.getInt("bottom"))/2)
        assertFalse(CommerceControlPolicy.blockedAction("tap","查看优惠明细","OPEN_DISCOUNT_PANEL"))
    }

    @Test fun changedDisabledOrClaimArrowCannotRebind() {
        val expected=arrow(detail())
        val moved=arrow(detail());moved.getJSONObject("bounds").put("left",1172)
        assertFalse(GuidedSurface.exactTarget(expected,moved))
        assertFalse(GuidedSurface.exactTarget(expected,arrow(detail()).put("enabled",false)))
        assertFalse(GuidedSurface.exactTarget(expected,arrow(detail()).put("text","立即领取")))
        assertFalse(GuidedSurface.namedOfferChevron("查看优惠并领取"))
        assertTrue(CommerceControlPolicy.blockedAction("tap","立即领取","OPEN_DISCOUNT_PANEL"))
    }

    @Test fun changedProductOrProtectedScreenStillStopsOfferNavigation() {
        val expected=detail();val changed=detail()
        nodes(changed).single { it.optString("ref")=="n35" }.put("text","Xiaomi 17 Ultra 徕卡版手机")
        assertFalse(permits(changed,expected))
        assertFalse(permits(detail().put("protectedShop",true),expected))
        assertFalse(permits(detail().put("screenReady",false),expected))
    }
}
