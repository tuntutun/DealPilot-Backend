package com.dealpilot.mobile

import org.junit.Assert.assertEquals
import org.junit.Test

class CompareRibbonTest {
    @Test fun stateFollowsTheExecutingPlatformAndVerifiedQuotes() {
        val run=CompareRun(Store.JD,Store.TB,CompareClock { 0 },emptyList(),0,true)
        fun verify(a:LogoState,b:LogoState) {
            val state=CompareRibbon.from(run)
            assertEquals(a,state.source)
            assertEquals(b,state.target)
        }
        verify(LogoState.ACTIVE,LogoState.WAITING)
        run.pause="暂停"
        verify(LogoState.WAITING,LogoState.WAITING)
        run.pause=""
        run.clock.switch()
        verify(LogoState.WAITING,LogoState.ACTIVE)
        run.first=Quote(CartTarget("店铺","跑鞋",listOf("白色"),1),1234,1L)
        verify(LogoState.DONE,LogoState.ACTIVE)
        run.interrupted=true
        verify(LogoState.DONE,LogoState.WAITING)
        assertEquals(LogoState.WAITING,CompareRibbon.from(run,true).target)
    }
}
