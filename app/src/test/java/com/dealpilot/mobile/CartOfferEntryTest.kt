package com.dealpilot.mobile

import org.json.JSONArray
import org.json.JSONObject
import org.junit.Assert.*
import org.junit.Test

class CartOfferEntryTest {
    private fun rows() = JSONArray("""[
        {"text":"く购物车(17)","bounds":[63,199,374,255]},
        {"text":"合计:¥10900","bounds":[522,2579,796,2623]},
        {"text":"共減201查看明细へ","bounds":[435,2641,792,2679]},
        {"text":"领券结算(1)","bounds":[912,2574,1168,2623]}]""")
    @Test fun actualMergedFooterTargetsDetailsAndExcludesCheckout() {
        val proof=CartOfferEntry.find(rows(),1280,2772)!!
        assertEquals("查看明细",proof.button.label)
        assertEquals(684,proof.button.x) // Same native-pixel contract as the redacted host replay.
        assertEquals(2660,proof.button.y)
        assertTrue(proof.button.right<proof.checkout[0]-50)
        assertEquals("offer_details",proof.button.operation)
    }
    @Test fun unreadableCheckoutCountRemainsOnlyAnExclusionAnchor() {
        val rows=rows();rows.getJSONObject(3).put("text","领券结算()")
        val proof=CartOfferEntry.find(rows,1280,2772)!!
        assertEquals("查看明细",proof.button.label)
        assertEquals(684,proof.button.x)
        assertTrue(proof.button.right<proof.checkout[0]-50)
    }
    @Test fun mutatedCheckoutOrPurchaseWordsNeverBecomeReadOnlyNavigation() {
        for(label in listOf("领券结算(1)","领券查看明细","查看明细立即购买","查看明细并结算")) {
            val rows=rows();rows.getJSONObject(2).put("text",label)
            assertNull(label,CartOfferEntry.find(rows,1280,2772))
        }
        val nearCheckout=rows();nearCheckout.getJSONObject(2).put("bounds",JSONArray(listOf(850,2641,1200,2679)))
        assertNull(CartOfferEntry.find(nearCheckout,1280,2772))
        val duplicate=rows();duplicate.put(JSONObject(duplicate.getJSONObject(2).toString()))
        assertNull(CartOfferEntry.find(duplicate,1280,2772))
        val protected=rows();protected.put(JSONObject().put("text","确认订单").put("bounds",JSONArray(listOf(50,400,300,450))))
        assertNull(CartOfferEntry.find(protected,1280,2772))
    }
}
