package com.dealpilot.mobile

import kotlinx.coroutines.runBlocking
import org.junit.Assert.*
import org.junit.Test

class LaunchForegroundTest {
    @Test fun onlyTheRequestedPackageInTheSameSelectedWindowCanFinishLaunch() {
        for (site in Store.entries) {
            fun observed(id:Int?, owner:String?, second:Int?):Boolean {
                var first=true
                return LaunchForeground { 0 }.sample(site,{
                    if (first) { first=false; 7 } else second
                },{ it }) { id?.let { it to owner } }
            }
            assertTrue(observed(7,site.pkg,7))
            assertFalse(observed(null,site.pkg,7))
            assertFalse(observed(7,null,7))
            assertFalse(observed(7,"other",7))
            assertFalse(observed(8,site.pkg,7))
            assertFalse(observed(7,site.pkg,8))
            assertFalse(observed(7,site.pkg,null))
        }
    }

    @Test fun delayedDispatchRechecksAndSeparatesReadAndWaitTimes() = runBlocking {
        var time=0L
        val changes=ObservationPulse { time+=it }
        val probe=LaunchForeground { time }
        var rounds=0
        var checks=0
        changes.signal()
        val ready=probe.await(changes,{ checks++ }) {
            val window=++rounds
            val found=probe.sample(Store.JD,{ time+=3; window },{ it }) {
                time+=10
                it to Store.JD.pkg
            }
            if (rounds==1) time+=400
            found
        }
        assertTrue(ready)
        assertEquals(2,rounds)
        assertEquals(4,checks)
        assertEquals("polls=2 waitMs=500 windowMs=12 rootMs=20 dispatchMs=400 stale=1",probe.summary())
    }

    @Test fun noWindowDoesNotReadRootsOrRetryForever() = runBlocking {
        val probe=LaunchForeground { 0L }
        var calls=0
        assertFalse(probe.await(ObservationPulse { },{ calls++ }) {
            probe.sample<Int>(Store.TB,{ null },{ it }) { error("unexpected root read") }
        })
        assertEquals(22,calls)
    }

    @Test fun takeoverWhileReadingTheRootStillStopsTheLaunch() = runBlocking {
        var paused=false
        val probe=LaunchForeground { 0L }
        try {
            probe.await(ObservationPulse { },{ if (paused) throw CompareHold("暂停") }) {
                probe.sample(Store.TB,{ 7 },{ it }) {
                    paused=true
                    it to Store.TB.pkg
                }
            }
            fail("ignored takeover")
        } catch (e:CompareHold) { assertEquals("暂停",e.hint) }
    }
}
