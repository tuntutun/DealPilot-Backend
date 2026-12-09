package com.dealpilot.mobile

import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test

class OverlayPanelPlacementTest {
    @Test fun edgeTabSharesThePanelCenterBeforeAndAfterDragging() {
        for(y in listOf(32,180,480)) {
            val panel=OverlayOrbLayout.Box(24,y,328,116)
            val tab=OverlayPanelPlacement.bookmark(panel,-4,48,68)
            assertEquals(panel.y+panel.height/2,tab.y+tab.height/2)
            assertEquals(-4,tab.x)
        }
    }
    @Test fun horizontalDragStaysWherePlacedUntilItHitsTheViewport() {
        assertEquals(30,OverlayPanelPlacement.clamp(30,90,328,116,390,8,32,700).x)
        assertEquals(8,OverlayPanelPlacement.clamp(-100,90,328,116,390,8,32,700).x)
        assertEquals(54,OverlayPanelPlacement.clamp(500,90,328,116,390,8,32,700).x)
    }
    @Test fun rotationAndLargeTextClampThePanelAndKeepTheTabVisible() {
        val panel=OverlayPanelPlacement.clamp(700,800,328,160,390,8,32,500)
        val tab=OverlayPanelPlacement.bookmark(panel,-4,48,68)
        assertEquals(54,panel.x);assertEquals(500,panel.y)
        assertTrue(tab.y>=panel.y);assertTrue(tab.y+tab.height<=panel.y+panel.height)
    }
}
