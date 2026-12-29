package com.dealpilot.mobile

import kotlinx.coroutines.runBlocking
import org.junit.Assert.*
import org.junit.Test

class LaunchForegroundTest {
    @Test fun transientOwnerIsOnlyToleratedWhileProvingTheDestination() {
        for ((from,to) in listOf(Store.TB to Store.JD, Store.JD to Store.TB)) {
            val s=SearchProgress().apply { requireHome=true }
            fun wait(owner:String?,event:String="android")=s.transientLaunch(event,owner,"dp",from,to)
            assertFalse(wait(null))
            s.awaitingForeground=true
            assertTrue(wait("dp"))
            assertTrue(wait(from.pkg))
            s.dispatched=SearchLaunch.HOME
            assertTrue(wait(null))
            assertTrue(wait(to.pkg))
            assertFalse(wait("other.app"))
            assertFalse(wait(null,"other.app"))
            s.awaitingForeground=false
            assertFalse(wait("dp"))
        }
    }

    @Test fun linkHandoffAllowsSystemTransitionsAndStationaryRefreshOnlyWhileObserving() {
        for ((from,to) in listOf(Store.TB to Store.JD, Store.JD to Store.TB)) {
            val s=SearchProgress().apply { awaitingForeground=true; dispatched=SearchLaunch.LINK }
            fun window(owner:String?,event:String="android")=s.transientLaunch(event,owner,"dp",from,to)
            fun refresh(dy:Int=0,input:Boolean=false,active:Boolean=true)=
                s.stationaryRefresh(CompareStep.OPEN,to,0,dy,input) { active }
            assertTrue(window(from.pkg))
            assertTrue(window(null,"com.android.systemui"))
            assertTrue(window(to.pkg))
            assertFalse(window("other.app"))
            assertFalse(window(null,"other.app"))
            assertTrue(refresh())
            assertFalse(refresh(input=true))
            assertFalse(refresh(active=false))
            assertFalse(refresh(dy=120))
            s.awaitingForeground=false
            assertFalse(window(null))
            assertFalse(refresh())
        }
    }

    @Test fun foregroundHandoffRequiresLiveTicketAndCancelsLateCallbacks()=runBlocking {
        val slot=HandoffSlot<String>()
        var previous=""
        val owners=mutableListOf<String>()
        try {
            slot.present(40,{ previous=it },owners::add)
            fail("missing focus timeout")
        } catch (e:CompareHold) { assertEquals("handoff_timeout",e.observation) }
        assertFalse(slot.visible(previous,"late"))
        slot.present(500,{ ticket ->
            assertFalse(slot.visible(previous,"stale"))
            assertTrue(slot.visible(ticket,"focused"))
            assertFalse(slot.visible(ticket,"duplicate"))
        },owners::add)
        assertEquals(listOf("focused"),owners)
    }

    @Test fun delayedHandoffNeverAcceptsAnOldForegroundSample()=runBlocking {
        // Observed dispatch-to-next-event gaps. No actual device is driven.
        for (gap in listOf(707L,2826L,12196L,334447L)) {
            val clock=CompareLiveness()
            clock.tick(0)
            var time=0L
            val probe=LaunchForeground { time }
            var reads=0
            try {
                val matched=probe.await(ObservationPulse { },{ clock.check(time,time)?.let { throw it } }) {
                    reads++
                    val result=probe.sample(Store.JD,{ 1 },{ it }) { it to Store.JD.pkg }
                    if (reads==1) time+=gap
                    result
                }
                assertTrue(matched)
                assertTrue(gap<14000)
                assertEquals(2,reads)
            } catch (e:CompareInterruption) {
                assertEquals(334447L,gap)
                assertEquals("main_delayed",e.causeCode)
                assertEquals(1,reads)
            }
        }
    }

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

    @Test fun coldResultLinkCanTakeThreeSecondsEvenWithFrequentWindowEvents()=runBlocking {
        var time=0L
        val changes=ObservationPulse { time+=it }
        val probe=LaunchForeground { time }
        changes.signal()
        val ready=probe.await(changes,{},resultLink=true) {
            changes.signal()
            // The handoff lost focus before JD's results gained it at ~3.1s.
            probe.sample(Store.JD,{ if (time<3128) null else 7 },{ it }) { it to Store.JD.pkg }
        }
        assertTrue(ready)
        assertTrue(time in 3128L..3250L)
    }

    @Test fun coldLinkObservationStillHasABoundAndFastLinksReturnImmediately()=runBlocking {
        for (available in listOf(true,false)) {
            var time=0L
            val pulse=ObservationPulse { time+=it }
            val probe=LaunchForeground { time }
            pulse.signal()
            val ready=probe.await(pulse,{},resultLink=true) {
                pulse.signal()
                probe.sample(Store.TB,{ if (available) 7 else null },{ it }) { it to Store.TB.pkg }
            }
            assertEquals(available,ready)
            if (available) assertEquals(120L,time) else assertTrue(time in 4000L..4120L)
        }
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
