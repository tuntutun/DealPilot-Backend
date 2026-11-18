package com.dealpilot.mobile

import org.json.JSONArray
import org.json.JSONObject
import org.junit.Assert.*
import org.junit.Test

class GuidedSurfaceTest {
    private fun state(vararg labels: String) = JSONObject().put("screenReady",true).put("packageName","com.taobao.taobao")
        .put("targets",JSONArray(labels.map { JSONObject().put("text",it) }))

    @Test fun receiptIsNotPermissionToTapAnOldOrSensitivePage() {
        val before = state("原商品","查看优惠","加入购物车")
        val after = state("新商品","查看优惠","加入购物车")
        assertFalse(GuidedSurface.permits("tap","OPEN_DISCOUNT_PANEL",after,before,"workbench",true))
        assertFalse(GuidedSurface.permits("tap","CLAIM_PROMOTION",before,before,"workbench",true))
        assertFalse(GuidedSurface.permits("tap","OPEN_DISCOUNT_PANEL",before,before,"workbench",false))
        val verified = state("操作频繁","加入购物车")
        assertFalse(GuidedSurface.canCapture(verified))
        assertFalse(GuidedSurface.permits("tap","OPEN_SEARCH",verified,verified,"workbench",true))
        assertTrue(GuidedSurface.permits("tap","OPEN_DISCOUNT_PANEL",before,before,"workbench",true))
    }
    @Test fun lockedOrCoveredContentCannotBeSavedAsAShoppingPicture() {
        assertFalse(GuidedSurface.canCapture(state("优惠明细").put("screenReady",false)))
        fun window(id: Int, type: Int, layer: Int) = JSONObject().put("id",id).put("type",type).put("layer",layer)
            .put("bounds",JSONObject().put("top",0).put("left",0).put("bottom",1000).put("right",500))
        val cart = state("全选","结算(1)","合计 280 元").put("windowId",1).put("height",1000).put("width",500)
        assertTrue(GuidedSurface.isCart(cart))
        assertFalse(GuidedSurface.canCapture(cart.put("windows",JSONArray().put(window(1,1,0)).put(window(2,3,5)))))
    }
    @Test fun overlayShowsTheExactInvitationAndFinalThreshold() {
        val task = JSONObject().put("id","task").put("guided",true).put("status","HUMAN_WAIT").put("step",2).put("platform","JD")
            .put("manual_request",JSONObject().put("id","selection").put("title","在京东站内选商品")
                .put("buttons",JSONArray().put(JSONObject().put("id","detail").put("label","我已进详情，查优惠"))))
        val waiting = OverlayProgress.from(JSONObject().put("task",task))!!
        assertEquals("selection",waiting.invitation)
        assertEquals(listOf("detail" to "我已进详情，查优惠"),waiting.choices)
        assertTrue(waiting.headline.contains("2/6"))
        assertTrue(waiting.body.contains("完整流程"))
        task.put("status","PAUSED")
        assertTrue(OverlayProgress.from(JSONObject().put("task",task))!!.choices.isEmpty())
        task.put("status","COMPLETED").put("step",6).put("alert","还差20元可再减10元")
        assertTrue(OverlayProgress.from(JSONObject().put("task",task))!!.headline.contains("还差20元"))
    }
}
