package com.dealpilot.mobile

import org.json.JSONArray
import org.json.JSONObject
import org.junit.Assert.*
import org.junit.Test

class ReadonlyOfferSessionTest {
    private val a="a".repeat(32);private val b="b".repeat(32);private val c="c".repeat(32);private val h="d".repeat(32)
    private fun unknown(pkg:String="com.jingdong.app.mall")=JSONObject().put("packageName",pkg)
        .put("screenReady",true).put("width",1000).put("height",2000).put("windowId",7)
        .put("targets",JSONArray()).put("windows",JSONArray().put(JSONObject().put("id",7).put("layer",0).put("type",1)))
    @Test fun unknownShopMayBeObservedOnlyThroughExplicitReadOnlyHandoff() {
        for(pkg in listOf("com.jingdong.app.mall","com.taobao.taobao","com.tmall.wireless")) {
            val state=unknown(pkg)
            assertEquals("capture_surface_unconfirmed",GuidedSurface.captureFailure(state))
            assertNull(GuidedSurface.captureFailure(state,readonlyOfferHandoff=true))
            for(intent in listOf("BROWSE_OFFER_READONLY","CLAIM_PROMOTION","AUTHENTICATE","PAY","SELECT_CART_ROW"))
                assertFalse(GuidedSurface.permits("tap",intent,state,state,"com.dealpilot.mobile",true,
                    boundNavigationTarget=true,visualOffer=true))
        }
        assertEquals("unsupported_foreground",GuidedSurface.captureFailure(unknown("com.other.app"),readonlyOfferHandoff=true))
    }
    @Test fun unknownObservationDoesNotExemptLockProtectionOrCoveringWindows() {
        assertEquals("screen_not_ready",GuidedSurface.captureFailure(unknown().put("screenReady",false),readonlyOfferHandoff=true))
        assertEquals("protected_surface",GuidedSurface.captureFailure(unknown().put("protectedShop",true),readonlyOfferHandoff=true))
        for(label in listOf("请输入验证码","确认订单","请先登录")) {
            val state=unknown().put("targets",JSONArray().put(JSONObject().put("text",label)))
            assertEquals("protected_surface",GuidedSurface.captureFailure(state,readonlyOfferHandoff=true))
            assertTrue(GuidedSurface.protectedImageText(JSONArray().put(JSONObject().put("text",label))))
        }
        val state=unknown();state.getJSONArray("windows").put(JSONObject().put("id",8).put("layer",1).put("type",4)
            .put("package","android").put("bounds",JSONObject().put("left",0).put("top",0).put("right",1000).put("bottom",1000)))
        assertEquals("capture_window_obscured",GuidedSurface.captureFailure(state,readonlyOfferHandoff=true))
        assertEquals("window_inventory_stale",GuidedSurface.captureFailure(unknown().put("windows",JSONArray()),readonlyOfferHandoff=true))
    }
    @Test fun frameHandoffTaskAndRequestMustAllMatch() {
        val session=ReadonlyOfferSession()
        assertFalse(session.permits("task",a,h,"first"))
        assertFalse(session.bind("task",a,"invalid"))
        assertTrue(session.bind("task",a,h))
        assertTrue(session.permits("task",a,h,"first"))
        assertFalse(session.permits("other",a,h,"first"))
        assertFalse(session.permits("task",b,h,"first"))
        assertFalse(session.permits("task",a,b,"first"))
        assertFalse(session.permits("task",a,h,""))
        session.invalidate()
        assertFalse(session.permits("task",a,h,"first"))
    }
    @Test fun eachDispatchConsumesItsFrameAndSameHandoffNeverExceedsTwo() {
        val session=ReadonlyOfferSession()
        assertTrue(session.bind("task",a,h));assertTrue(session.consume("task",a,h,"one"))
        assertFalse(session.consume("task",a,h,"retry"))
        assertTrue(session.bind("task",b,h));assertFalse(session.consume("task",b,h,"one"))
        assertTrue(session.consume("task",b,h,"two"))
        assertTrue(session.bind("task",c,h));assertFalse(session.consume("task",c,h,"three"))
        assertTrue(session.bind("task",c,b));assertTrue(session.consume("task",c,b,"new-handoff"))
    }
}
