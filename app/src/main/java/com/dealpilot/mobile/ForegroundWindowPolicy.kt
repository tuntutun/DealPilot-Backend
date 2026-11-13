package com.dealpilot.mobile

internal data class ObservedWindow(
    val id: Int, val application: Boolean, val focused: Boolean, val active: Boolean, val layer: Int
)

internal object ForegroundWindowPolicy {
    fun select(windows: List<ObservedWindow>): Int? = windows.filter { it.application }
        .maxWithOrNull(compareBy<ObservedWindow> { it.focused }.thenBy { it.active }.thenBy { it.layer })?.id

    fun pointCovered(appWindowId: Int, x: Int, y: Int, windows: List<InputWindow>): Boolean {
        val base = windows.singleOrNull { it.id == appWindowId } ?: return true
        return windows.any { it.id != base.id && it.layer > base.layer &&
            x >= it.left && x < it.right && y >= it.top && y < it.bottom }
    }
}

internal data class InputWindow(val id: Int, val layer: Int, val left: Int, val top: Int, val right: Int, val bottom: Int)
