package com.dealpilot.mobile

import org.junit.Assert.*
import org.junit.Test

class TaobaoHomeRefreshTest {
    private fun home(frame:Long=1,window:Int=4482,offset:Int=0,selected:Boolean=true,
                     entryX:Int=70,label:String="推荐商品",site:Store=Store.TB):ComparePage {
        val p=screen(site,frame,node("搜索栏",entryX,80,690,84,true),
            node(label,70,630+offset),node("频道精选",70,1240+offset),
            node("首页",20,1820,155,95,true).put("selected",selected),
            node("购物车",575,1820,155,95,true),node("我的",810,1820,155,95,true))
        return ComparePage(p.state.put("windowId",window),frame)
    }

    private fun TaobaoHomeRefresh.scroll(window:Int=4482,dx:Int=0,dy:Int=22,
                                          at:Long=1630,now:Long=1642,input:Boolean=false)=
        defer(window,dx,dy,at,now,input)

    private fun armed(p:ComparePage=home())=TaobaoHomeRefresh().apply { begin(0); observe(p) }

    @Test fun resume517a744707NeedsIndependentStableHomeBeforeSendingSearch() {
        // The recorded event arrived 1642 ms after resume. Static feed rows
        // are an explicit test condition, not evidence from the event log.
        val arrival=SearchHomeArrival()
        val refresh=arrival.taobao
        refresh.begin(0)
        arrival.observe(home())
        assertTrue(refresh.scroll())
        assertTrue(refresh.pending)
        assertEquals(150L,refresh.quietMs(1692))
        arrival.observe(home(2))
        assertTrue(refresh.pending)
        assertEquals(0L,refresh.quietMs(1842))
        refresh.beforeDispatch(ReadAction.SEARCH,home(3),1842)
        assertFalse(refresh.pending)
        assertFalse(refresh.scroll(at=1900,now=1920))
    }

    @Test fun anyRealMovementOrNewWindowBlocksTheTapEvenWithFixedHeader() {
        for (fresh in listOf(home(2,offset=22),home(2,window=4483),home(2,selected=false),
            home(2,entryX=71),home(2,label="商品已变化"),home(2,label="安全验证"),home(2,site=Store.JD),
            home(2).apply { state.put("truncated",true) },home(2).apply { state.put("screenReady",false) },
            home(2).apply { state.put("protectedShop",true) },home())) {
            val refresh=armed()
            assertTrue(refresh.scroll())
            try { refresh.beforeDispatch(ReadAction.SEARCH,fresh,1842); fail("unsafe dispatch") }
            catch(e:CompareHold) { assertEquals("tb_home_scroll_changed",e.observation) }
        }
    }

    @Test fun staleOrContinuousScrollAndTouchEvidenceStillPause() {
        val refresh=armed()
        assertFalse(refresh.scroll(input=true))
        assertFalse(refresh.scroll(window=4483))
        assertFalse(refresh.scroll(dx=1))
        assertFalse(refresh.scroll(dy=400))
        assertFalse(refresh.scroll(at=1100))
        assertFalse(refresh.scroll(at=1700))
        assertFalse(refresh.scroll(at=2600,now=2601))
        assertTrue(refresh.scroll())
        assertFalse(refresh.scroll(at=1650,now=1651))
        refresh.cancel()
        assertFalse(refresh.scroll())
        assertFalse(armed(home(selected=false)).scroll())
        assertFalse(armed(home(site=Store.TM)).scroll())
        assertFalse(armed(home(label="")).scroll())
        assertFalse(TaobaoHomeRefresh().apply { begin(0) }.scroll())
    }

    @Test fun anUnverifiedRefreshCannotAuthorizeOtherControlsOrOutliveItsDeadline() {
        for ((op,now) in listOf(ReadAction.HOME to 1842L, ReadAction.TYPE to 1842L,
                ReadAction.SEARCH to 1800L, ReadAction.SEARCH to 4200L)) {
            val refresh=armed()
            assertTrue(refresh.scroll())
            try { refresh.beforeDispatch(op,home(2),now); fail("unexpected action") }
            catch(e:CompareHold) { assertEquals("tb_home_scroll_changed",e.observation) }
        }
        val refresh=armed()
        assertTrue(refresh.scroll())
        try { refresh.observe(home(2,window=4545)); fail("transient window change") }
        catch(e:CompareHold) { assertEquals("tb_home_scroll_changed",e.observation) }
    }
}
