package com.dealpilot.mobile

import org.junit.Assert.*
import org.junit.Test

class TaobaoHomeRefreshTest {
    private fun home(frame:Long=1,window:Int=4482,offset:Int=0,selected:Boolean=true,
                     entryX:Int=70,label:String="推荐商品",site:Store=Store.TB,entryY:Int=80,tab:String="首页"):ComparePage {
        val p=screen(site,frame,node("搜索栏",entryX,entryY,690,84,true),
            node(label,70,630+offset),node("频道精选",70,1240+offset),
            node(tab,20,1820,155,95,true).put("selected",selected),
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

    @Test fun changedHeaderTabWindowOrProtectionBlocksTheTap() {
        for (fresh in listOf(home(2,window=4483),home(2,selected=false),
            home(2,entryX=71),home(2,label="安全验证"),home(2,site=Store.JD),
            home(2).apply { state.put("truncated",true) },home(2).apply { state.put("screenReady",false) },
            home(2).apply { state.put("protectedShop",true) },home())) {
            val refresh=armed()
            assertTrue(refresh.scroll())
            try { refresh.beforeDispatch(ReadAction.SEARCH,fresh,1842); fail("unsafe dispatch") }
            catch(e:CompareHold) { assertEquals("tb_home_scroll_changed",e.observation) }
        }
    }

    @Test fun d2d4db10eaNamedSearchFieldIsUsableWhileTheDetachedSubmitIsNot() {
        // Header and tab bounds from the post-run home sample. Other tabs are synthetic.
        fun sample(frame:Long,entry:org.json.JSONObject=node("搜索栏",218,294,677,109,true)):ComparePage {
            val p=screen(Store.TB,frame,entry,node("搜索",1008,297,229,102,true),
                node("搜索",1008,297,229,102),node("首页",0,2538,256,182,true).put("selected",true),
                node("购物车",760,2538,230,182,true),node("我的",1024,2538,256,182,true))
            return ComparePage(p.state.put("width",1280).put("height",2772),frame)
        }
        val first=sample(1)
        val next=sample(2)
        val entry=requireNotNull(first.find(ReadAction.SEARCH))
        assertEquals(Box(218,294,895,403),entry.box())
        assertSame(next.nodes.first(),next.rebind(first,entry,ReadAction.SEARCH,""))
        for (bad in listOf(node("搜索栏",218,294,108,109,true),node("搜索栏",1008,297,229,102,true),
            node("搜索栏",218,294,677,109,true).put("enabled",false),node("店内搜索",218,294,677,109,true),
            node("搜索",218,294,677,109,true),node("搜索框",218,294,677,1,true))) {
            val page=sample(2,bad)
            assertNull(page.find(ReadAction.SEARCH))
            assertNull(page.rebind(first,entry,ReadAction.SEARCH,""))
        }
    }

    @Test fun recordedTaobaoPairsInvalidateBothFramesAndSettleBeforeOneSearch() {
        for ((first,last) in listOf(749L to 818L,542L to 650L)) {
            val r=armed(home(window=5888))
            assertTrue(r.scroll(window=5888,at=first,now=first))
            assertTrue(r.scroll(window=5888,dy=27,at=last,now=last))
            assertEquals(200L,r.quietMs(last))
            assertEquals(2,r.events)
            r.beforeDispatch(ReadAction.SEARCH,home(3,5888,label="轮播新文案"),last+400,home(2,5888))
            assertFalse(r.pending)
        }
        val early=TaobaoHomeRefresh().apply { begin(0) }
        assertTrue(early.scroll(dy=0,at=1279,now=1279))
        early.observe(home())
        early.beforeDispatch(ReadAction.SEARCH,home(3),1900,home(2))
        assertTrue(TaobaoHomeRefresh().apply { begin(0) }.scroll(dy=46,at=1162,now=1162))
    }

    @Test fun smallBurstNeverOverridesUserInputWindowChangesOrQuietPeriod() {
        fun burst()=armed().apply {
            assertTrue(scroll(at=400,now=400))
            assertTrue(scroll(dy=27,at=469,now=469))
        }
        assertFalse(burst().scroll(at=500,now=500,dy=1,input=true))
        assertFalse(burst().scroll(at=500,now=500,dy=1,window=3))
        assertFalse(burst().scroll(at=500,now=500,dy=20))
        assertFalse(burst().scroll(at=800,now=800,dy=1))
        for (last in listOf(home(3,window=5),home(3,selected=false),home(3,entryY=92),home(3,label="安全验证"))) {
            assertThrows(CompareHold::class.java) { burst().beforeDispatch(ReadAction.SEARCH,last,900,home(2)) }
        }
        assertThrows(CompareHold::class.java) { burst().beforeDispatch(ReadAction.SEARCH,home(3),660,home(2)) }
        assertThrows(CompareHold::class.java) { burst().beforeDispatch(ReadAction.SEARCH,home(3),900) }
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
        assertTrue(refresh.scroll(at=1650,now=1651))
        assertTrue(refresh.scroll(at=1660,now=1661))
        assertFalse(refresh.scroll(at=1670,now=1671))
        refresh.cancel()
        assertFalse(refresh.scroll())
        assertFalse(armed(home(selected=false)).scroll())
        assertFalse(armed(home(site=Store.TM)).scroll())
        assertTrue(armed(home(label="")).defer(4482,0,22,1630,1642,input=false,offset=true))
        assertFalse(TaobaoHomeRefresh().apply { begin(0) }.scroll())
    }

    @Test fun homeStatusCanBeInTheTabLabelWithoutANativeSelectedFlag() {
        for (tab in listOf("首页，已选中","首页，首页已选中，按钮")) {
            val refresh=armed(home(selected=false,tab=tab))
            assertTrue(refresh.scroll())
            refresh.beforeDispatch(ReadAction.SEARCH,home(3,selected=false,tab=tab),2100,home(2,selected=false,tab=tab))
            assertFalse(refresh.pending)
        }
        assertFalse(armed(home(selected=false,tab="首页，未选中")).scroll())
    }

    @Test fun taobaoRefreshRequiresTwoNewStableFramesForAMovedEntry() {
        // Recorded deltas and resume timings. New entry coordinates are synthetic.
        for ((dy,elapsed) in listOf(22 to 406L,22 to 1885L,25 to 2030L)) {
            val old=home(window=5042)
            val n=old.find(ReadAction.SEARCH)!!
            val first=home(2,5042,offset=dy,entryY=80+dy)
            val last=home(3,5042,offset=dy,entryY=80+dy)
            val refresh=armed(old)
            assertTrue(refresh.defer(5042,0,dy,elapsed-10,elapsed,input=false))
            assertNull(first.rebind(old,n,ReadAction.SEARCH,""))
            refresh.observe(first)
            assertTrue(refresh.canReobserve(old,n,first))
            refresh.beforeDispatch(ReadAction.SEARCH,last,elapsed+410,first)
            assertFalse(refresh.pending)
            assertSame(last.find(ReadAction.SEARCH),refresh.settled(old,n,first,last))
        }
    }

    @Test fun rebindRejectsAnotherMoveAnotherTabAndChangedOrUntrustedControls() {
        val old=home()
        val entry=old.find(ReadAction.SEARCH)!!
        val first=home(2,entryY=102)
        val refresh=armed(old)
        assertTrue(refresh.canReobserve(old,entry,first))
        for (bad in listOf(home(3,entryY=103),home(3,window=1,entryY=102),
            home(3,selected=false,entryY=102),home(3,label="安全验证",entryY=102),
            home(3,entryY=102).apply { state.put("truncated",true) },
            home(3,entryY=102).apply { nodes.first().put("resourceId","different") },first))
            assertNull(refresh.settled(old,entry,first,bad))
        assertFalse(refresh.canReobserve(old,entry,home(2,entryY=200)))
        assertFalse(refresh.canReobserve(old,entry,home(2,entryX=71)))
        assertFalse(refresh.canReobserve(old,entry,home(2,entryY=102).apply { nodes.first().put("className","Other") }))
    }

    @Test fun refreshRechecksTheFieldIndependentlyOfFeedContentOrLayout() {
        val sparse=armed(home(label=""))
        assertTrue(sparse.scroll())
        sparse.beforeDispatch(ReadAction.SEARCH,home(3,label=""),2100,home(2,label=""))
        assertFalse(sparse.pending)
        val fixed=armed()
        assertTrue(fixed.defer(4482,0,22,300,320,input=false,offset=true))
        fixed.beforeDispatch(ReadAction.SEARCH,home(3),800,home(2))
        for (elapsed in listOf(162L,1223L,1500L)) {
            val moved=TaobaoHomeRefresh().apply { begin(0) }
            if (elapsed>200) moved.observe(home())
            assertTrue(moved.defer(4482,0,22,elapsed-5,elapsed,input=false,offset=true))
            if (elapsed<=200) moved.observe(home())
            moved.beforeDispatch(ReadAction.SEARCH,home(3,offset=44,label="商品已变化"),elapsed+450,home(2,offset=22))
            assertFalse(moved.pending)
        }
    }

    @Test fun firstCallbackBeforeResumeObservationMustBindHomeAndTwoNewTrees() {
        fun early(at:Long=146L)=TaobaoHomeRefresh().apply {
            begin(0)
            assertTrue(scroll(at=at-5,now=at))
        }
        for (time in listOf(146L,257L)) {
            val refresh=early(time)
            refresh.observe(home())
            refresh.beforeDispatch(ReadAction.SEARCH,home(3),time+600,home(2))
            assertFalse(refresh.pending)
        }
        for (p in listOf(home(window=99),home(selected=false),home(site=Store.JD),home(label="登录验证")))
            assertThrows(CompareHold::class.java) { early().observe(p) }
        val one=early().apply { observe(home()) }
        assertThrows(CompareHold::class.java) { one.beforeDispatch(ReadAction.SEARCH,home(2),900) }
        assertFalse(TaobaoHomeRefresh().apply { begin(0) }.scroll(at=140,now=146,input=true))
        assertFalse(TaobaoHomeRefresh().apply { begin(0) }.scroll(at=140,now=146,dy=55))
    }

    @Test fun zeroDisplacementDuringSlowStartupStillRequiresAStableHome() {
        val refresh=armed()
        assertTrue(refresh.scroll(dy=0,at=3540,now=3552))
        refresh.beforeDispatch(ReadAction.SEARCH,home(3),4052,home(2))
        assertFalse(refresh.pending)
        assertFalse(armed().scroll(dy=0,at=4550,now=4551))
        assertFalse(armed().scroll(dy=0,at=3540,now=3552,input=true))
        assertFalse(armed().scroll(dy=0,at=3540,now=3552,window=7))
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
