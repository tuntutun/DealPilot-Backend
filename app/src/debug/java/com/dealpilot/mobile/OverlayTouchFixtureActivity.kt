package com.dealpilot.mobile

import android.app.Activity
import android.os.Bundle
import android.widget.FrameLayout

/** Debug-only touch host. It never starts the workbench, task service or shopping workflow. */
class OverlayTouchFixtureActivity : Activity() {
    lateinit var surface: FrameLayout
        private set

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        window.setDecorFitsSystemWindows(false)
        surface = FrameLayout(this)
        setContentView(surface)
    }
}
