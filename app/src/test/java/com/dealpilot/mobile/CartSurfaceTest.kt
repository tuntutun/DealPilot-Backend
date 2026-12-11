package com.dealpilot.mobile

import org.json.JSONArray
import org.json.JSONObject
import org.junit.Assert.*
import org.junit.Test

class CartSurfaceTest {
    private val taobao = "com.taobao.taobao"
    private val cart = "com.taobao.android.trade.cart.CartActivity"
    private val detail = "com.taobao.android.detail.alittdetail.TTDetailActivity"

    private fun state(vararg captions: Pair<String,Int>) = JSONObject().put("packageName",taobao)
        .put("width",500).put("height",1000).put("windowId",7).put("screenReady",true)
        .put("targets",JSONArray(captions.map { (caption,y) ->
            JSONObject().put("text",caption).put("bounds",
                JSONObject().put("left",30).put("right",255).put("top",y).put("bottom",y+35))
        }))

    @Test fun loggedTaobaoCartActivityBelongsOnlyToItsLiveWindow() {
        val windows = CartWindow()
        windows.changed(taobao, 3, detail)
        windows.changed(taobao, 7, cart)
        assertNull(windows.current(taobao, 3)) // The old detail window can still be selected during the transition.
        assertEquals(cart, windows.current(taobao,7))
        windows.changed(taobao,7,"android.widget.FrameLayout")
        assertEquals(cart, windows.current(taobao,7))
        assertNull(windows.current("com.jingdong.app.mall",7))
        windows.changed(taobao,7,detail)
        assertNull(windows.current(taobao,7))
        windows.changed(taobao,7,cart)
        windows.removed(7)
        assertNull(windows.current(taobao,7))
        assertFalse(CartWindow.known(taobao,"com.fake.CartActivity"))
        assertFalse(CartWindow.known("com.jingdong.app.mall",cart))
    }

    @Test fun missingFooterAndEmptyCartDoNotBecomeNavigationFailures() {
        val shell = state().put("cartActivityClass",cart)
        assertTrue(GuidedSurface.isCart(shell))
        assertTrue(GuidedSurface.canCapture(shell))
        assertFalse(CartSurface.hasReadableContent(shell))
        val header = state("购物车（2）" to 65, "管理" to 55, "商品数量1件" to 320)
        assertTrue(GuidedSurface.isCart(header))
        assertTrue(CartSurface.hasReadableContent(header))
        assertTrue(GuidedSurface.isCart(state("购物车" to 60, "购物车还是空的" to 450)))
        assertFalse(GuidedSurface.isCart(state("管理" to 60, "购物车" to 930)))
        assertFalse(GuidedSurface.canCapture(state("购物车" to 65,"安全验证" to 450).put("cartActivityClass",cart),true))
        assertFalse(GuidedSurface.isCart(state("优惠明细" to 300,"关闭" to 250).put("cartActivityClass",cart)))
    }

    @Test fun selectedBottomCartTabPermitsOnlyAnInspectionCapture() {
        // 0.6.0 JD: the cart is a tab of MainFrameActivity; "购物车5" is the selected bottom tab.
        fun jd(selected: Boolean, caption: String = "购物车5", y: Int = 2153) = JSONObject()
            .put("packageName","com.jingdong.app.mall").put("width",1080).put("height",2340).put("windowId",9)
            .put("screenReady",true).put("targets",JSONArray(listOf(
                JSONObject().put("text","首页").put("selected",false).put("bounds",
                    JSONObject().put("left",144).put("right",320).put("top",2153).put("bottom",2206)),
                JSONObject().put("text",caption).put("selected",selected).put("bounds",
                    JSONObject().put("left",672).put("right",848).put("top",y).put("bottom",y+53)))))
        assertTrue(CartSurface.selectedCartTab(jd(true)))
        assertTrue(GuidedSurface.canCapture(jd(true), true))
        assertFalse(GuidedSurface.canCapture(jd(true), false))
        assertFalse(CartSurface.selectedCartTab(jd(false)))
        assertFalse(CartSurface.selectedCartTab(jd(true, "加入购物车")))
        assertFalse(CartSurface.selectedCartTab(jd(true, y = 400)))
        assertFalse(GuidedSurface.isCart(jd(true)))
    }

    @Test fun newWindowAuthorizesLocalInspectionOnceBoundToTheSameTrip() {
        val trip = CartTransition()
        trip.sent("task",taobao,3,1000)
        assertFalse(trip.candidate("task",taobao,3,1100))
        assertTrue(trip.candidate("task",taobao,3,1350))
        assertFalse(trip.candidate("other",taobao,7,1120))
        assertFalse(trip.candidate("task","com.jingdong.app.mall",7,1130))
        assertTrue(trip.candidate("task",taobao,7,1150))
        assertFalse(trip.candidate("task",taobao,9,1200))
        assertFalse(trip.candidate("task",taobao,7,15000))
        val candidate = state().put("cartDestinationCandidate",true)
        assertFalse(GuidedSurface.isCart(candidate))
        assertFalse(GuidedSurface.canCapture(candidate))
        assertTrue(GuidedSurface.canCapture(candidate,cartHandoff=true))
    }

    @Test fun transientNodeIndexesDoNotInvalidateTheSameUniqueButton() {
        val a = state("购物车" to 930).getJSONArray("targets").getJSONObject(0)
            .put("ref", "n32").put("className", "TextView").put("resourceId", "cart")
        val b = JSONObject(a.toString()).put("ref", "n33")
        assertTrue(BoundButton.same(a,b))
        b.put("text", "我的订单")
        assertFalse(BoundButton.same(a,b))
        assertTrue(SelectedSkuCart.requestMatches("t:SOURCE:ADD_SELECTED_SKU:h:3","t","h"))
        assertFalse(SelectedSkuCart.requestMatches("t:SOURCE:ADD_SELECTED_SKU:h:4","t","h"))
        assertFalse(SelectedSkuCart.requestMatches("other:SOURCE:ADD_SELECTED_SKU:h:1","t","h"))
    }

    @Test fun onlyExplicitCartReadMayInspectAnUnidentifiedShoppingWebView() {
        val shell = state("返回" to 80, "加载中…" to 450)
        assertFalse(GuidedSurface.canCapture(shell, cartHandoff = true))
        assertTrue(GuidedSurface.canCapture(shell, cartHandoff = true, confirmedCart = true))
        assertFalse(GuidedSurface.isCart(shell))
        assertFalse(GuidedSurface.canCapture(state("我的订单" to 70), true, true))
        assertFalse(GuidedSurface.canCapture(state("请输入验证码" to 200), true, true))
        assertFalse(GuidedSurface.canCapture(state().put("packageName", "other.app"), true, true))
        assertFalse(GuidedSurface.canCapture(state().put("screenReady", false), true, true))
    }
    @Test fun expiredArrivalMarkerStillAllowsTheUsersExplicitCartRead() {
        val trip=CartTransition()
        trip.sent("task",taobao,3,0)
        assertTrue(trip.candidate("task",taobao,7,1000))
        assertFalse(trip.candidate("task",taobao,7,70_000))
        val shell=state().put("targets",JSONArray())
        assertFalse(GuidedSurface.canCapture(shell,cartHandoff=true))
        assertTrue(GuidedSurface.canCapture(shell,cartHandoff=true,confirmedCart=true))
        assertFalse(GuidedSurface.isCart(shell)) // Capture permission does not prove arrival or a price.
    }
    @Test fun equalTotalsStillDetectChangedCheckboxSelection() {
        val s=state("合计:¥280" to 880,"结算(1)" to 940)
        val checkbox=JSONObject().put("text","商品复选框").put("checked",false)
        s.getJSONArray("targets").put(checkbox)
        val before=GuidedSurface.cartKey(s)
        checkbox.put("checked",true)
        assertNotEquals(before,GuidedSurface.cartKey(s))
    }
}
