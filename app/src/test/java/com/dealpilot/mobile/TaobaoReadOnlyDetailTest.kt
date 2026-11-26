package com.dealpilot.mobile

import org.json.JSONArray
import org.json.JSONObject
import org.junit.Assert.*
import org.junit.Test

class TaobaoReadOnlyDetailTest {
    private fun detail(): JSONObject = javaClass.classLoader!!.getResourceAsStream("taobao-claim-detail-067.json")!!
        .bufferedReader().use { JSONObject(it.readText()).getJSONObject("state") }
    private fun remove(state: JSONObject, refs: Set<String>): JSONObject {
        val rows=state.getJSONArray("targets")
        return state.put("targets",JSONArray((0 until rows.length()).map { rows.getJSONObject(it) }
            .filter { it.optString("ref") !in refs }))
    }
    @Test fun actualNativeClaimOnlyDetailAllowsCaptureButNoPurchaseOrClaimIntent() {
        val state=detail()
        assertTrue(GuidedSurface.taobaoReadOnlyDetail(state))
        assertNull(GuidedSurface.captureFailure(state))
        assertTrue(GuidedSurface.permits("tap","OPEN_DISCOUNT_PANEL",state,state,"workbench",true,boundNavigationTarget=true))
        for(intent in listOf("CLAIM_PROMOTION","BUY_NOW","PAY","ADD_SELECTED_SKU"))
            assertFalse(intent,GuidedSurface.permits("tap",intent,state,state,"workbench",true,boundNavigationTarget=true))
        assertTrue(GuidedSurface.namedOfferChevron(state.getJSONArray("targets").getJSONObject(17).getString("text")))
        assertFalse(GuidedSurface.namedOfferChevron("领券购买"))
        assertFalse(GuidedSurface.namedOfferChevron("立即领取"))
    }
    @Test fun aPurchaseButtonWithoutIndependentProductEvidenceCannotAuthorizeCapture() {
        for(refs in listOf(setOf("n0"),setOf("n2"),setOf("n11"),setOf("n36","n37","n38"),setOf("n17","n22"))) {
            val state=remove(detail(),refs)
            assertFalse(refs.toString(),GuidedSurface.taobaoReadOnlyDetail(state))
            assertEquals("capture_surface_unconfirmed",GuidedSurface.captureFailure(state))
        }
        val state=detail();val purchase=state.getJSONArray("targets").getJSONObject(39)
        state.put("targets",JSONArray().put(purchase))
        assertFalse(GuidedSurface.canCapture(state))
    }
    @Test fun taskSurfaceProtectionAndContentChangesRemainStrict() {
        assertFalse(GuidedSurface.taobaoReadOnlyDetail(detail().put("packageName","com.jingdong.app.mall")))
        assertFalse(GuidedSurface.canCapture(detail().put("screenReady",false)))
        assertFalse(GuidedSurface.canCapture(detail().put("protectedShop",true)))
        val before=detail();val after=detail()
        after.getJSONArray("targets").getJSONObject(11).put("text","平台加补后￥43499优惠前￥44999")
        assertFalse(GuidedSurface.sameCaptureContent(before,after))
        assertFalse(GuidedSurface.permits("tap","OPEN_DISCOUNT_PANEL",after,before,"workbench",true,boundNavigationTarget=true))
    }
}
