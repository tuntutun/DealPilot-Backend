package com.dealpilot.mobile

import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.runBlocking
import org.junit.Assert.*
import org.junit.Test

/** D001 cc180f128e. Replay timing and page structure without private screenshots. */
class JdRecoveryTest {
    @Test fun boundedWaitCoalescesABurstAndConsumesOnlyOnce() = runBlocking {
        var waited=0L
        val pulse=ObservationPulse { waited+=it }
        repeat(100_000) { pulse.signal() }
        pulse.awaitChange()
        assertEquals(120L,waited)
        waited=0
        pulse.awaitChange()
        assertEquals(380L,waited)
        lateinit var late:ObservationPulse
        waited=0
        late=ObservationPulse { waited+=it; if (waited==185L) late.signal() }
        late.awaitChange()
        assertEquals(185L,waited)
        var calls=0
        val cancelled=ObservationPulse { if (++calls==2) throw CancellationException() }
        try { cancelled.awaitChange(); fail("lost cancellation") } catch (_:CancellationException) {}
        assertEquals(2,calls)
    }

    @Test fun delayedUiAndLostHeartbeatHaveSeparateCauses() {
        val clock=CompareLiveness()
        clock.tick(1000)
        assertNull(clock.check(1300,13999))
        assertEquals("main_delayed",clock.check(16323,15411)?.causeCode)
        assertEquals("main_delayed",clock.check(16323,200)?.causeCode)
        clock.tick(16323)
        assertEquals("heartbeat_timeout",clock.check(16623,14000)?.causeCode)
        assertNull(clock.check(16623,300))
    }

    @Test fun mainWindowIsBoundToAnActivityAndWindow() {
        val main=JdMainWindow()
        main.changed(Store.JD.pkg,3023,"com.jingdong.app.mall.MainFrameActivity")
        main.changed(Store.JD.pkg,3023,"android.widget.FrameLayout")
        assertTrue(main.matches(Store.JD,3023))
        assertFalse(main.matches(Store.TB,3023))
        assertFalse(main.matches(Store.JD,3024))
        main.changed(Store.JD.pkg,3023,"sample.OtherActivity")
        assertFalse(main.matches(Store.JD,3023))
        main.changed(Store.JD.pkg,3023,"com.jingdong.app.mall.MainFrameActivity")
        main.removed(3023)
        assertFalse(main.matches(Store.JD,3023))
    }

    private fun product()=screen(Store.JD,1,node("商品",60,110),node("详情",400,110),
        node("加入购物车",355,1780,300,100,true),node("立即购买",655,1780,320,100,true))

    @Test fun requireTwoNativeDetailSignalsAndMatchingLocalImage() {
        val p=product()
        assertEquals(JdLanding.PRODUCT,JdSearchLanding.classify(p,p.cells))
        assertTrue(JdSearchLanding.stillDetail(p,product()))
        val main=ComparePage(p.state,2,true)
        assertFalse(JdSearchLanding.stillDetail(p,main))
        assertEquals(JdLanding.MAIN,JdSearchLanding.classify(main,p.cells))
        assertEquals(JdLanding.UNKNOWN,JdSearchLanding.classify(p,p.cells.dropLast(1)))
        assertEquals(JdLanding.UNKNOWN,JdSearchLanding.classify(p,p.cells+Cell("登录",Box(20,60,90,120))))
        val tabs=listOf(Cell("首页",Box(10,1810,130,1900)),Cell("我的",Box(840,1810,970,1900)))
        assertEquals(JdLanding.MAIN,JdSearchLanding.classify(p,p.cells+tabs))
        val changed=ComparePage(product().state.put("windowId",82),4)
        assertFalse(JdSearchLanding.stillDetail(p,changed))
        assertFalse(JdSearchLanding.stillDetail(p,ComparePage(product().state.put("truncated",true),2)))
        val icon=screen(Store.JD,1,node("加入购物车",820,1530,80,70,true))
        assertTrue(icon.detail)
        assertEquals(JdLanding.UNKNOWN,JdSearchLanding.classify(icon,p.cells))
        assertNull(JdSearchLanding.detailBar(icon))
    }

    @Test fun doNotDismissAFeedWithSmallSpecButtons() {
        val p=screen(Store.JD,1,node("搜索框",40,120,900,85,true),
            node("选规格",760,1580,135,60,true),node("购物车",610,1840,160,70),node("我的",840,1840,130,70))
        assertTrue(p.jdSearchHome)
        assertNotNull(p.find(ReadAction.SEARCH))
        assertFalse(p.detail)
        assertNull(JdSearchLanding.detailBar(p))
    }

    @Test fun backScrollIsDeferredOnlyDuringAPendingJdSearchReturn() {
        fun returning()=JdSearchReturn().apply { begin(3023,1000L) }
        fun JdSearchReturn.scroll(site:Store=Store.JD,step:CompareStep=CompareStep.SEARCH,
                                  window:Int=3023,dx:Int=0,dy:Int=399,at:Long=1306,now:Long=at) =
            deferScroll(site,step,window,dx,dy,at,now)
        assertFalse(JdSearchReturn().scroll())
        assertFalse(returning().scroll(Store.TB))
        assertFalse(returning().scroll(step=CompareStep.COLLECT))
        assertFalse(returning().scroll(window=800))
        assertFalse(returning().scroll(dx=3))
        assertFalse(returning().scroll(at=999))
        assertFalse(returning().scroll(now=1651))
        val back=returning()
        assertTrue(back.scroll())
        assertFalse(back.scroll(at=1400))
        val other=returning()
        other.destination(3210)
        assertTrue(other.scroll(window=3210))
        other.cancel()
        assertFalse(other.scroll())
        assertTrue(other.attempted)
    }

    @Test fun afterBackWaitForMatchingFramesAndNeverTrustJustOne() {
        val back=JdSearchReturn().apply { begin(3023,1000) }
        fun home(name:String)=ComparePage(recordedSearchState(name),1)
        assertFalse(back.observe(home("jd-home-045")))
        assertFalse(back.observe(home("jd-home-chips-091")))
        assertTrue(back.observe(home("jd-home-chips-091")))
        assertFalse(back.pending)
        for (bad in listOf(sampleCart(Store.JD,1),screen(Store.JD,1,node("安全验证",12,42)),
                screen(Store.JD,1,node("别的查询",100,60).put("editable",true)))) {
            val other=JdSearchReturn().apply { begin(3023,1000) }
            assertThrows(CompareHold::class.java) { other.observe(bad) }
            assertFalse(other.pending)
        }
        val stuck=JdSearchReturn().apply { begin(3023,1000) }
        assertThrows(CompareHold::class.java) { repeat(5) { stuck.observe(product()) } }
        assertFalse(stuck.pending)
    }
}
