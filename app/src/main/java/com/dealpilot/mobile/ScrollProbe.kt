package com.dealpilot.mobile

import android.os.Build
import android.view.accessibility.AccessibilityEvent
import org.json.JSONObject

/**
 * Counts TYPE_VIEW_SCROLLED events after the last swipe gesture.
 *
 * 0.6.0: the Taobao 金额明细 drawer exposed no accessibility nodes, so the
 * server cannot ask whether it can still scroll. This records, for the next
 * observation, whether the system reported any scroll after the gesture and
 * how far (scrollDeltaY needs API 28). Diagnostic only; nothing decides on it yet.
 */
class ScrollProbe {
    private var events = 0
    private var deltaY = 0
    private var lastScrollY: Int? = null
    private var maxScrollY: Int? = null
    private var packageName = ""

    @Synchronized fun reset() {
        events = 0; deltaY = 0; lastScrollY = null; maxScrollY = null; packageName = ""
    }

    @Synchronized fun record(event: AccessibilityEvent) {
        events += 1
        packageName = event.packageName?.toString().orEmpty()
        if (Build.VERSION.SDK_INT >= 28) deltaY += event.scrollDeltaY
        if (event.scrollY >= 0) lastScrollY = event.scrollY
        if (event.maxScrollY > 0) maxScrollY = event.maxScrollY
    }

    @Synchronized fun snapshot(): JSONObject = JSONObject().put("events", events).put("delta_y", deltaY)
        .put("scroll_y", lastScrollY ?: JSONObject.NULL).put("max_scroll_y", maxScrollY ?: JSONObject.NULL)
        .put("package", packageName)
}
