package com.dealpilot.mobile

import org.junit.Assert.*
import org.junit.Test

class OverlayOrbMotionTest {
    @Test fun collisionClosesGapThenReleasesAndLoopsWithoutJump() {
        assertEquals(22f, OverlayOrbMotion.gap(.28), .01f)
        assertTrue(OverlayOrbMotion.gap(.35) > 60f)
        assertEquals(OverlayOrbMotion.gap(0.0), OverlayOrbMotion.gap(1.0), .001f)
        assertEquals(360f, OverlayOrbMotion.dotFrames.last() - OverlayOrbMotion.dotFrames.first(), .01f)
    }
    @Test fun neitherObjectReversesOrCrossesTheOther() {
        for (i in 1..100) {
            assertTrue(OverlayOrbMotion.barFrames[i] > OverlayOrbMotion.barFrames[i-1])
            assertTrue(OverlayOrbMotion.dotFrames[i] > OverlayOrbMotion.dotFrames[i-1])
            assertTrue(OverlayOrbMotion.dotFrames[i] - OverlayOrbMotion.barFrames[i] >= 21.9f)
        }
    }
}
