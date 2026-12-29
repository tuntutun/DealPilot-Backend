package com.dealpilot.mobile

import org.junit.Assert.*
import org.junit.Test

/** Run d82fade8: a JD check interrupted the candidate tap; after the user passed it,
 * only a read-only continuation of that same tap may resume. */
class CheckedVisitTest {
    @Test fun onlyACheckOnTheSentDetailTapCanBeCleared() {
        val v=CandidateVisit()
        v.accepted(ReadAction.DETAIL)
        v.blockForCheck()
        try { v.guard(); fail("blocked") } catch (e:CompareHold) { assertEquals("visit_blocked",e.observation) }
        assertTrue(v.passedCheck())
        v.guard()
        // Still the same sent tap: nothing allows a second dispatch.
        assertTrue(v.detailSent)
        assertFalse(v.passedCheck())
    }

    @Test fun otherBlocksStay() {
        val live=CandidateVisit()
        live.accepted(ReadAction.DETAIL)
        live.block()
        assertFalse(live.passedCheck())
        assertTrue(live.blocked)

        val later=CandidateVisit()
        later.accepted(ReadAction.DETAIL)
        later.blockForCheck()
        later.block()
        assertFalse(later.passedCheck())

        val unsent=CandidateVisit()
        unsent.blockForCheck()
        assertFalse(unsent.passedCheck())

        val panel=CandidateVisit()
        panel.accepted(ReadAction.DETAIL)
        panel.accepted(ReadAction.PANEL)
        panel.blockForCheck()
        assertFalse(panel.passedCheck())

        val reset=CandidateVisit()
        reset.accepted(ReadAction.DETAIL)
        reset.blockForCheck()
        reset.reset()
        assertFalse(reset.checkBlocked)
    }

    @Test fun theJdVerificationStopIsACheckButALiveRoomIsNot() {
        val run=CompareRun(Store.TB,Store.JD,CompareClock { 0 },emptyList(),0,true)
        run.clock.switch()
        assertEquals(Store.JD,run.current)
        run.candidate=org.json.JSONObject().put("id",1)
        run.step=CompareStep.NEXT
        run.visit.accepted(ReadAction.DETAIL)
        ComparePlatformStop.VERIFY.rejectLanding(run)
        assertTrue(run.visit.checkBlocked)
        ComparePlatformStop.LIVE.rejectLanding(run)
        assertFalse(run.visit.checkBlocked)
        assertTrue(run.visit.blocked)
    }
}
