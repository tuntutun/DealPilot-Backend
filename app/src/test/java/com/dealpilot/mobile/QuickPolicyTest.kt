package com.dealpilot.mobile

import org.json.JSONObject
import org.junit.Assert.*
import org.junit.Test

class QuickPolicyTest {
    private val today = "2026-12-14"
    private val tomorrow = "2026-12-15"

    @Test fun totalOnlyMovesOncePerReceiptAndDay() {
        var persisted = ""
        val ledger = QuickLedger(JSONObject()) { persisted=it; true }
        assertTrue(ledger.begin("jd-shop",today))
        assertFalse(ledger.begin("jd-shop",today))
        ledger.finish("jd-shop",4)
        ledger.finish("jd-shop",4)
        val restored = QuickLedger(JSONObject(persisted)) { true }
        assertEquals(4L,restored.total)
        assertFalse(restored.begin("jd-shop",today))
        assertTrue(restored.begin("jd-shop",tomorrow))
        assertEquals(4L,restored.total)
        restored.finish("jd-shop",3)
        assertEquals(7L,restored.total)
    }

    @Test fun interruptionCannotReplayButFailureCanBeRetried() {
        var snapshot = ""
        val ledger = QuickLedger(JSONObject()) { snapshot=it; true }
        assertTrue(ledger.begin("mt-food",today))
        val restored = QuickLedger(JSONObject(snapshot)) { true }
        assertFalse(restored.begin("mt-food",today))
        restored.finish("mt-food",null,confirmedFailure=true)
        assertTrue(restored.begin("mt-food",today))
        restored.finish("mt-food",null)
        assertFalse(restored.begin("mt-food",today))
        assertEquals(0L,restored.total)
        assertFalse(QuickLedger(JSONObject()) { false }.begin("mt-food",today))
    }

    @Test fun groupedQueueHonorsInstalledScopeAndLocks() {
        val ledger = QuickLedger(JSONObject()) { true }
        assertEquals(16, QuickPolicy.ids.size)
        assertEquals(9, QuickPolicy.apps.size)
        ledger.select(setOf("jd-shop","tb-food","tb-shop","mt-food","pd-shop","unknown"))
        assertFalse("unknown" in ledger.selected)
        val available = listOf("jd-shop","tb-food","tb-shop","mt-food")
        assertEquals(listOf("jd-shop","tb-food","tb-shop"),QuickPolicy.queue(available,ledger.selected,setOf("mt-food")))
        ledger.select(emptySet())
        assertTrue(QuickPolicy.queue(available,ledger.selected,emptySet()).isEmpty())
    }

    @Test fun receiptIsNotInventoryOrAnUnrelatedNumber() {
        assertEquals(12,QuickPolicy.count("恭喜您，成功领取 12 张优惠券！"))
        assertEquals(1,QuickPolicy.count("领取成功：1张"))
        for (copy in listOf("还有2张可领取","已选7张","已领取0张","领券成功","满300减50","领取成功 88888 张","领取失败"))
            assertNull(QuickPolicy.count(copy))
        for (copy in listOf("开通会员","续费","分享后领取","支付","购买会员","验证码"))
            assertTrue(QuickPolicy.unsafe(setOf(copy)))
    }

    @Test fun onlyReviewedHostAndFreeLabelMayBeSent() {
        fun route(link: String, action: String = "一键领取") = JSONObject().put("url",link)
            .put("page","每日福利").put("action",action)
        val good="https://m.jd.com/promo"
        assertTrue(QuickPolicy.route("jd-shop",route(good)))
        assertFalse(QuickPolicy.route("jd-shop",route(good,"同意并开通")))
        assertFalse(QuickPolicy.route("tb-shop",route(good)))
        for (link in listOf("https://jd.com.example.com/a","https://user@jd.com/a","intent://jd.com/a","http://jd.com/a","https://jd.com:9443"))
            assertFalse(QuickPolicy.route("jd-shop",route(link)))
    }

    @Test fun onlyEcommerceQuotesCanRankAndRerunsAreIndependent() {
        val ledger = QuickLedger(JSONObject()) { true }
        val prices = JSONObject("""{"jd":{"minor":8900},"pd":{"minor":0},"tb":{"minor":8000},"mt":{"minor":10}}""")
        assertEquals(listOf("tb" to 8000L,"jd" to 8900L),QuickPolicy.ranks(prices))
        ledger.record("1","同款",prices)
        prices.put("pd",JSONObject().put("minor",7900))
        ledger.record("1","同款",prices)
        ledger.record("2","同款",JSONObject())
        assertEquals(2,ledger.history.length())
        assertEquals(3,QuickPolicy.ranks(ledger.history.getJSONObject(1).getJSONObject("prices")).size)
        assertTrue(QuickPolicy.ranks(ledger.history.getJSONObject(0).getJSONObject("prices")).isEmpty())
    }
}
