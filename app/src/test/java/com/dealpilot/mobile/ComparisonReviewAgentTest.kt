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
        assertNull(CompareSavings.from(r,at))
        assertFalse(review.headline(r,at).contains("便宜"))
        assertFalse(review.result(r,"核对完成",at).contains("便宜"))
    }

    @Test fun receiptHighlightsOnlyAnExistingVerifiedSaving() {
        for ((a,b) in listOf(Store.TB to Store.JD, Store.JD to Store.TB, Store.TM to Store.JD)) {
            val run=sample(a,b)
            assertEquals(CompareSavings(b,"¥30"),CompareSavings.from(run,now))
            run.second=Quote(other,49900,now)
            assertNull(CompareSavings.from(run,now))
            run.second=Quote(other,49901,now)
            assertEquals(a.title+"便宜 ¥0.01",CompareSavings.from(run,now)?.headline)
            assertNull(CompareSavings.from(run,now+600000))
            run.first=null
            assertNull(CompareSavings.from(run,now))
        }
    }

    @Test fun compactReceiptKeepsStoreAndCommandTogetherAndNeverGuessesASaving() {
        for ((a,b) in listOf(Store.TB to Store.JD,Store.JD to Store.TB,Store.TM to Store.JD)) {
            val run=sample(a,b)
            fun receipt(at:Long=now)=CompareReceipt.from(run,at,"停止比价")
            val verified=receipt()
            assertEquals("跑鞋 · 黑 43 · 1双",verified.item)
            assertEquals("target",verified.prices.first().command)
            assertEquals(b,verified.prices.first().store)
            assertEquals(b.title+"便宜 ¥30",verified.headline)
            assertNull(receipt(now+600000).saving)
            assertNull(CompareReceipt.from(run,now,"已结束",stopped=true).saving)
            run.second=Quote(other,49900,now)
            assertEquals("两边同价",receipt().headline)
            run.second=Quote(other,679990,now)
            assertEquals(a,receipt().saving?.store)
            assertEquals("source",receipt().prices.first().command)
            assertEquals("¥6,799.9",receipt().prices.last().amount)
            run.panel!!.put("match","near")
            assertTrue(receipt().showVariants)
            assertNull(receipt().saving)
            run.second=null
            assertEquals(b.title+"合计未核实",receipt().headline)
            assertEquals("未核实",receipt().prices.last().amount)
            assertNull(receipt().saving)
            assertTrue(receipt().details.contains("停止比价"))
        }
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

    @Test fun verifiedStyleWithoutAModelNumberStillNeedsCompleteTargetEvidence() {
        for ((from,to) in listOf(Store.TB to Store.JD,Store.JD to Store.TB)) {
            val r=sample(from,to)
            val source=r.selection!!.put("modelKnown",false).put("reason","同系列加绒款，已选黑色43码")
            assertFalse(source.hasSourceIdentity())
            reject(r)
            source.put("styleConfirmed","true")
            assertFalse(source.hasSourceIdentity())
            source.put("styleConfirmed",true)
            assertTrue(source.hasSourceIdentity())
            assertFalse(source.getBoolean("modelKnown"))
            assertFalse(r.itemText.contains("不自动加购"))
            reject(r) // the target still lacks identity evidence
            r.panel!!.put("evidence","同系列加绒款")
            assertTrue(r.exact(now))
            r.panel!!.remove("dimensions")
            r.panel!!.remove("identity")
            reject(r)
            source.put("needsEvidence",true)
            assertFalse(source.hasSourceIdentity())
            source.remove("needsEvidence")
            source.put("reason","")
            assertFalse(source.hasSourceIdentity())
        }
    }

    @Test fun imageMatchBindsTheModelsMappingInsteadOfComparingUnqualifiedNumbers() {
        val r=sample()
        r.replay=CartReplay("near",true,object:ReplayJournal {
            override fun store(operation:String,site:Store,kind:String):Boolean=error("unexpected write")
            override fun clear(operation:String)=error("unexpected write")
        })
        r.capabilities(r.token().put("toolPlan",1).put("cartVision",1).put("skuVision",1)
            .put("detailPicker",1).put("visualPicker",1).put("pickerReadBudget",SCAN_READ_BUDGET)
            .put("panelScan",1).put("cartFlow",1).put("imageMatch",1).put("pickerReads",0).put("calls",0))
        assertTrue(r.imageMatch)
        r.replay=CartReplay("same",true,requireNotNull(r.replay).journal)
        r.candidate=JSONObject().put("match","same").put("needsEvidence",true)
        assertFalse(r.allowPlainPicker)
        r.candidate!!.put("needsEvidence",false)
        assertTrue(r.allowPlainPicker)
        val target=other.copy(specs=listOf("EU42.5","曜石黑","常规版"))
        r.second=r.second!!.copy(target=target)
        r.panel!!.put("specs",JSONArray(target.specs))
            .put("dimensions",JSONArray().put(mapping("黑","曜石黑 ＋ 常规版"))
                .put(mapping("43","EU42.5").put("evidence","两侧尺码表均标明脚长 270 mm，品牌标码体系不同")))
        assertTrue(review.exact(r,now))
        r.panel!!.getJSONArray("dimensions").getJSONObject(1).put("verdict","different")
        r.panel!!.put("match","near").put("equivalent",false)
        reject(r)
        val note="京东 43 · 淘宝 EU42.5"
        assertTrue(CompareReceipt.from(r,now,"完成").details.contains(note))
        assertTrue(r.record("done",now=now).getString("detail").contains(note))
        r.panel!!.getJSONArray("dimensions").getJSONObject(1).put("verdict","equal")
        r.panel!!.put("match","same").put("equivalent",true).put("specGap","来源未提供鞋宽")
        reject(r)
    }

    @Test fun pickerAllowanceIsNegotiatedBoundedAndDoesNotDuplicateAfterResume() {
        val r=sample()
        r.replay=CartReplay("near",true,object:ReplayJournal {
            override fun store(operation:String,site:Store,kind:String):Boolean=error("unexpected write")
            override fun clear(operation:String)=error("unexpected write")
        })
        val reply=r.token().put("toolPlan",1).put("cartVision",1).put("skuVision",1)
            .put("detailPicker",1).put("visualPicker",1).put("calls",0)
        r.capabilities(reply)
        r.calls=10
        r.recordPickerRead(reply)
        assertEquals(11,r.callLimit)
        assertTrue(r.canReadPicker)
        r.calls=11
        assertFalse(r.canReadPicker)
        r.capabilities(reply.put("pickerReadBudget",4).put("pickerReads",0))
        r.calls=8
        for (i in 1..4) {
            assertTrue(r.canReadPicker)
            r.calls++
            val receipt=reply.put("calls",r.calls).put("pickerReads",i)
            r.recordPickerRead(receipt)
            r.alignPlatformTurns(receipt)
            assertEquals(11+i,r.callLimit)
        }
        assertFalse(r.canReadPicker) // three remaining calls for panel, audit and cart
        r.recordPickerRead(reply)
        assertEquals(15,r.callLimit)
        try {
            r.alignPlatformTurns(reply.put("pickerReads",5))
            fail("unbounded picker progress")
        } catch (_:CompareHold) {}
        assertEquals(15,r.callLimit)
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
