package com.dealpilot.mobile

import org.json.JSONArray
import org.json.JSONObject
import org.junit.Assert.*
import org.junit.Test

class CartAmountSectionTest {
    private val viewer=listOf(0,490,1280,2590)
    private fun row(text:String,vararg box:Int)=JSONObject().put("text",text).put("bounds",JSONArray(box.toList()))
    /** Only the relevant anonymous rows from the actual d469 cart screenshot. */
    private fun rows()=JSONArray().put(row("金颧明细",522,560,758,617)).put(row("X",1168,598,1221,651))
        .put(row("商品总价",44,1270,255,1321)).put(row("¥8999",979,1268,1173,1328))
        .put(row("店鋪优惠",125,1400,322,1454)).put(row("-¥1100 v",982,1396,1226,1452))
        .put(row("优惠共减¥1100合计¥7899",430,1799,1167,1857))
        .put(row("结算(1)",963,2598,1115,2647))
    private fun find(r:JSONArray)=CartAmountSection.find(r,1280,2772,viewer)
    @Test fun actualOcrMisspellingRequiresAmountSheetAndBindsOnlyLeftLabel() {
        val proof=find(rows())!!
        assertEquals("店铺优惠",proof.button.label)
        assertEquals(223,proof.button.x);assertEquals(1427,proof.button.y)
        assertEquals(listOf(522,560,758,617),proof.heading)
        assertEquals(listOf(982,1396,1226,1452),proof.amount)
        val args=JSONObject().put("visual_cart_discount_section",true).put("native_intent","OPEN_OFFER_SECTION")
            .put("target_text","店铺优惠").put("x",223).put("y",1427)
            .put("visual_offer_control",JSONArray(listOf(125,1400,322,1454)))
            .put("cart_discount_heading_bounds",JSONArray(proof.heading)).put("cart_discount_amount_bounds",JSONArray(proof.amount))
        assertTrue(CartAmountSection.matches(proof,args))
        assertFalse(CartAmountSection.matches(proof,JSONObject(args.toString()).put("x",1100)))
        assertFalse(CartAmountSection.matches(proof,JSONObject(args.toString()).put("native_intent","CLAIM_PROMOTION")))
        assertFalse(CartAmountSection.matches(proof,JSONObject(args.toString()).put("visual_cart_discount_section",false)))
        val exact=rows();exact.getJSONObject(0).put("text","金额明细");assertNotNull(find(exact))
    }
    @Test fun expandedZeroUnarrowedOrCommerceRowsCannotAuthorizeExpansion() {
        for(amount in listOf("-¥0 v","-¥1100 ^","-¥1100","¥1100 v","-¥1100 v领取")) {
            val r=rows();r.getJSONObject(5).put("text",amount);assertNull(amount,find(r))
        }
        for(label in listOf("领取店铺优惠","店铺优惠并结算","店铺优惠规则","取消店铺优惠")) {
            val r=rows();r.getJSONObject(4).put("text",label);assertNull(label,find(r))
        }
    }
    @Test fun unrelatedHeadingMissingContextShiftedAmountAndPaymentPageAreRejected() {
        for(index in listOf(0,1,2,6)) { val r=rows();r.getJSONObject(index).put("text","其他内容");assertNull(find(r)) }
        val moved=rows();moved.getJSONObject(5).put("bounds",JSONArray(listOf(982,1800,1226,1850)))
        assertNull(find(moved))
        assertNull(find(rows().put(row("确认订单",10,200,400,250))))
        assertNull(CartAmountSection.find(rows(),1280,2772,listOf(0,490,1280,2772)))
    }
}
