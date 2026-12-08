package com.dealpilot.mobile

/**
 * Bounds native accessibility tree traversal so heavy shop feeds cannot stall
 * the main thread on thousands of offscreen or hidden child IPC reads.
 */
internal object AccessibilityReadPolicy {
    data class TraversalBudget(
        val maxEmitted: Int,
        val maxVisited: Int,
        val timeBudgetMs: Long?
    )

    fun budget(searchObservation: Boolean): TraversalBudget =
        if (searchObservation) TraversalBudget(maxEmitted = 600, maxVisited = 1600, timeBudgetMs = 2500L)
        else TraversalBudget(maxEmitted = 600, maxVisited = 2400, timeBudgetMs = null)

    /**
     * Prune only explicitly invisible subtrees whose measured bounds lie
     * strictly outside the visible screen (e.g., offscreen ViewPager tabs or
     * recycled horizontal cards). Root/top wrappers and empty-bounds wrappers
     * are never pruned because Android containers can report 0x0 while children
     * remain visible.
     */
    fun shouldPruneSubtree(
        depth: Int,
        visibleToUser: Boolean,
        left: Int,
        top: Int,
        right: Int,
        bottom: Int,
        screenWidth: Int,
        screenHeight: Int
    ): Boolean {
        if (depth < 2 || visibleToUser || screenWidth <= 0 || screenHeight <= 0) return false
        if (right <= left || bottom <= top) return false
        return right <= 0 || left >= screenWidth || bottom <= 0 || top >= screenHeight
    }

    /** Skip the initial 80 ms settle sleep when the overlay was already detached. */
    fun shouldDelayOverlayHide(hadAttachedOverlay: Boolean): Boolean = hadAttachedOverlay
}
