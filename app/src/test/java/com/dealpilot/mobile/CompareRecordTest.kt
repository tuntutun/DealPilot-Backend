package com.dealpilot.mobile

import org.json.JSONArray
import org.json.JSONObject
import org.junit.Assert.*
import org.junit.Test

class CompareRecordTest {
    private val id="a".repeat(32)
    private fun run() = CompareRun(Store.TB,Store.JD,CompareClock { 0 },emptyList(),0,true,id,1000)
    private fun selection()=JSONObject().put("origin","selected").put("modelKnown",true)
        .put("name","手机").put("item","A1").put("unit","台").put("qty",1)
        .put("specs",JSONArray(listOf("白色","512GB")))
    private val product=CartTarget("某旗舰店","A1",listOf("白色","512GB"),1)

    @Test fun savingOnlyHighlightsCompletedComparableCartTotals() {
        val row=selection().put("status","done").put("exact",true)
            .put("first",JSONObject().put("cents",10000).put("qty",1))
            .put("second",JSONObject().put("cents",9200).put("qty",1))
        assertEquals(800L,row.verifiedSaving())
        val style=JSONObject(row.toString()).put("modelKnown",false).put("styleConfirmed",true)
        assertEquals(800L,style.verifiedSaving())
        assertNull(style.put("exact",false).verifiedSaving())
        for ((key,value) in listOf("status" to "partial","qty" to 2,"modelKnown" to false,"exact" to false)) {
            assertNull(JSONObject(row.toString()).put(key,value).verifiedSaving())
        }
        row.getJSONObject("second").put("cents",10000)
        assertNull(row.verifiedSaving())
        row.getJSONObject("second").put("cents",0)
        assertNull(row.verifiedSaving())
        row.remove("first")
        assertNull(row.verifiedSaving())
    }

    @Test fun oneTaobaoEntryKeepsBothClientPackagesAndOnlyTwoComparisonDirections() {
        for (site in listOf(Store.TB,Store.TM)) {
            assertEquals("淘宝",site.title)
            assertEquals(Store.TB,site.entry { true })
            assertEquals(Store.TM,site.entry { it==Store.TM })
            assertNull(site.entry { it==Store.JD })
            assertEquals(Store.JD,site.other { true })
        }
        assertEquals(Store.TB,Store.JD.other { true })
        assertEquals(Store.TM,Store.JD.other { it==Store.TM })
        assertNotEquals(Store.TM.pkg,Store.TB.pkg)
        assertEquals(Store.TM,storeOf("tm"))
    }

    @Test fun migrateRealAttemptsWithoutMakingUpAResult() {
        fun entry(step:String,event:String,site:String="tb")=JSONObject()
            .put("site",site).put("task",id).put("ts",1000L).put("step",step).put("event",event).toString()
        val first=entry("START","start cartReplay add=off check=false")
        repeat(4) {
            assertNull(legacyComparison(id,sequenceOf(first,entry("START","request  busy "),entry("START","end 已有任务在运行"))))
        }
        val paused=entry("CART_SOURCE","pause 请移开遮挡")
        val original=legacyComparison(id,(listOf(first)+List(8) { paused }).asSequence())!!
        assertEquals(8,original.getJSONArray("events").length())
        assertEquals("interrupted",original.getString("status"))
        assertFalse(original.has("first"))
        val partial=legacyComparison(id,sequenceOf(first,"{",entry("CART_SOURCE_TOTAL","quote tb 699900 qty=1"),
            entry("SEARCH","end 未核到另一边价格","jd")))!!
        assertEquals(699900L,partial.savedQuote("first")!!.cents)
        assertEquals("partial",partial.getString("status"))
        assertTrue(partial.getBoolean("legacy"))
        assertFalse(partial.getBoolean("exact"))
        assertNull(partial.savedQuote("second"))
        assertEquals(0,partial.specs().size)
    }

    @Test fun instantStopAndColdRecoveryDoNotTransferAuthorityOrImages() {
        val r=run()
        r.reference="private image"
        r.selection=selection()
        r.first=Quote(product,699900,1100)
        r.calls=3
        r.revision=4
        r.rowStamp="shop|a1|512gb"
        r.step=CompareStep.PANEL
        r.event("progress","核对第 1 件")
        r.event("progress","核对第 1 件")
        val row=r.record("paused","手动暂停",1200)
        assertFalse("private image" in row.toString())
        assertEquals(1,row.getJSONArray("events").length())
        assertEquals(2,row.getInt("step"))
        val status=JSONObject().put("task",id).put("source","tb").put("target","jd").put("mode","cartReplay")
            .put("revision",6).put("calls",4).put("written",true).put("checkpoint",r.checkpoint())
        val restored=restoreComparison(row,status,CompareClock { 0 })!!
        assertEquals(r.id,restored.id)
        assertNotEquals(r.instance,restored.instance)
        assertNull(restored.replay)
        assertTrue(restored.interrupted && restored.written)
        assertEquals(6,restored.revision)
        assertEquals(4,restored.calls)
        assertEquals(r.first,restored.first)
        assertEquals("stopped",restored.finalState(true))
        assertEquals("partial",restored.finalState(false))
        assertTrue(restored.checkpoint().getLong("seq")>r.seq)
        assertFalse(sameSelection(row,selection().put("rowStamp","shop|a1|256gb")))
        assertFalse(sameSelection(row,selection().put("rowStamp",r.rowStamp).put("qty",2)))
        assertFalse(sameSelection(row,selection().put("rowStamp",r.rowStamp).put("specs",JSONArray(listOf("黑色","512GB")))))
        assertTrue(sameSelection(row,selection().put("rowStamp",r.rowStamp)))
        assertEquals(3,restoreComparison(row,status.put("revision",3),CompareClock { 0 })!!.revision)
        assertNull(restoreComparison(row,JSONObject().put("task",""),CompareClock { 0 }))
    }

    private fun remote(checkpoint:JSONObject) = JSONObject().put("task",id).put("source","tb")
        .put("target","jd").put("checkpoint",checkpoint)

    @Test fun aDispatchedOrBlockedCandidateCannotBeReplayedAfterRestart() {
        for (action in listOf(ReadAction.DETAIL,ReadAction.PANEL,null)) {
            val r=run()
            r.step=CompareStep.NEXT
            r.candidate=JSONObject().put("id",6)
            assertFalse(r.dispatchedVisitPending())
            if (action==null) r.visit.block() else r.visit.accepted(action)
            if (action==ReadAction.PANEL) r.step=CompareStep.PANEL
            val saved=r.record("running")
            val status=remote(r.checkpoint())
            for (restored in listOf(
                restoreComparison(saved,null,CompareClock { 0 })!!,
                restoreComparison(null,status,CompareClock { 0 })!!
            )) {
                assertTrue(restored.interrupted && restored.visit.blocked)
                assertTrue(restored.dispatchedVisitPending())
                assertNull(restored.candidate)
                assertTrue(restored.pause.contains("结束"))
                val again=restoreComparison(restored.record("interrupted"),null,CompareClock { 0 })!!
                assertTrue(again.dispatchedVisitPending())
            }
            assertFalse(r.record("stopped").getBoolean("visitPending"))
            r.skip("已跳过")
            assertFalse(r.dispatchedVisitPending())
            val afterSkip=restoreComparison(r.record("running"),status,CompareClock { 0 })!!
            assertFalse(afterSkip.dispatchedVisitPending())
        }
    }

    @Test fun preferLatestExplicitVisitReceiptAndNeverOverrideCartVerification() {
        val r=run()
        r.step=CompareStep.NEXT
        r.candidate=JSONObject().put("id",6)
        val before=r.record("running")
        r.visit.accepted(ReadAction.DETAIL)
        val status=remote(r.checkpoint())
        assertTrue(restoreComparison(before,status,CompareClock { 0 })!!.dispatchedVisitPending())
        val saved=r.record("paused")
        val oldServer=remote(JSONObject().put("seq",99).put("candidate",6).put("step","NEXT"))
        assertTrue(restoreComparison(saved,oldServer,CompareClock { 0 })!!.dispatchedVisitPending())
        assertFalse(restoreComparison(null,oldServer,CompareClock { 0 })!!.dispatchedVisitPending())
        val written=restoreComparison(saved,status.put("written",true),CompareClock { 0 })!!
        assertTrue(written.written && written.pause.contains("购物车"))
        assertFalse(written.dispatchedVisitPending())
        assertFalse(written.visit.blocked)
        r.step=CompareStep.INVENTORY
        assertFalse(r.dispatchedVisitPending())
        assertFalse(restoreComparison(saved,remote(r.checkpoint()),CompareClock { 0 })!!.dispatchedVisitPending())
    }

    @Test fun onlyFreshMatchingVerifiedTotalsCanShowSavings() {
        val r=run()
        r.selection=selection()
        r.panel=selection().put("match","same").put("equivalent",true)
        r.first=Quote(product,699900,1100)
        assertFalse(r.exact(1200))
        r.second=Quote(product,689900,1200)
        assertTrue(r.exact(1300))
        assertTrue(r.headline(1300).contains("便宜100"))
        assertFalse(r.exact(601100))
        assertFalse(r.headline(601100).contains("便宜"))
        r.panel!!.put("needsEvidence",true)
        assertFalse(r.exact(1300))
        r.panel!!.put("needsEvidence",false)
        r.second=Quote(product.copy(qty=2),680000,1200)
        assertFalse(r.exact(1300))
        r.second=Quote(product.copy(specs=listOf("12+256GB")),680000,1200)
        assertFalse(r.exact(1300))
        assertTrue(CompareResult.conflicts(listOf("12GB + 512GB"),listOf("256GB")))
        assertFalse(CompareResult.conflicts(listOf("500ml"),listOf("0.5L")))
        assertFalse(CompareResult.conflicts(listOf("12GB"),listOf("256GB")))
    }

    @Test fun resumedBudgetCannotBeResetByAnOlderHeartbeat() {
        var elapsed=0L
        val clock=CompareClock { elapsed }
        clock.align(JSONObject().put("remainingMs",27000L).put("sideMs",5000L))
        elapsed+=2000
        clock.align(JSONObject().put("remainingMs",180000L).put("sideMs",45000L))
        assertEquals(3000L,clock.remaining)
        clock.switch()
        clock.align(JSONObject().put("sideMs",12000L))
        assertEquals(12000L,clock.remaining)
        clock.pause()
        elapsed+=6000
        clock.resume()
        elapsed+=1000
        assertEquals(11000L,clock.remaining)
    }

    @Test fun distinguishBusyCausesAndRateLimit() {
        val reasons=listOf("chat","queued","offline","pending","paused").map { owner ->
            rejectionMessage(JSONObject().put("error","busy").put("owner",owner).put("ownerTask",id)) }
        assertEquals(5,reasons.distinct().size)
        assertTrue(reasons.last().contains(id.take(8)))
        assertTrue(rejectionMessage(JSONObject().put("error","limit").put("retryAfterMs",60001)).contains("2 分钟"))
    }
}
