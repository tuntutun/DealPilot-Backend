package com.dealpilot.mobile

import kotlinx.coroutines.runBlocking
import org.junit.Assert.*
import org.junit.Test

/** Timings from D001 / 85ad505692. No shopping data is used by the replay. */
class CompareLatencyTest {
    private val list=Box(0,300,1280,2700)
    private fun backward(site:Store=Store.JD)=ExpectedEvent(site,4096,1800,list,window=3268,
        scroll=CompareScroll(1000,false))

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
}
