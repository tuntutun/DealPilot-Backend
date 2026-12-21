package com.dealpilot.mobile

import org.json.JSONObject
import org.junit.Assert.*
import org.junit.Test

class ComparePlatformSafetyTest {
    private val jd=Store.JD
    private val safety=ComparePlatformSafety()
    private val risk="com.jingdong.app.mall.bundle.jdrhsdk.JDRiskHandleActivity"
    private fun change(name:String) = safety.changed(jd.pkg,name)
    private fun blocked(reason:ComparePlatformStop) {
        assertEquals(reason,safety.current(jd))
        assertEquals(reason.code,assertThrows(CompareHold::class.java) { safety.check(jd) }.observation)
    }

    // D001 b57e300bcc. The nested product view must never turn a live-room
    // transition into an accepted candidate, even if verification is brief.
    @Test fun returningFromLiveRoomDoesNotReplayTheFirstCandidate() {
        val run=CompareRun(Store.TB,jd,CompareClock { 0L },emptyList(),0,true)
        run.clock.switch()
        run.step=CompareStep.NEXT
        run.candidate=JSONObject().put("id",6)
        run.visit.accepted(ReadAction.DETAIL)
        val live=requireNotNull(change("VideoLiveRoomActivity"))
        live.rejectLanding(run)
        blocked(ComparePlatformStop.LIVE)
        run.pause=live.hint
        change("ProductDetailPopActivity")
        blocked(ComparePlatformStop.LIVE)
        val verify=requireNotNull(change(risk))
        assertTrue(verify.replaces(run.pause,false,false))
        run.pause=verify.hint
        blocked(ComparePlatformStop.VERIFY)
        change("ProductDetailPopActivity")
        blocked(ComparePlatformStop.VERIFY)
        change("VideoLiveRoomActivity")
        blocked(ComparePlatformStop.LIVE)
        change("ProductListActivity")
        assertNull(safety.current(run))
        assertEquals(verify.hint,run.pause)
        assertTrue(run.visit.detailSent)
        assertEquals("visit_blocked",assertThrows(CompareHold::class.java) { run.visit.guard() }.observation)
    }

    @Test fun riskOverrulesScrollButCannotReplacePendingOperationOrRecoveryInstructions() {
        val verify=requireNotNull(change(risk))
        assertTrue(verify.replaces("页面发生滚动，请确认位置后继续",false,false))
        assertTrue(verify.replaces("请打开京东的对应页面再继续",false,false))
        assertFalse(verify.replaces(verify.hint,false,false))
        assertFalse(verify.replaces("请核对本次操作",false,true))
        assertFalse(verify.replaces("请核对旧连接",true,false))
        assertFalse(ComparePlatformStop.LIVE.replaces(verify.hint,false,false))
    }

    @Test fun onlyObservedJdActivitiesMayBlockAndClearTheJdInterlock() {
        for (other in listOf(Store.TB,Store.TM)) {
            assertNull(safety.changed(other.pkg,risk))
            assertNull(safety.changed(other.pkg,"VideoLiveRoomActivity"))
        }
        assertNull(change("NotJDRiskHandleActivity"))
        assertNull(change("ProductDetailPopActivity"))
        safety.check(jd)
        change(risk)
        safety.changed(Store.TB.pkg,"MainFrameActivity")
        safety.changed(null,"ProductListActivity")
        change("android.widget.FrameLayout")
        safety.changed(jd.pkg,null)
        blocked(ComparePlatformStop.VERIFY)
        safety.check(Store.TB)
        safety.check(Store.TM)
        change("com.jingdong.app.mall.MainFrameActivity")
        safety.check(jd)
    }

    @Test fun verificationCoversBothSidesOfTheLaunchTransitionWithoutPoisoningAnUnopenedCandidate() {
        change(risk)
        for ((source,target) in listOf(Store.TB to jd,jd to Store.TB)) {
            val run=CompareRun(source,target,CompareClock { 0L },emptyList(),0,true)
            run.step=CompareStep.OPEN
            assertEquals(ComparePlatformStop.VERIFY,safety.current(run))
            run.clock.switch()
            assertEquals(ComparePlatformStop.VERIFY,safety.current(run))
            ComparePlatformStop.VERIFY.rejectLanding(run)
            assertFalse(run.visit.blocked)
        }
        change("com.jd.lib.cart.taro.CartTranslucentTaroActivity")
        safety.check(jd)
    }
}
