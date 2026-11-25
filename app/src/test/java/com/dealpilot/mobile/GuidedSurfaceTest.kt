package com.dealpilot.mobile

import org.json.JSONArray
import org.json.JSONObject
import org.junit.Assert.*
import org.junit.Test

class GuidedSurfaceTest {
    @Test fun hiddenProgressFlagNeverExemptsAWindowStillInTheInventory() {
        val box=JSONObject().put("left",49).put("top",377).put("right",1115).put("bottom",2067)
        val s=state().put("width",1280).put("height",2772).put("windowId",246)
            .put("progressOverlay",JSONObject().put("attached",false).put("suppressed",true))
        val shop=JSONObject().put("id",246).put("type",1).put("layer",0)
        for (owner in listOf("com.dealpilot.mobile","another.assistant")) {
            s.put("windows",JSONArray().put(shop).put(JSONObject().put("id",249).put("type",4)
                .put("layer",3).put("package",owner).put("bounds",box)))
            assertEquals("capture_window_obscured",GuidedSurface.captureFailure(s,selectedHandoff=true))
        }
        assertNull(GuidedSurface.captureFailure(s.put("windows",JSONArray().put(shop)),selectedHandoff=true))
    }
    @Test fun captureFailureDistinguishesMissingWindowFromMissingContent() {
        val s=state().put("windowId",7).put("height",1000).put("width",500)
        assertEquals("capture_surface_unconfirmed",GuidedSurface.captureFailure(s))
        assertEquals("window_inventory_stale",GuidedSurface.captureFailure(s.put("windows",JSONArray())))
        s.put("windows",JSONArray().put(JSONObject().put("id",7).put("layer",0)))
        assertNull(GuidedSurface.captureFailure(s,selectedHandoff=true))
        assertEquals("screen_not_ready",GuidedSurface.captureFailure(s.put("screenReady",false),selectedHandoff=true))
    }

    @Test fun visualCheckboxRequiresACartAndCannotAuthorizeAnotherAction() {
        val cart=state("全选","结算(0)","合计：¥0.00")
        assertFalse(GuidedSurface.permits("tap","SELECT_CART_ROW",cart,cart,"workbench",true,visualCart=true))
        assertFalse(GuidedSurface.permits("tap","DESELECT_CART_ROW",cart,cart,"workbench",true,visualCart=true))
        assertTrue(GuidedSurface.permits("swipe","SCROLL_CART_CONTENT",cart,cart,"workbench",true,visualCart=true))
        val detail=state("加入购物车","店铺")
        assertFalse(GuidedSurface.permits("tap","SELECT_CART_ROW",detail,detail,"workbench",true,visualCart=true))
        assertFalse(GuidedSurface.permits("tap","DESELECT_CART_ROW",detail,detail,"workbench",true,visualCart=true))
        assertFalse(GuidedSurface.permits("swipe","SCROLL_CART_CONTENT",detail,detail,"workbench",true,visualCart=true))
        assertFalse(GuidedSurface.permits("tap","PAY",cart,cart,"workbench",true,visualCart=true))
    }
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
    @Test fun taobaoChevronAllowsTheNamedViewerOnly() {
        assertTrue(GuidedSurface.namedOfferChevron("큚 查看优惠"))
        assertTrue(GuidedSurface.namedOfferChevron("优惠详情，按钮"))
        assertFalse(GuidedSurface.namedOfferChevron("查看优惠并领取"))
        assertFalse(GuidedSurface.namedOfferChevron("立即领取"))
        assertFalse(GuidedSurface.namedOfferChevron(null))
    }
    @Test fun lockedOrCoveredContentCannotBeSavedAsAShoppingPicture() {
        assertFalse(GuidedSurface.canCapture(state("优惠明细").put("screenReady",false)))
        fun window(id: Int, type: Int, layer: Int) = JSONObject().put("id",id).put("type",type).put("layer",layer)
            .put("bounds",JSONObject().put("top",0).put("left",0).put("bottom",1000).put("right",500))
        val cart = state("全选","结算(1)","合计 280 元").put("windowId",1).put("height",1000).put("width",500)
        assertTrue(GuidedSurface.isCart(cart))
        assertFalse(GuidedSurface.canCapture(cart.put("windows",JSONArray().put(window(1,1,0)).put(window(2,3,5)))))
    }
    @Test fun launchingFromAnotherShopCannotReadOrTapItsContents() {
        val other = state().put("packageName", "com.jingdong.app.mall")
        assertTrue(GuidedSurface.permits("open_app", "", other, other, "workbench", false, true))
        assertFalse(GuidedSurface.permits("tap", "OPEN_SEARCH", other, other, "workbench", false, true))
        assertFalse(GuidedSurface.permits("open_app", "", other.put("protectedShop",true), other, "workbench", false, true))
    }
    @Test fun updatedFeedDoesNotInvalidateBoundSearchHeader() {
        fun feed(entry: String, card: String) = state(entry,card).put("height",1000).apply {
            getJSONArray("targets").getJSONObject(0).put("bounds",JSONObject().put("top",50))
            getJSONArray("targets").getJSONObject(1).put("bounds",JSONObject().put("top",600))
        }
        val old = feed("搜索框","原推荐")
        val next = feed("搜索框","新推荐")
        assertTrue(GuidedSurface.permits("tap","OPEN_SEARCH",next,old,"workbench",true,boundSearchTarget=true))
        assertFalse(GuidedSurface.permits("tap","OPEN_SEARCH",feed("店内搜索","新推荐"),old,"workbench",true,boundSearchTarget=true))
        assertFalse(GuidedSurface.permits("tap","OPEN_DISCOUNT_PANEL",next,old,"workbench",true,boundSearchTarget=true))
    }
    @Test fun scrollsOnlyOnTheRelevantShopSurface() {
        val detail = state("店铺","购物车","加入购物车")
        val inline = state("店铺","购物车","加入购物车","已享优惠详情","更多优惠","店铺优惠券")
        val red = state("红包详情","关闭","红包满100减8","立即领取")
        val cart = state("全选","结算(1)")
        fun scroll(to: JSONObject, intent: String, visual: Boolean = false) =
            GuidedSurface.permits("swipe",intent,to,to,"workbench",true,visualOffer=visual)
        val taobaoDetail = state("店铺,按钮","客服,按钮","ꁊ 购物车，按钮","加入购物车")
        assertTrue(scroll(taobaoDetail,"FIND_OFFER_ENTRY"))
        assertTrue(scroll(taobaoDetail,"SCROLL_OFFER_CONTENT",true))
        assertTrue(GuidedSurface.namedCartControl("ꁊ 购物车，按钮"))
        assertTrue(GuidedSurface.namedCartControl("购物车（3件商品）"))
        assertFalse(GuidedSurface.namedCartControl("加入购物车"))
        assertFalse(GuidedSurface.namedCartControl("领券并去购物车"))
        assertTrue(scroll(detail,"FIND_OFFER_ENTRY"))
        assertTrue(scroll(inline,"SCROLL_OFFER_CONTENT"))
        assertTrue(scroll(red,"SCROLL_OFFER_CONTENT"))
        assertFalse(scroll(detail,"SCROLL_OFFER_CONTENT"))
        assertTrue(scroll(detail,"SCROLL_OFFER_CONTENT",true))
        assertFalse(scroll(cart,"SCROLL_OFFER_CONTENT",true))
        assertFalse(scroll(state("红包详情","关闭","安全验证"),"SCROLL_OFFER_CONTENT",true))
        assertTrue(GuidedSurface.permits("tap","OPEN_OFFER_SECTION",red,red,"workbench",true,boundNavigationTarget=true))
        assertFalse(GuidedSurface.permits("tap","OPEN_OFFER_SECTION",detail,detail,"workbench",true,boundNavigationTarget=true))
        assertFalse(GuidedSurface.permits("tap","CLAIM_FREE_RED_PACKET",red,red,"workbench",true,boundNavigationTarget=true))
        assertFalse(GuidedSurface.isCart(state("全选","结算(1)","关闭","红包详情")))
    }

    @Test fun overlayShowsTheExactInvitationAndFinalThreshold() {
        val task = JSONObject().put("id","task").put("guided",true).put("status","HUMAN_WAIT").put("step",3).put("platform","JD")
            .put("manual_request",JSONObject().put("id","selection").put("title","在京东站内选商品")
                .put("buttons",JSONArray().put(JSONObject().put("id","detail").put("label","我已进详情，查优惠"))))
        val waiting = OverlayProgress.from(JSONObject().put("task",task))!!
        assertEquals("selection",waiting.invitation)
        assertEquals(listOf("detail" to "我已进详情，查优惠"),waiting.choices)
        assertTrue(waiting.headline.contains("3/7"))
        assertTrue(waiting.body.contains("完整流程"))
        task.put("status","PAUSED")
        assertTrue(OverlayProgress.from(JSONObject().put("task",task))!!.choices.isEmpty())
        task.put("status","COMPLETED").put("step",7).put("alert","还差20元可再减10元")
        assertTrue(OverlayProgress.from(JSONObject().put("task",task))!!.headline.contains("还差20元"))
    }
    @Test fun demandIsReviewedInTheWorkbenchAndTheCartScopeIsVisibleWhenCollapsed() {
        val request = JSONObject().put("type","guided_demand").put("id","review")
            .put("buttons",JSONArray().put(JSONObject().put("id","confirm_search").put("label","确认")))
        val task = JSONObject().put("id","task").put("guided",true).put("platform","JD").put("step",1)
            .put("status","HUMAN_WAIT").put("stage","confirm_demand").put("manual_request", request)
        val payload = JSONObject().put("task",task)
        assertTrue(OverlayProgress.from(payload)!!.choices.isEmpty())
        assertTrue(OverlayProgress.from(payload)!!.headline.contains("回任务页确认需求"))
        task.put("stage","cart_review").put("step",6).put("cart_summary","512 GB ×1 · 已选2件合计 ¥280")
            .put("background_note","优惠明细：满300减20")
        assertTrue(OverlayProgress.from(payload)!!.headline.contains("已选2件合计"))
        assertTrue(OverlayProgress.from(payload)!!.body.contains("满300减20"))
    }
}
