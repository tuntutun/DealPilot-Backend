package com.dealpilot.mobile

import org.json.JSONArray
import org.json.JSONObject
import org.junit.Assert.*
import org.junit.Test

class SelectedSkuCartTest {
    private val taobao = "com.taobao.taobao"
    private val jd = "com.jingdong.app.mall"
    private fun node(ref: String, label: String, y: Int, clickable: Boolean = false) =
        JSONObject().put("ref", ref).put("text", label).put("enabled", true).put("clickable", clickable)
            .put("bounds", JSONObject().put("left", 30).put("right", 450).put("top", y).put("bottom", y + 45))
    private fun screen(vararg nodes: JSONObject) = JSONObject().put("packageName", taobao).put("windowId", 9)
        .put("width", 500).put("height", 1000).put("screenReady", true).put("targets", JSONArray(nodes.toList()))
    private val spec get() = node("spec", "已选：深蓝色 512GB", 300)
    private val qty get() = node("qty", "购买数量：1件", 700)
    private val add get() = node("submit", "加入购物车", 900, true)
    private val handoff = "0123456789abcdef0123456789abcdef"

    @Test fun homeRecommendationAddIconIsNotASelectedSkuSubmit() {
        val icon = node("n83", "加入购物车按钮", 2368, true).put("bounds",JSONObject()
            .put("left",1130).put("top",2368).put("right",1253).put("bottom",2489))
        val home = screen(icon).put("packageName",jd).put("width",1280).put("height",2772)
        assertNull(SelectedSkuCart.find(home))
        // The actual footer can still bind with no parsed specification or quantity.
        assertEquals(SelectedSku("submit",null,null),SelectedSkuCart.find(screen(add)))
        assertNull(SelectedSkuCart.find(screen(node("feed", "加入购物车", 500, true))))
    }

    @Test fun bindsAddButtonWithoutMakingSkuParsingAPrerequisite() {
        val selected = SelectedSku("submit", "深蓝色 512GB", 1)
        assertEquals(selected, SelectedSkuCart.find(screen(spec, qty, add)))
        val count = node("count", "1", 698).put("editable", true)
        assertEquals(selected, SelectedSkuCart.find(screen(spec, node("q", "数量", 700), count, add).put("packageName", jd)))
        assertEquals(SelectedSku("submit", "深蓝色 512GB", null), SelectedSkuCart.find(screen(spec, add)))
        assertEquals(SelectedSku("submit", null, 1), SelectedSkuCart.find(screen(qty, add)))
        assertNull(SelectedSkuCart.find(screen(spec, qty, node("other", "数量：2", 720), add))?.quantity)
        assertNull(SelectedSkuCart.find(screen(spec, qty, add, node("other", "加入购物车", 950, true))))
        assertNull(SelectedSkuCart.find(screen(spec, qty, add.put("enabled", false))))
        assertNull(SelectedSkuCart.find(screen(spec, qty, add).put("screenReady", false)))
        assertNull(SelectedSkuCart.find(screen(spec, qty, add, node("challenge", "安全验证", 220))))
        assertNull(SelectedSkuCart.find(screen(spec, qty, add, node("receipt", "已加入购物车", 510))))
        assertEquals("entry", SelectedSkuCart.find(screen(spec, qty, add, node("shop", "店铺", 905), node("cs", "客服", 905)))?.operation)
    }

    @Test fun onlyAddModeCanBindAGenericSkuConfirmation() {
        val ok = node("submit", "确定", 900, true)
        assertNull(SelectedSkuCart.find(screen(spec, qty, ok)))
        assertNull(SelectedSkuCart.find(screen(spec, qty, node("old-footer", "加入购物车", 910), ok)))
        val toolbar = node("toolbar", "", 290, true)
        assertNull(SelectedSkuCart.find(screen(spec, qty, toolbar, node("old-entry", "加入购物车", 300).put("parentRef", "toolbar"), ok)))
        assertNotNull(SelectedSkuCart.find(screen(spec, qty, node("heading", "加入购物车", 300), ok)))
        assertNotNull(SelectedSkuCart.find(screen(spec, qty, ok.put("resourceId", "shop:id/sku_confirm_add_cart"))))
        assertNull(SelectedSkuCart.find(screen(spec, qty, ok, node("buy", "立即购买", 930, true))))
        assertNull(SelectedSkuCart.find(screen(spec, qty, node("pay", "领券加购", 900, true))))
        assertNull(SelectedSkuCart.find(screen(spec, qty, node("pay", "加入购物车并购买", 900, true))))
        val option = node("selected", "256GB", 560).put("resourceId", "shop:id/sku_option").put("selected", true)
        assertNull(SelectedSkuCart.find(screen(spec, qty, option, add))?.spec)
        assertEquals("256GB", SelectedSkuCart.find(screen(qty, option, add))?.spec)
    }

    @Test fun submissionIsBoundToTaskFrameSkuQuantityAndHumanInvitation() {
        val state = screen(spec, qty, add)
        val choice = SelectedSkuCart.find(state)!!
        val capture = SkuFrame("task", "photo", taobao, 9, choice)
        val args = JSONObject().put("selected_sku_authorized", true).put("selected_sku_handoff", handoff)
            .put("selected_sku_frame", "photo").put("selected_spec", "深蓝色 512GB").put("selected_quantity", 1)
        val req = JSONObject().put("request_id", "task:SOURCE:ADD_SELECTED_SKU:$handoff").put("args", args)
        assertTrue(capture.matches("task", req, choice, state))
        assertFalse(capture.matches("other", req, choice, state))
        assertFalse(capture.matches("task", req, choice.copy(quantity = 2), state))
        assertFalse(capture.matches("task", req, choice, JSONObject(state.toString()).put("packageName", jd)))
        assertFalse(capture.matches("task", req, choice, JSONObject(state.toString()).put("windowId", 10)))
        args.put("selected_sku_frame", "old")
        assertFalse(capture.matches("task", req, choice, state))
        args.put("selected_sku_frame", "photo").put("selected_sku_authorized", false)
        assertFalse(capture.matches("task", req, choice, state))
        args.put("selected_sku_authorized", true).put("selected_sku_handoff", handoff.reversed())
        assertFalse(capture.matches("task", req, choice, state))
        assertTrue(CommerceControlPolicy.blockedAction("tap", "确定", SelectedSkuCart.intent))
    }

    @Test fun receiptsMustFollowThisClickAndBelongToTheSameTaskAndPlatform() {
        val log = TransientTextLog()
        log.record("toast", taobao, listOf("加购成功"), 100)
        val click = SkuClick("task", handoff, taobao, log.sequence, 600)
        log.record("toast", jd, listOf("已加入购物车"), 700)
        log.record("toast", "android", listOf("加购成功"), 800)
        log.record("view", taobao, listOf("加购成功后可以领取优惠"), 850)
        assertNull(click.receipt("task", taobao, 900, log))
        log.record("view", taobao, listOf("已加入购物车"), 1200)
        assertEquals(handoff, click.receipt("task", taobao, 1320, log)?.getString("handoff"))
        assertEquals("已加入购物车", click.receipt("task", taobao, 1350, log)?.getString("text"))
        assertNull(click.receipt("other", taobao, 1400, log))
        assertNull(click.receipt("task", jd, 1400, log))
        assertNull(click.receipt("task", taobao, 6000, log))
    }

    @Test fun exactSemanticButtonsDoNotInheritUnrelatedToolbarLabels() {
        val aggregate = "店铺 客服 收藏 购物车 加入购物车 立即购买"
        assertFalse(CommerceControlPolicy.blocksBoundClick(aggregate, inertParent = true, authorizedAddLabel = false))
        assertTrue(CommerceControlPolicy.blocksBoundClick(aggregate, inertParent = false, authorizedAddLabel = false))
        assertTrue(CommerceControlPolicy.blocksBoundClick("立即购买", inertParent = true, authorizedAddLabel = false))
        assertFalse(CommerceControlPolicy.blocksBoundClick("加入购物车", inertParent = false, authorizedAddLabel = true))
        assertTrue(CommerceControlPolicy.blocksBoundClick("领券加入购物车", inertParent = false, authorizedAddLabel = true))
        assertTrue(CommerceControlPolicy.blocksBoundClick("加入购物车", inertParent = false, authorizedAddLabel = false))
    }
    @Test fun observedAddEntryAllowsGenericConfirmButBuyEntryRevokesIt() {
        val mode = SkuAddMode()
        val confirm = screen(spec, qty, node("submit", "确定", 900, true))
        assertNull(SelectedSkuCart.find(confirm))
        mode.clicked(taobao, listOf("加入购物车"), 100)
        assertTrue(mode.active(taobao, 200))
        assertFalse(mode.active(jd, 200))
        assertNotNull(SelectedSkuCart.find(confirm.put("skuOpenedForAdd", mode.active(taobao, 200))))
        mode.clicked(taobao, listOf("立即购买"), 300)
        assertFalse(mode.active(taobao, 400))
        assertNull(SelectedSkuCart.find(confirm.put("skuOpenedForAdd", mode.active(taobao, 400))))
        mode.clicked(taobao, listOf("加入购物车"), 500)
        assertFalse(mode.active(taobao, 601_000))
    }

    @Test fun countdownChangesDoNotInvalidateSkuImageButQuantityChangesDo() {
        val first = screen(spec, qty, add, node("timer", "仅剩 09:02:41", 200))
        first.put("selectedSkuAdd", SelectedSkuCart.find(first)!!.json())
        val next = JSONObject(first.toString())
        next.getJSONArray("targets").getJSONObject(3).put("text", "仅剩 09:02:40")
        assertTrue(GuidedSurface.sameCaptureContent(first, next))
        next.getJSONArray("targets").getJSONObject(1).put("text", "购买数量：2件")
        assertFalse(GuidedSurface.sameCaptureContent(first, next))
    }

}
