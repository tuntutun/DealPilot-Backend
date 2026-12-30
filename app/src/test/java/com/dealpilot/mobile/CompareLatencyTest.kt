package com.dealpilot.mobile

import kotlinx.coroutines.runBlocking
import org.junit.Assert.*
import org.junit.Test

/** Timings from D001 / 85ad505692. No shopping data is used by the replay. */
class CompareLatencyTest {
    @Test fun oneStationaryHomeCallbackDuringTheTransitionCannotAuthorizeAnotherTap() {
        val state=SearchProgress()
        state.entrySent=true
        state.rememberEntry(7292,1000)
        assertFalse(state.departedHomeRefresh(7296,1550,1560))
        assertTrue(state.departedHomeRefresh(7292,1550,1560))
        assertFalse(state.departedHomeRefresh(7292,1560,1570))
        state.rememberEntry(7292,2000)
        assertFalse(state.departedHomeRefresh(7292,3000,3000))
        state.types=1
        assertFalse(state.departedHomeRefresh(7292,2300,2300))
    }
    private val list=Box(0,300,1280,2700)
    private fun backward(site:Store=Store.JD)=ExpectedEvent(site,4096,1800,list,window=3268,
        scroll=CompareScroll(1000,false))

    @Test fun delayedPickerMotionIsBoundToTheAcceptedSwipe() {
        for (site in listOf(Store.TB,Store.JD)) {
            val e=ExpectedEvent(site,4096,2100,window=3268,scroll=CompareScroll(1000,true,940))
            fun accept(dy:Int,at:Long=1918,window:Int=3268,touch:Boolean=false)=
                e.accepts(site.pkg,4096,at,null,"",window,at,at,0,dy,touching=touch)
            assertFalse(accept(155,touch=true))
            assertFalse(accept(155,window=3269))
            assertFalse(accept(-155))
            assertTrue(accept(155))
            assertFalse(accept(330,1990))
            assertFalse(accept(1,2151))
        }
    }

    @Test fun onlyOneShortDeceleratingJdPickerTailCanArriveAfter1150ms() {
        fun swipe()=CompareScroll(1000,true,900,jdPicker=true)
        val motion=swipe()
        assertFalse(motion.accept(2133,2238,0,44))
        assertTrue(motion.accept(2010,2115,0,55))
        assertFalse(motion.accept(2133,2238,0,44,touching=true))
        assertFalse(motion.accept(2133,2238,0,-44))
        assertFalse(motion.accept(2133,2238,0,56))
        assertFalse(motion.accept(2133,2238,1,44))
        assertTrue(motion.accept(2133,2238,0,44))
        assertFalse(motion.accept(2150,2249,0,5))
        val late=swipe()
        assertTrue(late.accept(2001,2110,0,55))
        assertFalse(late.accept(2222,2310,0,44))
        assertFalse(late.accept(4000,4049,0,652))
        late.failedDispatch()
        assertFalse(late.accept(2133,2238,0,44))
    }

    @Test fun ownTailAt830And844MsMatchesOnlyTheOriginalScroll() {
        for (site in listOf(Store.JD,Store.TB)) {
            val e=backward(site)
            assertTrue(e.accepts(site.pkg,4096,1830,list,"",3268,1830,1830,0,-3))
            assertTrue(e.accepts(site.pkg,4096,1844,list,"",3268,1844,1844,0,-2))
            assertFalse(e.accepts(site.pkg,4096,1860,list,"",3268,1860,1860,0,-6))
            assertFalse(e.accepts(site.pkg,4096,2210,list,"",3268,2210,2210,0,-2))
        }
    }

    @Test fun wrongDirectionRegionWindowSiteAndNewGesturesStillInterrupt() {
        val e=backward()
        fun accept(dy:Int=-3,dx:Int=0,window:Int=3268,box:Box=list,pkg:String=Store.JD.pkg,at:Long=1830)=
            e.accepts(pkg,4096,1830,box,"",window,at,1830,dx,dy)
        assertFalse(accept(3))
        assertFalse(accept(-90))
        assertFalse(accept(dx=1))
        assertFalse(accept(window=3267))
        assertFalse(accept(box=list.copy(top=302)))
        assertFalse(accept(pkg=Store.TB.pkg))
        assertFalse(accept(at=999))
        assertFalse(accept(at=1900))
        assertTrue(accept(-80,at=1790))
        e.scroll!!.failedDispatch()
        assertFalse(accept())
    }

    @Test fun earlyCollectionNeedsDecelerationThenSilence() {
        val scroll=CompareScroll(1000,true)
        assertFalse(scroll.quiet(1500))
        assertTrue(scroll.accept(1210,1210,0,112))
        assertFalse(scroll.quiet(1450))
        assertTrue(scroll.accept(1460,1460,0,3))
        assertFalse(scroll.quiet(1550))
        assertTrue(scroll.quiet(1620))
        assertFalse(scroll.accept(1830,1830,0,-2))
    }

    @Test fun incompatibleBufferIsScopedToPaneSiteAndWindow() {
        val display=Box(0,0,1280,2772)
        val policy=WindowBufferPolicy()
        fun incompatible()=policy.observed(Store.TB,3237,display,display,1488,2980)
        incompatible()
        assertEquals(ShotMode.DISPLAY,policy.mode(Store.TB,3237,display,display))
        assertEquals(ShotMode.AUTO,policy.mode(Store.TB,3237,display.copy(top=100),display))
        assertEquals(ShotMode.AUTO,policy.mode(Store.TB,3237,display,display))
        incompatible()
        assertEquals(ShotMode.AUTO,policy.mode(Store.TB,3238,display,display))
        incompatible()
        assertEquals(ShotMode.AUTO,policy.mode(Store.JD,3237,display,display))
        policy.observed(Store.TB,3237,display,display,1280,2772)
        assertEquals(ShotMode.AUTO,policy.mode(Store.TB,3237,display,display))
    }

    @Test fun shortenOnlyIdenticalRowMissesAndNeverReuseAQuote() = runBlocking {
        suspend fun misses(changing:Boolean,quote:Boolean):Int {
            var reads=0
            try {
                observeCartRows<SkuRow>(Store.TB,quote=quote,info={it},trace={}) {
                    reads++
                    val evidence=Cell("规格",if (changing) list.copy(top=300+reads) else list)
                    throw CompareHold("missing","row_missing checks=2",
                        missingRow=MissingRow(3198,CompareMask(list,emptyList()),listOf(evidence)))
                }
                fail("no row")
            } catch (e:CompareHold) { assertEquals("row_missing checks=2",e.observation) }
            return reads
        }
        assertEquals(3,misses(false,false))
        assertEquals(6,misses(true,false))
        assertEquals(6,misses(false,true))
    }

    @Test fun onlyAnInvitedManualTransitionCanCompleteOnAnEmptyEditor() {
        val assist=JdSearchAssist()
        fun click()=assist.deferClick(Store.JD,CompareStep.SEARCH,3177)
        assertFalse(click())
        assist.request(3177)
        assist.resume()
        assertFalse(assist.deferClick(Store.TB,CompareStep.SEARCH,3177))
        assertFalse(assist.deferClick(Store.JD,CompareStep.NEXT,3177))
        assertFalse(assist.deferClick(Store.JD,CompareStep.SEARCH,3257))
        assertTrue(click())
        assertFalse(click())
        val idle=ComparePage(recordedSearchState("jd-search-input-idle-091"),1)
        assertTrue(assist.ready(idle))
        assertFalse(assist.awaiting)
        assist.request(3177)
        assist.resume()
        idle.searchField!!.put("value","已有内容")
        try { assist.ready(idle); fail("nonempty") } catch (_:CompareHold) {}
        assist.cancel()
        assertFalse(click())
    }

    @Test fun taobaoResultCallbackSurvivesStickyHeaderResizeOnlyForOurDispatch() {
        fun ok(box:Box?,dy:Int=1260,window:Int=9039,site:Store=Store.TB,at:Long=1336,
               dx:Int=0,touching:Boolean=false,tracked:Boolean=true):Boolean {
            val e=ExpectedEvent(site,4096,1800,list,window=9039,scroll=CompareScroll(1000,true),taobaoResults=tracked)
            return e.accepts(site.pkg,4096,at,box,"",window,at,at,dx,dy,touching)
        }
        val resized=list.copy(top=152)
        val motion=ExpectedEvent(Store.TB,4096,1800,list,window=9039,
            scroll=CompareScroll(1000,true),taobaoResults=true)
        assertTrue(motion.accepts(Store.TB.pkg,4096,1336,null,"",9039,1321,1336,0,1260))
        assertFalse(motion.accepts(Store.TB.pkg,4096,1410,resized,"",9039,1400,1410,0,1260))
        assertTrue(ok(resized))
        assertTrue(ok(null))
        assertFalse(ok(null,tracked=false))
        assertFalse(ok(resized,site=Store.JD))
        assertFalse(ok(resized,window=9040))
        assertFalse(ok(resized,dx=38))
        assertFalse(ok(resized,dy=-1260))
        assertFalse(ok(resized,dy=2800))
        assertFalse(ok(resized,at=1801))
        assertFalse(ok(resized,touching=true))
        assertFalse(ok(Box(25,250,400,700)))
    }
}
