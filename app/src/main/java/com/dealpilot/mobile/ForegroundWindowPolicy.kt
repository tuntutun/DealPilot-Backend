package com.dealpilot.mobile

import org.json.JSONArray

internal data class ObservedWindow(
    val id: Int, val application: Boolean, val focused: Boolean, val active: Boolean, val layer: Int
)

internal data class WindowBox(val left: Int, val top: Int, val right: Int, val bottom: Int)

internal object ForegroundWindowPolicy {
    fun select(windows: List<ObservedWindow>): Int? = windows.filter { it.application }
        .maxWithOrNull(compareBy<ObservedWindow> { it.focused }.thenBy { it.active }.thenBy { it.layer })?.id

    fun pointCovered(appWindowId: Int, x: Int, y: Int, windows: List<InputWindow>): Boolean {
        val base = windows.singleOrNull { it.id == appWindowId } ?: return true
        return windows.any { it.id != base.id && it.layer > base.layer &&
            x >= it.left && x < it.right && y >= it.top && y < it.bottom }
    }

    /**
     * DealPilot's own status overlay is made untouchable and invisible before
     * every capture and dispatch, so it is never evidence of an obstruction.
     * Other accessibility overlays (for example another service's floating
     * button) keep counting as real obstructions.
     */
    fun isOwnOverlay(type: Int, box: WindowBox, overlayType: Int, own: WindowBox?): Boolean =
        own != null && type == overlayType && box == own

    /**
     * Layout identity of a native snapshot: which controls exist and where.
     * Text is excluded so countdowns and price tickers do not count as motion;
     * scrolling, flinging and page loading move or replace controls and do.
     */
    fun layoutKey(targets: JSONArray): List<String> = (0 until targets.length()).map { index ->
        val node = targets.getJSONObject(index)
        val box = node.getJSONObject("bounds")
        listOf(node.optString("resourceId"), node.optString("className"), box.optInt("left"), box.optInt("top"),
            box.optInt("right"), box.optInt("bottom")).joinToString("|")
    }

    fun sameLayout(before: JSONArray, after: JSONArray): Boolean = layoutKey(before) == layoutKey(after)
}

internal data class InputWindow(val id: Int, val layer: Int, val left: Int, val top: Int, val right: Int, val bottom: Int)
