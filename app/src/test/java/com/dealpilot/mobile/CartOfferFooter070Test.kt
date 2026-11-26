package com.dealpilot.mobile

import org.json.JSONArray
import org.json.JSONObject
import org.junit.Assert.*
import org.junit.Test

/** Coordinate/merge regression only; these tests do not run ML Kit or send input. */
class CartOfferFooter070Test {
    private val jd = "com.jingdong.app.mall"
    private val width = 1280
    private val height = 2772
    private fun original() = JSONArray("""[
        {"text":"〈购物车(20)示例收货点","bounds":[71,205,755,259]},
        {"text":"C全选","bounds":[113,2620,186,2655]},
        {"text":"1099500","bounds":[643,2577,904,2629]},
        {"text":"共减1504.00|明组^","bounds":[572,2657,909,2688]},
        {"text":"去结算(1)","bounds":[992,2614,1180,2660]}]""")
    private fun refined() = JSONArray("""[
        {"text":"全选","bounds":[226,528,372,598]},
        {"text":"10995.00","bounds":[1286,442,1808,546]},
        {"text":"共减1504.00|明细^","bounds":[1144,602,1818,664]}]""")
    private fun plan(rows: JSONArray = original()) = CartOfferEntry.footerCrop(rows, width, height, jd).crop!!
    private fun merge(rows: JSONArray = original(), crop: JSONArray = refined()) =
        CartOfferEntry.mergeFooter(rows, crop, plan(rows), width, height)
    private fun texts(rows: JSONArray) = (0 until rows.length()).map { rows.getJSONObject(it).getString("text") }

    @Test fun recordedFullImageFailureAndOfflineCropAgreeWithTheHostFixture() {
        // The crop records were read by macOS Vision, not Android ML Kit.
        // This validates shared coordinates and strict parsing, not device OCR success.
        val fixture = javaClass.classLoader!!.getResourceAsStream("cart-offer-entry-070/entry.json")!!
            .bufferedReader().use { JSONObject(it.readText()) }
        val raw = fixture.getJSONArray("original_records")
        assertNull(CartOfferEntry.find(raw, width, height, jd))
        val crop = plan(raw)
        assertEquals(fixture.getJSONArray("crop_bounds").toString(), JSONArray(crop.bounds).toString())
        val combined = CartOfferEntry.mergeFooter(raw, fixture.getJSONArray("crop_records"), crop, width, height)
        fun values(rows: JSONArray) = (0 until rows.length()).map {
            rows.getJSONObject(it).getString("text") to rows.getJSONObject(it).getJSONArray("bounds").toString()
        }
        assertEquals(values(fixture.getJSONArray("refined_records")), values(combined))
        val expected = fixture.getJSONObject("expected_action")
        val proof = CartOfferEntry.find(combined, width, height, jd)!!
        assertEquals(expected.getString("target_text"), proof.button.label)
        assertEquals(expected.getInt("x"), proof.button.x)
        assertEquals(expected.getInt("y"), proof.button.y)
        assertEquals(expected.getJSONArray("visual_cart_offer_entry").toString(),
            JSONArray(listOf(proof.button.left,proof.button.top,proof.button.right,proof.button.bottom)).toString())
        assertEquals(expected.getJSONArray("cart_checkout_bounds").toString(), JSONArray(proof.checkout).toString())
    }

    @Test fun countedCheckoutAloneBoundsTheCropAndCannotLicenseNavigation() {
        val rows = original()
        val crop = plan(rows)
        assertEquals(listOf(0, 2356, 940, 2730), crop.bounds)
        assertEquals(listOf(992, 2614, 1180, 2660), crop.checkout)
        assertEquals(2, crop.scale)
        assertNull(CartOfferEntry.find(rows, width, height, jd))
        val onlyCheckout = JSONArray().put(rows.getJSONObject(4))
        assertNotNull(CartOfferEntry.footerCrop(onlyCheckout, width, height, jd).crop)
        assertNull(CartOfferEntry.find(merge(onlyCheckout), width, height, jd))
    }

    @Test fun mappingReplacesOnlyCropControlsAndPreservesOriginalAmountAndCheckout() {
        val rows = original()
        val amount = rows.getJSONObject(2).toString()
        val checkout = rows.getJSONObject(4).toString()
        val combined = merge(rows)
        assertEquals(amount, combined.getJSONObject(1).toString())
        assertEquals(checkout, combined.getJSONObject(2).toString())
        assertEquals(listOf("〈购物车(20)示例收货点", "1099500", "去结算(1)", "全选", "共减1504.00|明细^"), texts(combined))
        val proof = CartOfferEntry.find(combined, width, height, jd)!!
        assertEquals("明细", proof.button.label)
        assertEquals(plan().checkout, proof.checkout)
        assertEquals(listOf(113, 2620, 186, 2655),
            (0..3).map { combined.getJSONObject(3).getJSONArray("bounds").getInt(it) })
        // The clearer cropped decimal never overwrites the original quote source.
        assertFalse(texts(combined).contains("10995.00"))
        assertEquals("1099500", rows.getJSONObject(2).getString("text"))
    }

    @Test fun cropDoesNotNormalizeMisreadLettersOrDetailsWords() {
        for ((index, label) in listOf(0 to "C全选", 2 to "共减1504.00|明组^", 2 to "明细^", 2 to "查看明细立即领取")) {
            val crop = refined(); crop.getJSONObject(index).put("text", label)
            assertNull(label, CartOfferEntry.find(merge(crop = crop), width, height, jd))
        }
        assertNotNull(CartOfferEntry.find(merge(), width, height, jd))
    }

    @Test fun ambiguousUncountedUnsafeAndWrongPlatformCheckoutCannotStartCrop() {
        for (label in listOf("去结算(0)", "去结算()", "去结算", "无法结算(1)")) {
            val rows = original(); rows.getJSONObject(4).put("text", label)
            assertNull(label, CartOfferEntry.footerCrop(rows, width, height, jd).crop)
        }
        val duplicate = original(); duplicate.put(JSONObject(duplicate.getJSONObject(4).toString()))
        assertEquals("checkout_not_unique", CartOfferEntry.footerCrop(duplicate, width, height, jd).reason)
        assertNull(CartOfferEntry.footerCrop(original(), width, height, "other.app").crop)
        for (box in listOf(listOf(500,2614,1180,2660), listOf(992,2614,1180,2750), listOf(992,1900,1180,1950))) {
            val rows = original(); rows.getJSONObject(4).put("bounds", JSONArray(box))
            assertNull(box.toString(), CartOfferEntry.footerCrop(rows, width, height, jd).crop)
        }
        val protected = original().put(JSONObject().put("text", "请先登录")) // Outside/invalid box is still protected.
        assertEquals("protected_text", CartOfferEntry.footerCrop(protected, width, height, jd).reason)
    }

    @Test fun refinedRowsMustBeWhollyInsideTheCropAndCannotSupplyNewCheckoutOrAmounts() {
        val bad = JSONArray()
            .put(JSONObject().put("text", "全选").put("bounds", JSONArray(listOf(-1,528,372,598))))
            .put(JSONObject().put("text", "共减1504.00|明细^").put("bounds", JSONArray(listOf(1144,602,1881,664))))
            .put(JSONObject().put("text", "去结算(9)").put("bounds", JSONArray(listOf(20,20,100,60))))
            .put(JSONObject().put("text", "合计:¥123.45").put("bounds", JSONArray(listOf(20,80,200,120))))
        val combined = merge(crop = bad)
        assertEquals(listOf("〈购物车(20)示例收货点", "1099500", "去结算(1)"), texts(combined))
        assertNull(CartOfferEntry.find(combined, width, height, jd))
        val protected = refined().put(JSONObject().put("text", "安全验证").put("bounds", JSONArray(listOf(20,20,200,60))))
        assertEquals("protected_text", CartOfferEntry.inspect(merge(crop = protected), width, height, jd).reason)
    }

    @Test fun originalAndRefinedAmbiguityIsNotErasedByDeduplication() {
        val originalDuplicate = original().put(JSONObject(original().getJSONObject(2).toString()))
        val combined = merge(originalDuplicate)
        assertEquals(2, texts(combined).count { it == "1099500" })
        assertNull(CartOfferEntry.find(combined, width, height, jd))
        val refinedDuplicate = refined().put(JSONObject(refined().getJSONObject(2).toString()))
        assertEquals("details_not_unique", CartOfferEntry.inspect(merge(crop = refinedDuplicate), width, height, jd).reason)
    }

    @Test fun refinementDoesNotRelaxPixelOrButtonStability() {
        val proof = CartOfferEntry.find(merge(), width, height, jd)!!
        assertTrue(SkuImageGuard.sameButton(proof.button, proof.button.copy(left=proof.button.left+1), width, height))
        assertFalse(SkuImageGuard.sameButton(proof.button, proof.button.copy(left=proof.button.left+30), width, height))
        val unchanged = SkuImageGuard.compare(width, height, 2356, 2730, { _, _ -> 0xffffff }, { _, _ -> 0xffffff })
        assertTrue(unchanged.stable)
        val changed = SkuImageGuard.compare(width, height, 2356, 2730, { _, _ -> 0xffffff },
            { x, y -> if (x in 800..840 && y in 2600..2640) 0xff0000 else 0xffffff })
        assertFalse(changed.stable)
        assertTrue(changed.maxTileChanges > 2)
    }
}
