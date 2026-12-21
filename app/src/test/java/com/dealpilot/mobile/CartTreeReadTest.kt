package com.dealpilot.mobile

import android.view.accessibility.AccessibilityNodeInfo
import kotlinx.coroutines.runBlocking
import org.junit.Assert.*
import org.junit.Test

class CartTreeReadTest {
    private fun timeout(read:CartTreeRead,ms:Long) {
        try { read.check(ms,19); fail("partial tree") }
        catch (e:CompareHold) {
            assertEquals("tree_timeout",e.observation)
            assertTrue(read.summary().contains("timeout=true"))
        }
    }

    @Test fun prefetchOnlyOnSupportedDevicesAndUseOneDescendantStrategy() {
        assertEquals(0,CartTreeRead("entry",32).prefetch)
        for (api in listOf(33,36)) {
            assertEquals(AccessibilityNodeInfo.FLAG_PREFETCH_DESCENDANTS_DEPTH_FIRST or
                AccessibilityNodeInfo.FLAG_PREFETCH_SIBLINGS or AccessibilityNodeInfo.FLAG_PREFETCH_UNINTERRUPTIBLE,
                CartTreeRead("entry",api).prefetch)
        }
    }

    @Test fun aLargeAdvancingTreeCanFinishTheSameWalk() {
        val read=CartTreeRead("before_ocr",36)
        for (i in 1..380) {
            read.child(8L,false)
            read.check(i*8L,i/2)
        }
        assertTrue(read.summary().contains("phase=before_ocr ms=3040 reads=380 nodes=190"))
        assertTrue(read.summary().contains("timeout=false"))
        timeout(read,4800)
    }

    @Test fun noExtensionForBlockedOrNullChildReads() {
        val stalled=CartTreeRead("row",36)
        repeat(40) { stalled.child(20,false) }
        stalled.child(1600,false)
        timeout(stalled,2400)
        val missing=CartTreeRead("row",36)
        repeat(120) { missing.child(20,true) }
        timeout(missing,2400)
    }

    @Test fun d01d6cd0fcDoesNotStartAnotherFullWalkWhenOnlyOneSecondRemains() = runBlocking {
        for (phase in listOf("entry","row")) {
            var calls=0
            var now=0L
            val log=mutableListOf<String>()
            try {
                awaitCartRead<Boolean>(phase,{now},{log+=it},{now+=120},hint="not in cart") {
                    calls++
                    now+=2490
                    throw CompareHold("native read timeout","tree_timeout")
                }
                fail("missing timeout")
            } catch (e:CompareHold) {
                assertEquals("native read timeout",e.hint)
                assertEquals("cart_timeout_"+phase,e.observation)
            }
            assertEquals(2,calls)
            assertEquals(5100,now)
            assertEquals(2,log.count { it.contains("issue=tree_timeout") })
        }
    }

    @Test fun aTransientStallCanRecoverAndAnOlderTimeoutCannotHideANewFailure() = runBlocking {
        var now=0L
        val value=awaitCartRead("entry",{now},{},{now+=120},hint="missing") {
            if (now==0L) {
                now+=2480
                throw CompareHold("slow","tree_timeout")
            }
            true
        }
        assertTrue(value)
        now=0L
        try {
            awaitCartRead<Boolean>("row",{now},{},{now+=120},hint="row missing") {
                if (now==0L) {
                    now+=2480
                    throw CompareHold("slow","tree_timeout")
                }
                now+=1000
                null
            }
            fail("missing row")
        } catch (e:CompareHold) { assertEquals("row missing",e.hint) }
    }
}
