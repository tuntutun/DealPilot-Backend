package com.dealpilot.mobile

import org.junit.Assert.*
import org.junit.Test

class ForegroundWindowPolicyTest {
    @Test fun systemAccessibilityShortcutBlocksTheActualOfferTap() {
        val windows = listOf(InputWindow(2807, 0, 0, 0, 1280, 2772), InputWindow(2748, 3, 1123, 1659, 1280, 1816))
        assertTrue(ForegroundWindowPolicy.pointCovered(2807, 1198, 1697, windows))
        assertFalse(ForegroundWindowPolicy.pointCovered(2807, 1000, 1697, windows))
        assertTrue(ForegroundWindowPolicy.pointCovered(-1, 1000, 1697, windows))
    }
    @Test fun activeAccessibilityOverlayDoesNotReplaceTheFocusedShop() {
        assertEquals(10, ForegroundWindowPolicy.select(listOf(
            ObservedWindow(10, true, true, false, 0),
            ObservedWindow(20, false, false, true, 5)
        )))
    }
    @Test fun keyboardAndSystemWindowsDoNotBecomeShopEvidence() {
        assertEquals(10, ForegroundWindowPolicy.select(listOf(
            ObservedWindow(10, true, false, false, 0),
            ObservedWindow(20, false, true, true, 8)
        )))
    }
    @Test fun workbenchAsRealForegroundIsPreserved() {
        assertEquals(30, ForegroundWindowPolicy.select(listOf(
            ObservedWindow(10, true, false, false, 0),
            ObservedWindow(30, true, true, true, 1)
        )))
    }
    @Test fun onlyOverlayNeverFallsBackToAnAppRoot() {
        assertNull(ForegroundWindowPolicy.select(listOf(ObservedWindow(20, false, true, true, 8))))
    }
}
