package com.dealpilot.mobile

import org.junit.Assert.*
import org.junit.Test

class SearchHomeArrivalTest {
    private fun home(window:Int,site:Store=Store.JD):ComparePage {
        val p=screen(site,2,node("搜索栏",70,80,690,84,true),
            node("首页",20,1820,155,95,true).put("selected",true),
            node("购物车",575,1820,155,95,true),node("我的",810,1820,155,95,true))
        return ComparePage(p.state.put("windowId",window),p.frame,site==Store.JD)
    }

    @Test fun launchScrollFromARetiredWindowRequiresIndependentHomeEvidence() {
        // 95bcc6a5e6: JD briefly restored window 3703; the home window was 3699.
        val a=SearchHomeArrival()
        a.begin(100)
        assertTrue(a.deferScroll(3703,0,-116,1148,1150))
        assertFalse(a.deferScroll(3703,0,-116,1151,1152))
        a.observe(home(3699))
        assertFalse(a.deferScroll(3699,0,35,1153,1154))
        for (p in listOf(home(3703),sampleCart(Store.JD,1),screen(Store.JD,1,node("订单详情",50,80)),
                screen(Store.JD,1,node("安全验证",50,80)))) {
            a.begin(100)
            assertTrue(a.deferScroll(3703,0,-116,1148,1150))
            try { a.observe(p);fail("ambiguous scroll") }
            catch(e:CompareHold) { assertEquals("launch_scroll_unresolved",e.observation) }
        }
    }

    @Test fun noExemptionForIdleUserDragsOrExpiredEvents() {
        val a=SearchHomeArrival()
        assertFalse(a.deferScroll(5,0,42,100,110))
        a.begin(100)
        assertFalse(a.deferScroll(5,4,42,100,101))
        assertFalse(a.deferScroll(5,0,42,92,105))
        assertFalse(a.deferScroll(5,0,42,1260,1400))
        a.cancel()
        assertFalse(a.deferScroll(5,0,42,102,104))
    }

    @Test fun taobaoAndTmallRecheckBarTabAndGlobalScopeOnEveryBinding() {
        for (site in listOf(Store.TB,Store.TM)) {
            fun fresh()=home(13,site).also {
                it.node("n0")!!.put("text","").put("resourceId",site.pkg+":id/home_search_bar")
            }
            val p=fresh()
            val bar=requireNotNull(p.find(ReadAction.SEARCH))
            assertNotNull(fresh().rebind(p,bar,ReadAction.SEARCH,"X201"))
            assertNull(fresh().apply { node("n0")!!.put("resourceId","camera_search") }.find(ReadAction.SEARCH))
            assertNull(fresh().apply { node("n0")!!.put("text","搜本店") }.find(ReadAction.SEARCH))
            val mine=fresh().apply {
                node("n1")!!.put("selected",false).put("text","首页 未选中")
                node("n3")!!.put("selected",true)
            }
            assertNull(mine.find(ReadAction.SEARCH))
            assertNull(mine.rebind(p,bar,ReadAction.SEARCH,"X201"))
            assertSame(mine.node("n1"),mine.find(ReadAction.HOME))
            assertNull(screen(site,1,node("首页",20,1820,140,95,true)).find(ReadAction.HOME))
        }
    }
}
