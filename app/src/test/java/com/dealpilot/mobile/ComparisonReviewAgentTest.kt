package com.dealpilot.mobile

import org.json.JSONArray
import org.json.JSONObject
import org.junit.Assert.*
import org.junit.Test

class ComparisonReviewAgentTest {
    private val review = ComparisonReviewAgent
    private val original = CartTarget("甲店","R7",listOf("黑","43"),1)
    private val other = CartTarget("乙店","星河 R7",listOf("EU43","曜石黑"),1)
    private val now = 100_000L

    private fun item(row: CartTarget) = JSONObject()
        .put("item",row.item).put("shop",row.shop).put("unit","双")
        .put("qty",row.qty).put("origin","selected").put("specs",JSONArray(row.specs))

    private fun mapping(a: String,b: String) = JSONObject()
        .put("source",a).put("target",b).put("evidence","选中框").put("verdict","equal")

    private fun sample(from: Store = Store.JD, to: Store = Store.TB) =
        CompareRun(from,to,CompareClock { 0 },emptyList(),0,true).apply {
            selection = item(original).put("name","跑鞋").put("modelKnown",true)
            panel = item(other).put("match","same").put("equivalent",true)
                .put("identity","same").put("dimensions",JSONArray()
                    .put(mapping("黑","曜石黑")).put(mapping("43","EU43")))
            first = Quote(original,49900,now-100)
            second = Quote(other,46900,now)
        }

    private fun reject(r: CompareRun, at: Long = now) {
        assertFalse(review.exact(r,at))
        assertFalse(review.headline(r,at).contains("便宜"))
        assertFalse(review.result(r,"核对完成",at).contains("便宜"))
    }

    @Test fun secondOpinionCanOnlyDowngradeAndNeverCrossTasks() {
        val r=sample()
        fun reply(run:CompareRun,value:String)=run.token().put("calls",1).put("ok",true).put("verdict",value)
        assertFalse(r.acceptReview(reply(sample(),"SPEC")))
        assertFalse(r.acceptReview(reply(r,"SPEC").put("revision",1)))
        assertFalse(r.acceptReview(reply(r,"BUY")))
        assertTrue(r.exact(now))
        assertTrue(r.acceptReview(reply(r,"SPEC")))
        assertFalse(r.acceptReview(reply(r,"CONSISTENT")))
        reject(r)
        assertTrue(r.result("完成",now).contains("规格或包装"))
        val mismatch=sample()
        mismatch.panel!!.put("match","near")
        assertTrue(mismatch.acceptReview(reply(mismatch,"CONSISTENT")))
        reject(mismatch)
    }

    @Test fun acceptsVerifiedAliasesInBothDirectionsWithoutChangingTheRun() {
        for ((a,b) in listOf(Store.TB to Store.JD, Store.JD to Store.TB, Store.TM to Store.JD)) {
            val r = sample(a,b)
            r.reference = "sensitive frame"
            val before = r.record("done",now=now).toString()
            assertTrue(review.exact(r,now))
            val result = review.result(r,"核对完成",now)
            assertTrue(result.contains(b.title+" 1双 便宜30 元"))
            assertFalse(result.contains(r.reference))
            assertEquals(before,r.record("done",now=now).toString())
            assertEquals(0,r.calls)
        }
    }

    @Test fun staleFutureMissingAndNonpositiveTotalsNeverShowSavings() {
        val r = sample()
        r.panel!!.put("reason","目标平台便宜30元")
        assertTrue(review.exact(r,now+599_899))
        reject(r,now+599_900)
        reject(r,now-1)
        r.second = null
        reject(r)
        assertTrue(review.result(r,"核对完成",now).contains("京东 ¥499"))
        r.second = Quote(other,0,now)
        reject(r)
        assertFalse(review.result(r,"核对完成",now).contains("淘宝 ¥0"))
    }

    @Test fun rejectUnboundQuotesUnconfirmedSelectionsAndConflictingAmounts() {
        reject(sample().apply { first = first!!.copy(target=original.copy(item="R8")) })
        reject(sample().apply { second = second!!.copy(target=other.copy(specs=listOf("EU43","白色"))) })
        reject(sample().apply { panel!!.put("qty",2) })
        reject(sample().apply { panel!!.put("unit","盒") })
        reject(sample().apply { panel!!.put("origin","unknown") })
        reject(sample().apply { selection!!.put("origin","default") })
        reject(sample().apply { selection!!.put("needsEvidence",true) })
        reject(sample().apply { interrupted=true })
        reject(sample().apply {
            val wrongSize = other.copy(specs=listOf("EU42","曜石黑"))
            second = second!!.copy(target=wrongSize)
            panel!!.put("specs",JSONArray(wrongSize.specs))
                .put("dimensions",JSONArray().put(mapping("黑","曜石黑")).put(mapping("43","EU42")))
        })
    }

    @Test fun sameFlagCannotOverrideAnIncompleteOrContradictoryMapping() {
        reject(sample().apply { panel!!.put("identity","unknown") })
        reject(sample().apply { panel!!.remove("dimensions") })
        reject(sample().apply { panel!!.getJSONArray("dimensions").getJSONObject(0).put("evidence","") })
        reject(sample().apply { panel!!.getJSONArray("dimensions").getJSONObject(0).put("source","43") })
        reject(sample().apply { panel!!.getJSONArray("dimensions").getJSONObject(1).put("verdict","conflict") })
        reject(sample().apply { panel!!.getJSONArray("dimensions").getJSONObject(1).put("target","EU41") })
    }
}
