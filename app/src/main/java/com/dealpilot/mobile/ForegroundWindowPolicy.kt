package com.dealpilot.mobile

import org.json.JSONArray

internal data class ObservedWindow(
    val id: Int, val application: Boolean, val focused: Boolean, val active: Boolean, val layer: Int
)

internal object ForegroundWindowPolicy {
    fun select(windows: List<ObservedWindow>): Int? = windows.filter { it.application }
        .maxWithOrNull(compareBy<ObservedWindow> { it.focused }.thenBy { it.active }.thenBy { it.layer })?.id

    /**
     * A higher window at the point receives the input. When the coordinates come
     * from the screenshot (no tree target), an unfocused popup window of the same
     * shop app is what the screenshot showed there and is the intended receiver.
     * Keyboards, system and other apps' overlays always block.
     */
    fun pointCovered(appWindowId: Int, x: Int, y: Int, windows: List<InputWindow>,
                     allowSameAppPopups: Boolean = false): Boolean {
        if (windows.count { it.id == appWindowId } != 1) return true
        return blockingWindows(appWindowId, x, y, windows, allowSameAppPopups).isNotEmpty()
    }

    /** Keep the actual blockers for diagnostics; never discard system or own overlays. */
    fun blockingWindows(appWindowId: Int, x: Int, y: Int, windows: List<InputWindow>,
                        allowSameAppPopups: Boolean = false): List<InputWindow> {
        val base = windows.singleOrNull { it.id == appWindowId } ?: return emptyList()
        return windows.filter { it.id != base.id && it.layer > base.layer &&
            x >= it.left && x < it.right && y >= it.top && y < it.bottom &&
            !(allowSameAppPopups && it.type == APPLICATION_WINDOW && it.packageName != null && it.packageName == base.packageName) }
    }

    /** AccessibilityWindowInfo.TYPE_APPLICATION */
    const val APPLICATION_WINDOW = 1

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

    /**
     * A page is settled when at most a small part of it moved between the two
     * snapshots: an auto-rotating banner or a lottie badge must not block input
     * on an otherwise still page, while a scroll moves nearly every control.
     */
    fun layoutSettled(before: JSONArray, after: JSONArray): Boolean {
        val a = layoutKey(before); val b = layoutKey(after)
        if (a == b) return true
        if (a.isEmpty() || b.isEmpty()) return false
        val remaining = a.groupingBy { it }.eachCount().toMutableMap()
        var common = 0
        for (key in b) {
            val count = remaining[key] ?: 0
            if (count > 0) { remaining[key] = count - 1; common++ }
        }
        val size = maxOf(a.size, b.size)
        val changed = size - common
        // Small trees get no allowance: any move there is the page moving.
        return changed <= size * 12 / 100 && changed <= 24
    }
}

internal data class InputWindow(val id: Int, val layer: Int, val left: Int, val top: Int, val right: Int, val bottom: Int,
                                 val type: Int = 0, val packageName: String? = null)
