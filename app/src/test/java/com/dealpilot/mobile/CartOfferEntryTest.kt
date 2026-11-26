package com.dealpilot.mobile

import org.json.JSONArray
import org.json.JSONObject
import org.junit.Assert.*
import org.junit.Test

class CartOfferEntryTest {
    private val jd = "com.jingdong.app.mall"
    // Actual footer geometry; the address text has been replaced.
    private fun jdRows() = JSONArray("""[
        {"text":"〈购物车(20)©示例收货点、","bounds":[71,205,755,259]},
        {"text":"全选","bounds":[113,2620,186,2655]},
        {"text":"10995.00","bounds":[643,2577,904,2629]},
        {"text":"共減¥1504.00 1明细へ","bounds":[572,2657,909,2688]},
        {"text":"去结算(1)","bounds":[992,2614,1180,2660]}]""")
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

    @Test fun actualJdFooterBindsOnlyTwoCharacterDetailsInsideTheDiscountLine() {
        val proof=CartOfferEntry.find(jdRows(),1280,2772,jd)!!
        assertEquals("明细",proof.button.label)
        assertEquals(listOf(836,2657,884,2688),listOf(proof.button.left,proof.button.top,proof.button.right,proof.button.bottom))
        assertEquals(860,proof.button.x)
        assertEquals(2672,proof.button.y)
        assertTrue(proof.button.right<proof.checkout[0]-1280*.04)
        val alternate=jdRows()
        alternate.getJSONObject(3).put("text","共减¥1504.00 |明细へ").put("bounds",JSONArray(listOf(572,2657,907,2688)))
        assertEquals(859,CartOfferEntry.find(alternate,1280,2772,jd)!!.button.x)
        // The star is only OCR page evidence, never a repaired monetary quote.
        alternate.getJSONObject(2).put("text","*19993.00")
        alternate.getJSONObject(4).put("text","去结算(2)")
        alternate.getJSONObject(1).put("text","○全选")
        assertNotNull(CartOfferEntry.find(alternate,1280,2772,jd))
    }

    @Test fun jdShortDetailsDoesNotExtendOtherPlatformsOrGenericDetailsLabels() {
        assertNull(CartOfferEntry.find(jdRows(),1280,2772))
        assertNull(CartOfferEntry.find(jdRows(),1280,2772,"com.taobao.taobao"))
        for(label in listOf("明细へ","1504.00|明细へ","共减¥1504.00|领券明细へ",
                "共减¥1504.00|明细去结算","共减¥1504.00|明细立即购买","共减¥1504.00|明细提交订单")) {
            val rows=jdRows();rows.getJSONObject(3).put("text",label)
            assertNull(label,CartOfferEntry.find(rows,1280,2772,jd))
        }
    }

    @Test fun jdFooterRequiresIndependentHeaderSelectionAndCountedCheckout() {
        for(index in listOf(0,1,2,4)) {
            val rows=jdRows();rows.remove(index)
            assertNull("missing anchor $index",CartOfferEntry.find(rows,1280,2772,jd))
        }
        for(label in listOf("去结算()","去结算(0)","去结算","无法结算(1)")) {
            val rows=jdRows();rows.getJSONObject(4).put("text",label)
            assertNull(label,CartOfferEntry.find(rows,1280,2772,jd))
        }
        for(label in listOf("10995.0","10995.000","优惠前10995.00","10995.00元")) {
            val rows=jdRows();rows.getJSONObject(2).put("text",label)
            assertNull(label,CartOfferEntry.find(rows,1280,2772,jd))
        }
        val header=jdRows();header.getJSONObject(0).put("text","搜索购物车(20)商品")
        assertNull(CartOfferEntry.find(header,1280,2772,jd))
    }

    @Test fun jdFooterRejectsConflictingAmountsDuplicateLinksAndUnsafePositions() {
        for(index in listOf(0,2,3,4)) {
            val rows=jdRows();rows.put(JSONObject(rows.getJSONObject(index).toString()))
            assertNull("duplicate anchor $index",CartOfferEntry.find(rows,1280,2772,jd))
        }
        val differentTotal=jdRows()
        differentTotal.put(JSONObject().put("text","11995.00").put("bounds",JSONArray(listOf(643,2520,904,2560))))
        assertNull(CartOfferEntry.find(differentTotal,1280,2772,jd))
        for(box in listOf(listOf(850,2657,1180,2688),listOf(572,1600,909,1631),listOf(572,2657,730,2688))) {
            val rows=jdRows();rows.getJSONObject(3).put("bounds",JSONArray(box))
            assertNull("unsafe details $box",CartOfferEntry.find(rows,1280,2772,jd))
        }
        val bodyPrice=jdRows();bodyPrice.getJSONObject(2).put("bounds",JSONArray(listOf(643,2000,904,2052)))
        assertNull(CartOfferEntry.find(bodyPrice,1280,2772,jd))
        val protected=jdRows();protected.put(JSONObject().put("text","安全验证").put("bounds",JSONArray(listOf(400,1000,800,1080))))
        assertNull(CartOfferEntry.find(protected,1280,2772,jd))
    }

    @Test fun lostDecimalStillAnchorsReadOnlyDetailsWithoutQuotingTheDigits() {
        for (label in listOf("2139900", "¥2139900", "10995")) {
            val rows=jdRows();rows.getJSONObject(2).put("text",label)
            val proof=CartOfferEntry.find(rows,1280,2772,jd)!!
            assertEquals("明细",proof.button.label)
            assertTrue(proof.button.right<proof.checkout[0]-1280*.04)
            rows.put(JSONObject(rows.getJSONObject(2).toString()))
            assertNull(CartOfferEntry.find(rows,1280,2772,jd))
        }
        val arrowOcr=jdRows()
        arrowOcr.getJSONObject(2).put("text","¥2139900")
        arrowOcr.getJSONObject(3).put("text","共减1600.00|明细 人")
        assertEquals("明细",CartOfferEntry.find(arrowOcr,1280,2772,jd)!!.button.label)
        arrowOcr.getJSONObject(3).put("text","明细 人")
        assertNull(CartOfferEntry.find(arrowOcr,1280,2772,jd))
    }
}
