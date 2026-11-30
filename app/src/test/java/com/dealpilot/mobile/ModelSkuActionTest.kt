package com.dealpilot.mobile

import org.json.JSONArray
import org.json.JSONObject
import org.junit.Assert.*
import org.junit.Test

class ModelSkuActionTest {
    private fun candidate(label: String="放入购物袋", purpose: String="ADD_TO_CART", operation: String="add") =
        JSONObject().put("frame_ref","frame").put("safe_to_tap",true).put("screen_kind","SKU_SELECTION")
            .put("action",JSONObject().put("purpose",purpose).put("operation",operation).put("label",label)
                .put("coordinate_space","native_pixels").put("bounds",JSONArray(listOf(100,900,400,960))))
    private fun row(text: String, top: Int=910) = JSONObject().put("text",text).put("bounds",JSONArray(listOf(100,top,400,top+30)))

    @Test fun modelCanLocateAnUnusualAddLabelWithoutSkuHeadingVocabulary() {
        val rows=JSONArray(listOf(row("定制组合 Z",400),row("放入购物袋")))
        val button=ModelSkuAction.bind(candidate(),"frame",500,1000,rows,false)!!
        assertTrue(button.modelLocated)
        assertEquals("add",button.operation)
        assertEquals(250,button.x)
        assertEquals(930,button.y)
        assertNull(VisualSkuAdd.find(rows,500,1000))
    }
    @Test fun modelStillCannotAuthorizePaymentPurchaseStaleFramesOrNonBottomControls() {
        for (label in listOf("立即购买","去结算","领券加购","付款","加入购物车并下单","取消加购","删除商品"))
            assertNull(ModelSkuAction.bind(candidate(label),"frame",500,1000,JSONArray(),false))
        assertNull(ModelSkuAction.bind(candidate(),"different",500,1000,JSONArray(),false))
        assertNull(ModelSkuAction.bind(candidate().put("safe_to_tap",false),"frame",500,1000,JSONArray(),false))
        assertNull(ModelSkuAction.bind(candidate(),"frame",500,1000,JSONArray(),true))
        assertNull(ModelSkuAction.bind(candidate(purpose="CONFIRM_SELECTED_SKU"),"frame",500,1000,JSONArray(),false))
        val top=candidate();top.getJSONObject("action").put("bounds",JSONArray(listOf(100,400,400,460)))
        assertNull(ModelSkuAction.bind(top,"frame",500,1000,JSONArray(),false))
        assertNull(ModelSkuAction.bind(candidate(),"frame",500,1000,JSONArray(listOf(row("立即购买"))),false))
        assertNull(ModelSkuAction.bind(candidate(),"frame",500,1000,JSONArray(listOf(row("安全验证",100))),false))
    }
    @Test fun modelProofRetainsHandoffIsolationAndSelectedPixelChangesAreRejected() {
        val button=ModelSkuAction.bind(candidate(),"frame",500,1000,JSONArray(),false)!!
        val handoff="0123456789abcdef0123456789abcdef"
        val proof=VisualSkuFrame("task","frame","com.taobao.taobao",7,button,emptyList(),100,handoff)
        val state=JSONObject().put("packageName","com.taobao.taobao").put("windowId",7)
        val args=JSONObject().put("selected_sku_frame","frame").put("selected_sku_handoff",handoff)
            .put("selected_sku_authorized",true).put("selected_sku_visual",true).put("target_id","visual:selected-add")
            .put("target_text",button.label).put("x",button.x).put("y",button.y)
        val request=JSONObject().put("request_id","task:SOURCE:ADD_SELECTED_SKU:$handoff").put("args",args)
        assertTrue(proof.matches("task",request,state))
        val other=handoff.reversed();args.put("selected_sku_handoff",other)
        request.put("request_id","task:SOURCE:ADD_SELECTED_SKU:$other")
        assertFalse(proof.matches("task",request,state))
        assertFalse(SkuImageGuard.compare(500,1000,100,980,{_,_->0xffffff},{x,y->if(x in 200..240 && y in 500..530) 0xff0000 else 0xffffff}).stable)
    }
    @Test fun offerTabsMustStayAtTheDrawerHeaderAndCannotBecomePurchaseButtons() {
        assertTrue(GuidedSurface.readOnlyOfferTab("开通立享",400,2600,500,560))
        assertFalse(GuidedSurface.readOnlyOfferTab("开通立享",400,2600,2300,2360))
        assertFalse(GuidedSurface.readOnlyOfferTab("一键开通",400,2600,500,560))
    }
    @Test fun offerExpansionRequiresTheWholeReadOnlyLabel() {
        for (label in listOf("已享优惠详情", "展开优惠明细", "查看全部优惠", "查看更多", "查看更多(1)", "查看更多（12）"))
            assertTrue(label, GuidedSurface.readOnlyOfferExpansion(label))
        for (label in listOf("查看更多并领取", "开通后查看更多", "查看更多(1)立即购买", "查看更多(1）", "查看更多()"))
            assertFalse(label, GuidedSurface.readOnlyOfferExpansion(label))
    }
    @Test fun cartReceiptNavigationUsesOnlyTheUniqueCloseGlyph() {
        fun text(label:String,l:Int,t:Int,r:Int,b:Int)=JSONObject().put("text",label).put("bounds",JSONArray(listOf(l,t,r,b)))
        val rows=JSONArray(listOf(text("加入购物车成功",491,832,868,883),text("X",1175,585,1216,626),
            text("去购物车结算",784,2502,1108,2553)))
        val close=CartReceiptClose.find(rows,1280,2772)!!
        assertEquals("关闭提示",close.label)
        assertEquals(1195,close.x)
        assertEquals(605,close.y)
        assertNull(CartReceiptClose.find(JSONArray(listOf(text("去购物车结算",784,2502,1108,2553))),1280,2772))
        assertNull(CartReceiptClose.find(rows.put(text("X",1100,650,1150,690)),1280,2772))
    }
}
