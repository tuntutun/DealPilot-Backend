package com.dealpilot.mobile

import org.json.JSONObject
import org.junit.Assert.*
import org.junit.Test
import kotlinx.coroutines.runBlocking

class CandidateLandingTest {
    private fun landing(site:Store=Store.JD,op:ReadAction=ReadAction.DETAIL):CompareRun {
        val r=CompareRun(if (site==Store.JD) Store.TB else Store.JD,site,CompareClock { 0L },emptyList(),0,true)
        r.clock.switch()
        r.step=CompareStep.NEXT
        r.candidate=JSONObject().put("id",2)
        r.visit.uptime={ 1000L }
        r.visit.accepted(ReadAction.DETAIL,site,3768,r.revision)
        if (op==ReadAction.PANEL) r.visit.accepted(op,site,3782,r.revision)
        return r
    }
    private fun CompareRun.scroll(window:Int=3768,site:Store?=target,dx:Int=0,dy:Int=0,
                                  at:Long=1573,now:Long=at,stop:ComparePlatformStop?=null)=
        passiveCandidateRefresh(site,window,dx,dy,at,now,stop)

    private fun visibleCandidate()=confirmed().apply {
        replay=CartReplay("near",true,object:ReplayJournal {
            override fun store(operation:String,site:Store,kind:String):Boolean=error("unexpected write")
            override fun clear(operation:String)=error("unexpected receipt")
        })
        capabilities(JSONObject().put("toolPlan",1).put("cartVision",1).put("skuVision",1)
            .put("detailPicker",1).put("visualPicker",1).put("panelScan",1)
            .put("cartFlow",1).put("imageMatch",1).put("visionPicker",1).put("tapReview",1)
            .put("pickerReadBudget",SCAN_READ_BUDGET).put("pickerReads",0).put("calls",0))
    }

    @Test fun aForegroundZeroCanOnlyFinishTheNewJdProductRead() {
        fun opening()=visibleCandidate().apply { visit.accepted(ReadAction.DETAIL,Store.JD,10179,revision) }
        fun CompareRun.refresh(front:Boolean=true,dy:Int=0,at:Long=1597)=
            passiveCandidateRefresh(Store.JD,1,0,dy,at,at+106,null,allowShift=true,foreground={ front })
        assertFalse(opening().refresh(front=false))
        assertFalse(opening().refresh(at=1901))
        assertFalse(opening().refresh(dy=1))
        assertFalse(opening().apply { revision++ }.refresh())
        assertFalse(opening().apply { visit.destination(Store.JD,1,"VideoLiveRoomActivity",1300) }.refresh())
        val detail=screen(Store.JD,2,node("加入购物车",230,1740))
        val arrived=opening()
        assertTrue(arrived.refresh())
        arrived.visit.verifyLanding(detail)
        arrived.visit.readingDetail(detail)
        for (p in listOf(screen(Store.JD,3),sampleCart(Store.JD,4),screen(Store.TB,5),
                ComparePage(JSONObject(detail.state.toString()).put("windowId",2),6))) {
            val r=opening()
            assertTrue(r.refresh())
            try { r.visit.verifyLanding(p); fail("wrong detail") }
            catch (e:CompareHold) { assertEquals("candidate_window_changed",e.observation) }
        }
    }

    private fun optionPage(n:Long)=screen(Store.JD,n,node("尺码",50,790),node("加入购物车",230,1740,340))
    private fun snapshot(page:ComparePage,phase:Int=0)=
        VisualPicker.visionFrame(page,emptyList(),byteArrayOf(phase.toByte())) { x,y ->
            if ((x/18+y/18+phase)%2==0) 0x222222 else 0xeeeeee
        }
    private fun selecting()=visibleCandidate().apply {
        visit.accepted(ReadAction.PANEL,Store.JD,1,revision)
        visit.cancelLanding()
        // A fresh option can be dispatched after the original panel's revision has changed.
        revision+=2
        visit.picker=PickerSession(optionPage(1),1,mutableListOf()).apply {
            beforeTap=snapshot(optionPage(96))
            previousTap="尺码42"
            retryableTap=true
        }
    }
    @Test fun postTapLayoutMayRecheckOnceButNeverAcknowledgesOrReplaysTheTap() {
        for (dy in listOf(-201,-202)) {
            val r=selecting()
            val ack=OptionTap(1,96,2,r.revision,1000)
            assertTrue(ack.reflow(r,1,0,dy,1131,1234))
            assertFalse(ack.reflow(r,1,0,dy,1142,1245))
            assertEquals("尺码42",r.visit.picker?.previousTap)
            assertFalse(r.written)
        }
        fun rejects(window:Int=1,dx:Int=0,dy:Int=-201,at:Long=1131,now:Long=1234,change:CompareRun.()->Unit={}) {
            val r=selecting()
            val ack=OptionTap(1,96,2,r.revision,1000)
            r.visit.optionTap=ack
            r.change()
            assertFalse(ack.reflow(r,window,dx,dy,at,now))
        }
        rejects(window=2)
        rejects(dx=3)
        rejects(dy=201)
        rejects(dy=-600)
        rejects(at=999)
        rejects(at=1450,now=1460)
        rejects(now=1401)
        rejects { visit.destination(Store.JD,3,"SkuDialog",1100) }
        rejects { visit.picker!!.retryableTap=false }
        rejects { visit.picker!!.beforeTap=null }
        rejects { visit.picker!!.previousTap="" }
        rejects { pause="用户接管" }
        rejects { written=true }
        rejects { replay!!.pending="add" }
        rejects { replay!!.locked=true }
        rejects { interrupted=true }
        rejects { candidate=JSONObject().put("id",3) }
        rejects { revision++ }
        rejects { visit.block() }
    }

    @Test fun layoutRequiresTwoStablePostTapFramesBeforeModelReview()=runBlocking {
        for (change in listOf(false,true)) {
            val run=selecting()
            var reads=0
            val phone=object:ComparePort {
                override fun page(store:Store)=optionPage(103)
                override suspend fun readPicker(site:Store,p:ComparePage)=snapshot(p,if (++reads==2 && change) 1 else 0)
                override suspend fun movePicker(site:Store,move:PickerMove):Boolean {
                    move.dispatched=true
                    return true
                }
                override suspend fun waitPage(store:Store,ready:(ComparePage)->Boolean):ComparePage=error("no wait")
                override suspend fun act(site:Store,old:ComparePage,op:ReadAction,n:JSONObject?,q:String):Boolean=error("no tap")
                override suspend fun back(site:Store)=error("no back")
                override suspend fun launch(store:Store)=error("no launch")
                override suspend fun product(site:Store,p:ComparePage):ProductRead=error("no upload")
                override suspend fun cards(site:Store,p:ComparePage,cards:List<Listing>):List<Candidate> =error("no search")
                override suspend fun readCart(site:Store,p:ComparePage,target:CartTarget):Observation=error("no price")
            }
            val device=ComparisonDevice(run,phone)
            val before=requireNotNull(run.visit.picker?.beforeTap)
            assertTrue(device.movePicker(Store.JD,PickerMove(before,null,touch=PickerTouch("尺码42",Box(450,525,558,569)))))
            assertTrue(requireNotNull(run.visit.optionTap).reflow(run,1,0,-201,1131,1234))
            try {
                val result=device.readPicker(Store.JD,optionPage(102))
                assertFalse(change)
                assertEquals(103L,requireNotNull(result).page.frame)
                assertNull(run.visit.optionTap)
            } catch (e:CompareHold) {
                assertTrue(change)
                assertEquals("panel_moving",e.observation)
            }
            assertEquals(2,reads)
            assertEquals("尺码42",run.visit.picker?.previousTap)
        }
    }

    @Test fun detailLayoutCanFinishDuringEntryReadOnlyInTheOriginalWindow() {
        fun CompareRun.layout(at:Long,dy:Int=0,w:Int=1)=
            passiveCandidateRefresh(Store.JD,w,0,dy,1000+at,1000+at,null,allowShift=true)
        val page=screen(Store.JD,2,node("加入购物车",230,1740))
        val late=visibleCandidate()
        assertTrue(late.layout(833))
        late.visit.readingDetail(page)
        assertTrue(late.layout(1853,1))
        late.visit.verifyLanding(page)
        val repeat=visibleCandidate()
        for ((at,dy) in listOf(798L to 0,975L to 0,1652L to 1,1884L to 0,2261L to 0))
            assertTrue(repeat.layout(at,dy))
        repeat.visit.verifyLanding(page)
        assertFalse(repeat.layout(2262,w=2))
        fun arrived()=visibleCandidate().apply { visit.readingDetail(page) }
        assertTrue(arrived().layout(2600,1))
        assertFalse(arrived().layout(3201))
        assertFalse(arrived().layout(2600,2))
        assertFalse(arrived().apply { written=true }.layout(1000))
        assertFalse(arrived().apply { revision++ }.layout(1000))
        assertFalse(arrived().apply { visit.cancelLanding() }.layout(1000))
    }

    @Test fun tinyLayoutShiftAfterJdDetailMustFinishTheSameRead() {
        fun CompareRun.shift(at:Long,dy:Int=1,window:Int=1) =
            passiveCandidateRefresh(Store.JD,window,0,dy,at,at,null,allowShift=true)
        // Arrival times relative to the dispatched tap in 36be09f63c and e431c8d06d.
        for ((first,tail) in listOf(773L to 1582L,714L to 2009L)) {
            val r=confirmed()
            assertTrue(r.scroll(1,at=1000+first))
            if (first==773L) assertTrue(r.scroll(1,at=1957))
            assertTrue(r.shift(1000+tail))
            r.visit.verifyLanding(screen(Store.JD,2,node("选规格",10,1400)))
            assertFalse(r.shift(1010+tail))
        }
        fun ready()=confirmed().also { assertTrue(it.scroll(1,at=1714)) }
        assertFalse(confirmed().shift(2500))
        assertFalse(ready().shift(2500,dy=3))
        assertFalse(ready().shift(3301))
        assertFalse(ready().shift(2500,window=2))
        assertFalse(ready().apply { revision++ }.shift(2500))
        assertFalse(ready().scroll(1,dy=1,at=2500))
        assertFalse(confirmed(op=ReadAction.PANEL).apply { scroll(1,at=1700) }.shift(2500))
    }

    @Test fun jdDetailRechecksTheSameWindowAfterTwoPixelsOrALateZeroCallback() {
        fun CompareRun.refresh(at:Long,dy:Int,window:Int=1) =
            passiveCandidateRefresh(Store.JD,window,0,dy,1000+at,1000+at,null,allowShift=true)
        val two=confirmed()
        assertTrue(two.refresh(874,0))
        assertTrue(two.refresh(1507,2))
        assertFalse(two.refresh(1530,1))
        fun shifted()=confirmed().also {
            assertTrue(it.refresh(671,0))
            assertTrue(it.refresh(1266,1))
        }
        val late=shifted()
        assertTrue(late.refresh(1500,0))
        late.visit.verifyLanding(screen(Store.JD,2,node("选规格",10,1400)))
        assertFalse(late.refresh(1520,0))
        assertFalse(shifted().refresh(1500,0,2))
        assertFalse(shifted().refresh(1917,0))
        // ee77dc64ac, candidate 2. One layout pixel then a zero-delta callback 480 ms later.
        val actual=confirmed()
        assertTrue(actual.refresh(422,0))
        assertTrue(actual.refresh(800,1))
        assertTrue(actual.refresh(1280,0))
        actual.visit.verifyLanding(screen(Store.JD,2,node("加入购物车",230,1740)))
        assertFalse(actual.refresh(1290,0))
    }

    @Test fun secondSettledLayoutDoesNotAbortThePendingJdDetail() {
        fun CompareRun.refresh(at:Long,dy:Int) =
            passiveCandidateRefresh(Store.JD,1,0,dy,1000+at,1000+at,null,allowShift=true)
        val r=confirmed()
        for ((at,dy) in listOf(681L to 0,781L to 0,1191L to 2,1413L to 0,2078L to 2))
            assertTrue(r.refresh(at,dy))
        r.visit.verifyLanding(screen(Store.JD,2,node("加入购物车",230,1740)))
        assertTrue(r.refresh(2130,0))
        assertFalse(r.refresh(2140,2))
    }

    @Test fun task95bcc6a5e6ZeroDeltaInTheNewJdDetailAt573ms() {
        // The DP trace recorded both windows and zero deltas. Android recorded
        // ProductDetailActivity separately. The event binding here is synthetic.
        val r=landing()
        assertFalse(landing().scroll(3782))
        r.visit.destination(Store.JD,3782,"com.jd.ProductDetailActivity",1320)
        assertTrue(r.scroll(3782))
        assertTrue(r.scroll(3782,at=1610))
        assertTrue(r.scroll(3782,at=1710))
        assertFalse(r.scroll(3782,at=1711))
        assertFalse(r.scroll(3768))
    }

    private fun confirmed(site:Store=Store.JD,op:ReadAction=ReadAction.DETAIL):CompareRun {
        val activity=when {
            op==ReadAction.PANEL -> "SkuDialog"
            site==Store.JD -> "ProductDetailActivity"
            site==Store.TB -> "DetailActivity"
            else -> "DetailCoreActivity"
        }
        return landing(site,op).also { it.visit.destination(site,1,activity,1320) }
    }

    @Test fun twoRefreshesAt664And970msMayFinishOnlyTheSamePendingPageRead() {
        for (site in Store.entries) for (op in listOf(ReadAction.DETAIL,ReadAction.PANEL)) {
            val r=confirmed(site,op)
            assertTrue(r.scroll(1,at=1664))
            assertTrue(r.scroll(1,at=1970))
            r.visit.verifyLanding(screen(site,2,node("尺码",50,790),node("加入购物车",240,1750,340)))
            r.visit.cancelLanding()
            assertFalse(r.scroll(1,at=1971))
        }
    }

    @Test fun firstPassiveLayoutAt917msCanFinishOnlyThePendingDetailRead() {
        for (site in listOf(Store.JD,Store.TB)) {
            fun CompareRun.layout(now:Long=1917L,window:Int=1)=
                passiveCandidateRefresh(site,window,0,0,now,now,null,allowShift=true)
            val r=confirmed(site)
            assertTrue(r.layout())
            r.visit.verifyLanding(screen(site,2,node("加入购物车",20,1750,300)))
            assertFalse(r.layout(2568))
            assertFalse(confirmed(site).layout(2501))
            assertFalse(confirmed(site).layout(window=2))
            assertFalse(landing(site).layout(window=3768))
            assertFalse(confirmed(site,ReadAction.PANEL).layout())
        }
    }

    @Test fun tailRequiresAnEarlierRefreshInTheConfirmedWindowAndNeverRenews() {
        val origin=landing()
        assertTrue(origin.scroll(at=1664))
        assertFalse(origin.scroll(at=1970))
        val before=landing()
        assertTrue(before.scroll(at=1573))
        before.visit.destination(Store.JD,1,"ProductDetailActivity",1640)
        assertFalse(before.scroll(1,at=1970))
        assertFalse(confirmed().scroll(1,at=1970))
        val r=confirmed()
        assertTrue(r.scroll(1,at=1664))
        assertTrue(r.scroll(1,at=1970))
        r.visit.destination(Store.JD,1,"ProductDetailActivity",1990)
        assertFalse(r.scroll(1,at=2315))
    }

    @Test fun tailRejectsConflictingOrDisorderedActivityChangesAndRealMovement() {
        for (site in Store.entries) {
            fun follows(change:CompareRun.()->Unit) {
                val r=confirmed(site)
                assertTrue(r.scroll(1,at=1664))
                r.change()
                assertFalse(r.scroll(1,at=1970))
            }
            follows { visit.destination(site,1,"VideoLiveRoomActivity",1800) }
            follows { visit.destination(site,1,"JDRiskHandleActivity",1800) }
            follows { visit.destination(site,-1,null,1800) }
            follows { visit.destination(site,1,if (site==Store.JD) "ProductDetailActivity" else "DetailActivity",1550) }
            follows { assertFalse(scroll(1,at=1600)) }
            follows { assertFalse(scroll(1,dx=1,at=1920)) }
            follows { assertFalse(scroll(1,dy=-1,at=1930)) }
            follows { pause="手动接管" }
            follows { revision++ }
        }
    }

    @Test fun aDifferentWindowCannotUseTheDeferredReadEvenAfterTheThirdRefresh() {
        for (changed in listOf(false,true)) {
            val r=confirmed()
            for (t in listOf(1664L,1970L,2100L)) assertTrue(r.scroll(1,at=t))
            if (changed) r.visit.destination(Store.JD,2,"ProductDetailActivity",2110)
            val state=screen(Store.JD,2,node("加入购物车",240,1750,340)).state
            if (!changed) state.put("windowId",2)
            try {
                r.visit.verifyLanding(ComparePage(state,2))
                fail("accepted a different product window")
            } catch (e:CompareHold) { assertEquals("candidate_window_changed",e.observation) }
        }
    }

    @Test fun unrelatedWindowsAndDisorderedOrLateEventsAreNeverDeferred() {
        for (name in listOf(null,"MainFrameActivity","VideoLiveRoomActivity","JDRiskHandleActivity","PopupWindow")) {
            val r=landing()
            r.visit.destination(Store.JD,3782,name,1360)
            assertFalse(r.scroll(3782))
            assertFalse(r.scroll())
        }
        assertFalse(landing().scroll(site=Store.TB))
        assertFalse(landing().scroll(site=null))
        assertFalse(landing().scroll(window=-1))
        assertFalse(landing().scroll(at=999))
        assertFalse(landing().scroll(at=1750,now=1749))
        assertFalse(landing().scroll(at=1573,now=1901))
        val r=landing()
        r.visit.destination(Store.JD,3782,"ProductDetailActivity",1320)
        assertFalse(r.scroll(3768))
    }

    @Test fun realMovementTakeoverAndSafetyStopsCancelTheEntireTransition() {
        for (site in Store.entries) for (op in listOf(ReadAction.DETAIL,ReadAction.PANEL)) {
            val window=if (op==ReadAction.DETAIL) 3768 else 3782
            assertTrue(landing(site,op).scroll(window))
            for (d in listOf(-1,1)) {
                val r=landing(site,op)
                assertFalse(r.scroll(window,dy=d))
                assertFalse(r.scroll(window))
                assertFalse(landing(site,op).scroll(window,dx=d))
            }
            fun rejected(change:CompareRun.()->Unit)=assertFalse(landing(site,op).apply(change).scroll(window))
            rejected { visit.cancelLanding() }
            rejected { visit.reset() }
            rejected { visit.block() }
            rejected { revision++ }
            rejected { candidate=null }
            rejected { pause="手动接管" }
            rejected { interrupted=true }
            rejected { step=CompareStep.PANEL }
            for (stop in ComparePlatformStop.entries) assertFalse(landing(site,op).scroll(window,stop=stop))
        }
    }
}
