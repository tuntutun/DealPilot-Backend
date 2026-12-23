package com.dealpilot.mobile

import org.junit.Assert.*
import org.junit.Test

class JdOverlayScrollTest {
    private val screen=Box(0,0,1280,2772)
    private val bubble=CompareLayer(4606,3,CoverSource.SYSTEM,Box(1123,494,1280,651))
    private val original=CompareMask(screen,listOf(bubble))
    private val moved=CompareMask(screen,listOf(bubble.copy(box=Box(1123,1644,1280,1801))))

    private fun accepts(pkg:String="com.android.systemui",window:Int=4606,dx:Int=0,dy:Int=1,
                        at:Long=1380,now:Long=1401,previous:CompareMask=original,
                        fresh:CompareMask?=moved,foreground:Int=4648):Boolean =
        JdOverlayScroll(4648,previous,1000).matches(pkg,window,dx,dy,at,now) { main ->
            fresh.takeIf { foreground==main }
        }

    @Test fun e0ed172ca0SeparateSystemShortcutDoesNotProveFeedMotion() {
        // 401ms after the screenshot. The log captured both positions and
        // window IDs. The event package must independently identify the OS.
        assertTrue(accepts())
        assertTrue(accepts(pkg="android",fresh=original))
        assertTrue(moved.covers(Box(1180,1700,1181,1701)))
        assertFalse(accepts(foreground=4649))
        assertFalse(accepts(fresh=null))
        assertFalse(accepts(fresh=moved.copy(pane=Box(0,0,1280,2700))))
    }

    @Test fun noExemptionForAppScrollUnidentifiedOrLateEvents() {
        for (pkg in listOf(Store.JD.pkg,Store.TB.pkg,"","third.party")) assertFalse(accepts(pkg=pkg))
        assertFalse(accepts(window=4648))
        assertFalse(accepts(window=4607))
        assertFalse(accepts(dx=1))
        assertFalse(accepts(dy=22))
        assertFalse(accepts(at=999,now=1001))
        assertFalse(accepts(at=1500))
        assertFalse(accepts(at=1100))
        assertFalse(accepts(at=2700,now=2702))
    }

    @Test fun requiresAnUnambiguousSmallSystemLayerBeforeAndAfter() {
        val bad=listOf(emptyList(),listOf(bubble,bubble),listOf(bubble.copy(id=4607)),
            listOf(bubble.copy(type=1)),listOf(bubble.copy(source=CoverSource.OTHER)),
            listOf(bubble.copy(source=CoverSource.OWN)),listOf(bubble.copy(source=CoverSource.KEYBOARD)),
            listOf(bubble.copy(box=screen)),listOf(bubble.copy(box=Box(0,0,1280,56))),
            listOf(bubble.copy(box=Box(456,494,613,651))))
        for (layers in bad) {
            val mask=CompareMask(screen,layers)
            assertFalse(accepts(previous=mask))
            assertFalse(accepts(fresh=mask))
        }
    }
}
