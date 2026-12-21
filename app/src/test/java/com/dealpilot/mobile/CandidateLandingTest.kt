package com.dealpilot.mobile

import org.json.JSONObject
import org.junit.Assert.*
import org.junit.Test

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
