package com.dealpilot.mobile

import org.json.JSONArray
import org.json.JSONObject
import org.junit.Assert.*
import org.junit.Test

class GuidedSurfaceTest {
    private fun jdDetail()=state("华为笔记本 Pro S","¥7899","已选 丝绒白 16GB 512GB","优惠详情","加入购物车","店铺","距结束 09:02:41","第1张图片，共8张")
        .put("packageName","com.jingdong.app.mall").put("width",1280).put("height",2772).apply {
            val array=getJSONArray("targets")
            for(i in 0 until array.length())array.getJSONObject(i).put("resourceId","com.jd.lib.productdetail:id/x$i")
                .put("className","android.widget.TextView").put("enabled",true)
                .put("bounds",JSONObject().put("left",40).put("top",300+i*120).put("right",1000).put("bottom",350+i*120))
        }
    @Test fun obfuscatedJdIdsAllowOnlyExplicitTimerAndImagePageChanges() {
        val before=jdDetail();val after=JSONObject(before.toString())
        after.getJSONArray("targets").getJSONObject(6).put("text","距结束 09:02:40")
        after.getJSONArray("targets").getJSONObject(7).put("text","第2张图片，共8张")
        assertTrue(GuidedSurface.sameCaptureContent(before,after))
        assertTrue(GuidedSurface.permits("tap","OPEN_DISCOUNT_PANEL",after,before,"workbench",true,boundNavigationTarget=true))
        assertFalse(GuidedSurface.permits("tap","OPEN_DISCOUNT_PANEL",after,before,"workbench",true))
        assertFalse(GuidedSurface.permits("tap","CLAIM_PROMOTION",after,before,"workbench",true,boundNavigationTarget=true))
    }
    @Test fun unchangedRecognizedTitleCannotHidePriceSkuOrSelectionChanges() {
        for((index,value) in listOf(0 to "其他笔记本",1 to "¥7999",2 to "已选 蓝色 32GB 1TB",7 to "第2张图片，共9张")) {
            val before=jdDetail();before.getJSONArray("targets").getJSONObject(0).put("resourceId","shop:id/item_title")
            val after=JSONObject(before.toString());after.getJSONArray("targets").getJSONObject(index).put("text",value)
            assertFalse("changed $value",GuidedSurface.sameCaptureContent(before,after))
        }
        val before=jdDetail();val after=JSONObject(before.toString())
        after.getJSONArray("targets").getJSONObject(2).put("selected",true)
        assertFalse(GuidedSurface.sameCaptureContent(before,after))
        assertFalse(GuidedSurface.permits("tap","OPEN_DISCOUNT_PANEL",after,before,"workbench",true,boundNavigationTarget=true))
        assertTrue(GuidedSurface.captureChanges(before,after).getBoolean("selection_changed"))
    }
    @Test fun arbitraryCarouselCopyExpiryAndSensitivePagesRemainStrict() {
        for((old,next) in listOf("有效期至2027-01-01 09:02:41" to "有效期至2027-01-01 09:02:40",
                "倒计时 有效期至2027-01-01 09:02:41" to "倒计时 有效期至2027-01-01 09:02:40",
                "满300减20" to "满400减20","蓝色" to "白色","1/16" to "2/16","推荐甲商品" to "推荐乙商品")) {
            val before=jdDetail();before.getJSONArray("targets").getJSONObject(6).put("text",old)
            val after=JSONObject(before.toString());after.getJSONArray("targets").getJSONObject(6).put("text",next)
            assertFalse(GuidedSurface.sameCaptureContent(before,after))
        }
        val before=jdDetail();val after=JSONObject(before.toString())
        after.getJSONArray("targets").getJSONObject(6).put("text","请输入验证码123456")
        val diag=GuidedSurface.captureChanges(before,after)
        assertFalse(GuidedSurface.sameCaptureContent(before,after))
        assertTrue(diag.getBoolean("text_redacted"));assertFalse(diag.toString().contains("123456"))
    }
    @Test fun diagnosticIdentifiesPriceAndBoundsChangesAndRemainsBounded() {
        val before=jdDetail();val after=JSONObject(before.toString())
        after.getJSONArray("targets").getJSONObject(1).put("text","¥7999")
        val change=GuidedSurface.captureChanges(before,after)
        assertTrue(change.getBoolean("price_changed"));assertTrue(change.getBoolean("critical_changed"))
        assertEquals(1,change.getInt("removed_count"));assertEquals(1,change.getInt("added_count"))
        assertTrue(change.getJSONArray("added").length()<=6)
    }
    @Test fun currentControlMustRebindExactlyAfterOverlayWasHidden() {
        val target=jdDetail().getJSONArray("targets").getJSONObject(3)
        assertTrue(GuidedSurface.exactTarget(target,JSONObject(target.toString())))
        for(key in listOf("text","resourceId","className")) {
            assertFalse(GuidedSurface.exactTarget(target,JSONObject(target.toString()).put(key,"changed")))
        }
        val moved=JSONObject(target.toString());moved.getJSONObject("bounds").put("top",999)
        assertFalse(GuidedSurface.exactTarget(target,moved))
        assertFalse(GuidedSurface.exactTarget(target,JSONObject(target.toString()).put("enabled",false)))
    }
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
    @Test fun popupCloseNeedsASmallMidScreenCloseControl() {
        fun close(label: String, left: Int, top: Int, size: Int, clickable: Boolean = true) = JSONObject().put("text", label)
            .put("clickable", clickable).put("bounds", JSONObject().put("left", left).put("top", top).put("right", left + size).put("bottom", top + size))
        fun home(vararg extra: JSONObject) = state("首页", "购物车", "我的淘宝", "限时福利砸中你").put("width", 1080).put("height", 2340).apply {
            extra.forEach { getJSONArray("targets").put(it) }
        }
        // Recorded Taobao poplayer: "关闭按钮" 104 px below the dialog body.
        val popup = home(close("关闭按钮", 488, 1713, 104))
        assertTrue(GuidedSurface.popupClose(popup))
        assertTrue(GuidedSurface.permits("tap", "CLOSE_POPUP", popup, popup, "workbench", true, boundNavigationTarget = true))
        assertFalse(GuidedSurface.permits("tap", "CLOSE_POPUP", popup, popup, "workbench", true, boundNavigationTarget = false))
        assertFalse(GuidedSurface.permits("tap", "CLOSE_POPUP", popup, popup, "workbench", false, boundNavigationTarget = true))
        // 0.5.72: the popup's own text carousel moved between reading and tapping.
        val scrolled = home(close("关闭按钮", 488, 1713, 104)).apply { getJSONArray("targets").put(JSONObject().put("text", "单品直降，天天享优惠")) }
        assertTrue(GuidedSurface.permits("tap", "CLOSE_POPUP", scrolled, popup, "workbench", true, boundNavigationTarget = true))
        assertFalse(GuidedSurface.permits("tap", "CLOSE_POPUP", scrolled, popup, "workbench", true, boundNavigationTarget = false))
        assertFalse(GuidedSurface.permits("tap", "OPEN_SEARCH", scrolled, popup, "workbench", true, boundNavigationTarget = true))
        assertFalse(GuidedSurface.permits("tap", "CLOSE_POPUP", home(), popup, "workbench", true, boundNavigationTarget = true))
        // No close control, a toolbar close at the very top, a huge or inert one: not a popup close.
        for (state in listOf(home(), home(close("关闭", 20, 60, 100)), home(close("关闭", 0, 900, 600)),
                home(close("关闭", 488, 1713, 104, clickable = false)), home(close("立即领取", 488, 1713, 104)))) {
            assertFalse(GuidedSurface.popupClose(state))
            assertFalse(GuidedSurface.permits("tap", "CLOSE_POPUP", state, state, "workbench", true, boundNavigationTarget = true))
        }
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
        // A pictured "金额明细" sheet over the cart scrolls inside its own bounds (0.5.109);
        // without that saved-picture proof the cart list itself is never scrolled here.
        assertTrue(scroll(cart,"SCROLL_OFFER_CONTENT",true))
        assertFalse(scroll(cart,"SCROLL_OFFER_CONTENT"))
        assertFalse(scroll(state("红包详情","关闭","安全验证"),"SCROLL_OFFER_CONTENT",true))
        assertTrue(GuidedSurface.permits("tap","OPEN_OFFER_SECTION",red,red,"workbench",true,boundNavigationTarget=true))
        assertFalse(GuidedSurface.permits("tap","OPEN_OFFER_SECTION",detail,detail,"workbench",true,boundNavigationTarget=true))
        assertFalse(GuidedSurface.permits("tap","CLAIM_FREE_RED_PACKET",red,red,"workbench",true,boundNavigationTarget=true))
        assertFalse(GuidedSurface.isCart(state("全选","结算(1)","关闭","红包详情")))
    }

    @Test fun overlayShowsTheExactInvitationAndLeavesFinalResultsInTheWorkbench() {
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
        assertNull(OverlayProgress.from(JSONObject().put("task",task)))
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

    @Test fun offerExpansionLabelsStayReadOnly() {
        // JD's applied-offer card and the folded rows of a cart amount sheet (0.5.107).
        assertTrue(GuidedSurface.readOnlyOfferExpansion("全部优惠"))
        for (label in listOf("店铺优惠", "店铺满减", "促销", "优惠券", "红包")) assertTrue(label, GuidedSurface.readOnlyBreakdownRow(label))
        for (label in listOf("领券结算", "结算(1)", "领取", "立即领取", "全部优惠(2)领取")) {
            assertFalse(label, GuidedSurface.readOnlyBreakdownRow(label))
            assertFalse(label, GuidedSurface.readOnlyOfferExpansion(label))
        }
    }
}
