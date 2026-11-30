package com.dealpilot.mobile

import org.json.JSONArray
import org.json.JSONObject
import org.junit.Assert.*
import org.junit.Test

/** Current JD OCR replay; does not run OCR, click, or verify monetary amounts. */
class CartOfferCurrency087Test {
    private val jd = "com.jingdong.app.mall"
    private val width = 1280
    private val height = 2772
    private fun cases(): List<JSONObject> {
        val json = javaClass.classLoader!!.getResourceAsStream("jd-footer-currency-087.json")!!
            .bufferedReader().use { JSONObject(it.readText()) }.getJSONArray("cases")
        return (0 until json.length()).map { json.getJSONObject(it) }
    }
    private fun texts(rows: JSONArray) = (0 until rows.length()).map { rows.getJSONObject(it).getString("text") }
    private fun merge(case: JSONObject, original: JSONArray = case.getJSONArray("navigation_records")): JSONArray {
        val crop = CartOfferEntry.footerCrop(original, width, height, jd).crop!!
        val mapped = case.getJSONArray("navigation_refined_controls")
        val local = JSONArray()
        for (i in 0 until mapped.length()) {
            val row = JSONObject(mapped.getJSONObject(i).toString())
            val b = row.getJSONArray("bounds")
            row.put("bounds", JSONArray((0..3).map { (b.getInt(it) - crop.bounds[it % 2]) * crop.scale }))
            local.put(row)
        }
        // A clearer crop amount must not replace the original evidence/landmark.
        local.put(JSONObject("""{"text":"¥6998.00","bounds":[1344,436,1806,552]}"""))
        return CartOfferEntry.mergeFooter(original, local, crop, width, height)
    }

    @Test fun bothActualCapturesPreserveTheirAmountAndFindOnlyReadonlyDetails() {
        for ((index, case) in cases().withIndex()) {
            val raw = case.getJSONArray("navigation_records")
            assertEquals(index == 0, CartOfferEntry.find(raw, width, height, jd) != null)
            val combined = merge(case)
            val amount = if (index == 0) "y6998.00" else "y6998.o0"
            assertEquals(1, texts(combined).count { it == amount })
            assertFalse(texts(combined).contains("¥6998.00"))
            val proof = CartOfferEntry.find(combined, width, height, jd)!!
            assertEquals("明细", proof.button.label)
            assertEquals(listOf(992, 2614, 1180, 2660), proof.checkout)
            assertTrue(proof.button.right < proof.checkout[0] - width * .04)
        }
    }

    @Test fun amountAmbiguityWrongLocationAndMissingAnchorsRemainBlocked() {
        for (mutation in listOf("duplicate", "item_price", "missing", "unknown_prefix")) {
            val case = cases()[0]; val rows = case.getJSONArray("navigation_records")
            val index = (0 until rows.length()).single { rows.getJSONObject(it).getString("text") == "y6998.00" }
            val amount = rows.getJSONObject(index)
            when (mutation) {
                "duplicate" -> rows.put(JSONObject(amount.toString()))
                "item_price" -> amount.put("bounds", JSONArray(listOf(522, 1114, 887, 1167)))
                "missing" -> rows.remove(index)
                "unknown_prefix" -> amount.put("text", "z6998.00")
            }
            assertNull(mutation, CartOfferEntry.find(merge(case, rows), width, height, jd))
        }
        assertNull(CartOfferEntry.find(merge(cases()[0]), width, height, "com.taobao.taobao"))
    }

    @Test fun exactDetailsAndCheckoutExclusionAreStillRequired() {
        for (text in listOf("共减滅¥500.00|明组へ", "共减滅¥500.00|领取", "明细",
                "共减滅¥500.00|明细立即结算", "共减滅¥500.00|明细领取")) {
            val case = cases()[1]
            case.getJSONArray("navigation_refined_controls").getJSONObject(1).put("text", text)
            assertNull(text, CartOfferEntry.find(merge(case), width, height, jd))
        }
        val combined = merge(cases()[1])
        val index = (0 until combined.length()).single { combined.getJSONObject(it).getString("text").startsWith("共减") }
        combined.getJSONObject(index).put("bounds", JSONArray(listOf(950, 2656, 1180, 2689)))
        assertNull(CartOfferEntry.find(combined, width, height, jd))
    }
}
