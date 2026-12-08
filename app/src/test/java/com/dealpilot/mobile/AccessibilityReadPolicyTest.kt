package com.dealpilot.mobile

import org.junit.Assert.*
import org.junit.Test

class AccessibilityReadPolicyTest {
    @Test fun searchObservationUsesTighterVisitedAndTimeBudget() {
        val search = AccessibilityReadPolicy.budget(searchObservation = true)
        val general = AccessibilityReadPolicy.budget(searchObservation = false)
        assertEquals(600, search.maxEmitted)
        assertTrue(search.maxVisited < general.maxVisited)
        assertEquals(2500L, search.timeBudgetMs)
        assertNull(general.timeBudgetMs)
    }

    @Test fun offscreenInvisibleSubtreeAtDepthTwoOrMoreIsPruned() {
        // Offscreen ViewPager tab to the right of a 1080x2400 viewport
        assertTrue(AccessibilityReadPolicy.shouldPruneSubtree(
            depth = 2, visibleToUser = false,
            left = 1080, top = 0, right = 2160, bottom = 2400,
            screenWidth = 1080, screenHeight = 2400
        ))
        // Recycled card strictly below viewport
        assertTrue(AccessibilityReadPolicy.shouldPruneSubtree(
            depth = 4, visibleToUser = false,
            left = 0, top = 2450, right = 1080, bottom = 2900,
            screenWidth = 1080, screenHeight = 2400
        ))
    }

    @Test fun rootVisibleOnscreenOrEmptyContainersAreNeverPruned() {
        // Depth < 2 is never pruned
        assertFalse(AccessibilityReadPolicy.shouldPruneSubtree(
            depth = 1, visibleToUser = false,
            left = 1080, top = 0, right = 2160, bottom = 2400,
            screenWidth = 1080, screenHeight = 2400
        ))
        // Visible node is never pruned
        assertFalse(AccessibilityReadPolicy.shouldPruneSubtree(
            depth = 3, visibleToUser = true,
            left = 1080, top = 0, right = 2160, bottom = 2400,
            screenWidth = 1080, screenHeight = 2400
        ))
        // Partially onscreen invisible container is never pruned
        assertFalse(AccessibilityReadPolicy.shouldPruneSubtree(
            depth = 3, visibleToUser = false,
            left = 900, top = 200, right = 1300, bottom = 400,
            screenWidth = 1080, screenHeight = 2400
        ))
        // Empty 0x0 wrapper container is never pruned
        assertFalse(AccessibilityReadPolicy.shouldPruneSubtree(
            depth = 3, visibleToUser = false,
            left = 0, top = 0, right = 0, bottom = 0,
            screenWidth = 1080, screenHeight = 2400
        ))
    }

    @Test fun overlayHideDelayOnlyAppliesWhenOverlayWasAttached() {
        assertFalse(AccessibilityReadPolicy.shouldDelayOverlayHide(hadAttachedOverlay = false))
        assertTrue(AccessibilityReadPolicy.shouldDelayOverlayHide(hadAttachedOverlay = true))
    }
}
