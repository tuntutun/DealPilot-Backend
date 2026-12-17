package com.dealpilot.mobile

import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.runBlocking
import org.json.JSONArray
import org.json.JSONObject
import org.junit.Assert.*
import org.junit.Test

class CompareCaptureTest {
    private fun app(id:Int, owner:String?, focused:Boolean=true)=JSONObject().put("id",id)
        .put("package",owner).put("type",1).put("focused",focused).put("active",focused).put("layer",id)

    private fun state(vararg apps:JSONObject)=JSONObject().put("screenReady",true).put("windows",JSONArray(apps.toList()))

    private fun rejected(expected:String, check:()->Unit) {
        try { check(); fail("accepted unstable foreground") }
        catch (hold:CompareHold) { assertEquals(expected,hold.observation) }
    }

    @Test fun discardTheCartTreeWhenTheSkuSheetOwnsANewWindow() {
        for (site in listOf(Store.TB,Store.JD)) {
            val cart=app(34,site.pkg,false)
            val sheet=app(35,site.pkg)
            val changing=state(cart,sheet)
            rejected("window_switch") { CompareForeground.snapshot(site,34,changing) }
            rejected("window_switch") { CompareForeground.verify(site,34,null,null) }
            rejected("window_switch") { CompareForeground.snapshot(site,34,state()) }
            rejected("window_switch") { CompareForeground.snapshot(site,34,state(app(34,null))) }
            CompareForeground.snapshot(site,35,changing)
            CompareForeground.snapshot(site,34,state(app(34,site.pkg)))
        }
    }

    @Test fun aDifferentAppSplitScreenOrLockedPhoneCannotTriggerAutomaticRetries() {
        val owner=app(34,Store.TB.pkg)
        rejected("") { CompareForeground.verify(Store.TB,34,35,Store.JD.pkg) }
        rejected("") { CompareForeground.snapshot(Store.TB,34,state(owner,app(8,"other",false))) }
        rejected("") { CompareForeground.snapshot(Store.TB,34,state(owner).put("screenReady",false)) }
    }

    @Test fun screenshotRetryIsBoundedAndClassified() = runBlocking {
        val trace=mutableListOf<String>()
        val waits=mutableListOf<Long>()
        val result=captureWithRetry({trace+=it},{waits+=it}) { n ->
            if (n<3) throw CompareCaptureFailure(CompareCaptureFault.fromCode(if(n==1) 3 else 1))
            "stable"
        }
        assertEquals("stable",result)
        assertEquals(listOf(420L,700L),waits)
        assertTrue(trace.first().contains("rate_limit"))
        assertTrue(trace[1].contains("internal"))
        assertTrue(trace.last().contains("recovered"))
        for (code in listOf(1,2,3,4,5,6,-1,999)) {
            var calls=0
            try {
                captureWithRetry<Unit>({},{}) {
                    calls++
                    throw CompareCaptureFailure(CompareCaptureFault.fromCode(code))
                }
                fail("unexpected success")
            } catch (hold:CompareHold) {
                assertEquals("",hold.observation)
                assertEquals(when(code) { 1,3 -> 3; -1 -> 2; else -> 1 },calls)
                if (code==2) assertTrue("权限" in hold.hint)
                if (code==6) assertTrue("禁止截图" in hold.hint)
            }
        }
    }

    @Test fun aCancelledJobOrChangedWindowIsNeverConsumedByScreenshotRetry() = runBlocking {
        var calls=0
        try {
            captureWithRetry<Unit>({},{throw CancellationException()}) {
                calls++
                throw CompareCaptureFailure(CompareCaptureFault.TIMEOUT)
            }
            fail("lost cancellation")
        } catch (_:CancellationException) { assertEquals(1,calls) }
        try {
            captureWithRetry<Unit>({},{}) {
                calls++
                CompareForeground.switching()
            }
            fail("captured after window change")
        } catch (e:CompareHold) {
            assertEquals("window_switch",e.observation)
            assertEquals(2,calls)
        }
    }
}
