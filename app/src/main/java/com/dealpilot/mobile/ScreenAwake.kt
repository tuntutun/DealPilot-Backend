package com.dealpilot.mobile

import android.content.Context
import android.graphics.PixelFormat
import android.view.Gravity
import android.view.View
import android.view.WindowManager

/**
 * Keeps the display on while the workflow is driving the phone. Model requests
 * take up to 45 s without any input, longer than a common screen timeout; a
 * dark or locked screen would end the task. The window is 1 px, transparent,
 * not touchable and not focusable, so it neither receives input nor shows in
 * screenshots, and it is removed as soon as the task stops or waits for the user.
 */
internal class ScreenAwake(private val context: Context) {
    private val manager = context.getSystemService(Context.WINDOW_SERVICE) as WindowManager
    private var view: View? = null
    private val params = WindowManager.LayoutParams(1, 1,
        WindowManager.LayoutParams.TYPE_ACCESSIBILITY_OVERLAY,
        WindowManager.LayoutParams.FLAG_NOT_FOCUSABLE or WindowManager.LayoutParams.FLAG_NOT_TOUCHABLE or
            WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON,
        PixelFormat.TRANSLUCENT).apply { gravity = Gravity.TOP or Gravity.LEFT; x = 0; y = 0 }

    fun hold(active: Boolean) {
        if (active && view == null) {
            val created = View(context)
            runCatching { manager.addView(created, params) }.onSuccess { view = created }
        } else if (!active) release()
    }

    fun release() {
        view?.let { runCatching { manager.removeViewImmediate(it) } }
        view = null
    }
}
