package com.dealpilot.mobile

import org.junit.Assert.*
import org.junit.Test

/** Run 12-30 (water fountain): after a cold resume auto-add stayed off with no way back. */
class ReallowAddTest {
    private val journal=object:ReplayJournal {
        override fun store(operation:String,site:Store,kind:String)=true
        override fun clear(operation:String) {}
    }
    private fun resumed():CompareRun {
        val run=CompareRun(Store.TB,Store.JD,CompareClock { 0 },emptyList(),0,true)
        run.accepted=true
        run.reselected=true
        run.replay=CartReplay("off",false,journal).also { it.priceVerified=true }
        return run
    }

    @Test fun onlyAfterAColdResumeOnTheTargetSideBeforeAnyWrite() {
        val run=resumed()
        assertFalse(run.canReallowAdd) // still on the source side
        run.clock.switch()
        assertTrue(run.canReallowAdd)
        run.written=true
        assertFalse(run.canReallowAdd)
        run.written=false
        run.replay!!.priceVerified=false
        assertFalse(run.canReallowAdd)
        run.replay!!.priceVerified=true
        run.replay!!.locked=true
        assertFalse(run.canReallowAdd)
        val fresh=CompareRun(Store.TB,Store.JD,CompareClock { 0 },emptyList(),0,true).apply {
            accepted=true; clock.switch(); replay=CartReplay("off",false,journal).also { it.priceVerified=true }
        }
        assertFalse(fresh.canReallowAdd) // never reselected: the user chose no auto-add at the start
    }

    @Test fun reauthorizeOpensTheOriginalOneTapPolicyOnce() {
        val run=resumed()
        run.clock.switch()
        val replay=run.replay!!
        assertFalse(run.allowPlainPicker && replay.canAdd)
        replay.reauthorize()
        assertEquals(("near" to true),replay.add to replay.check)
        assertFalse(run.canReallowAdd)
        assertThrows(IllegalArgumentException::class.java) { replay.reauthorize() }
    }
}
