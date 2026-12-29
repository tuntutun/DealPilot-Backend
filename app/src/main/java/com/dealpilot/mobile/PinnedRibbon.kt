package com.dealpilot.mobile

import android.view.accessibility.AccessibilityWindowInfo

/** One live DP progress window (bar or minimized orb). Never grant exemptions based on the package alone. */
internal data class PinnedRibbon(val id: Int, val bounds: Box) {
    fun owns(layer: CompareLayer): Boolean =
        id >= 0 && layer.id == id && layer.source == CoverSource.OWN &&
            layer.type == AccessibilityWindowInfo.TYPE_SYSTEM && bounds.contains(layer.box)

    /** Use the smallest downward displacement that clears the whole gesture. */
    fun offset(target: Box?, gap: Int, available: Int): Int? {
        if (target == null || !bounds.overlaps(target)) return 0
        return (target.bottom - bounds.top + gap).takeIf { it in 1..available }
    }
}

/** A separate app-window image has no DP pixels. A real action still has to clear
 * the entire control or gesture path. The full-display path always keeps every mask. */
internal fun CompareMask.excludingRibbon(ribbon: PinnedRibbon?, target: Box? = null): CompareMask {
    if (ribbon == null || target != null && ribbon.bounds.overlaps(target)) return this
    return copy(layers = layers.filterNot(ribbon::owns))
}

/** One instance per running comparison. Keep the window mounted across reads and
 * ordinary actions. A display fallback can occur after a failed window capture. */
internal class RibbonVisibility(
    private val position: (Box?) -> Boolean,
    private val restore: () -> Unit,
    private val hide: (Boolean) -> Unit
) {
    private var hidden = false

    fun prepare(target: Box? = null) {
        if (!position(target)) hideForDisplay()
    }

    fun hideForDisplay(): Boolean {
        if (hidden) return false
        hidden = true
        hide(true)
        return true
    }

    fun finish() {
        if (hidden) {
            hidden = false
            hide(false)
        } else restore()
    }
}
