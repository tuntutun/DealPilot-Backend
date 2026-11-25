package com.dealpilot.mobile

import android.content.Intent
import android.view.View
import android.view.ViewGroup
import android.webkit.WebView
import androidx.test.core.app.ActivityScenario
import androidx.test.platform.app.InstrumentationRegistry
import org.junit.Assert.*
import org.junit.Test

/** Exercises real Activity/window creation; a plain JVM test cannot reproduce OEM DecorView behavior. */
class MainActivityLaunchDeviceTest {
    @Test fun coldActivityLaunchAndRecreationAttachTheProductSurface() {
        val instrumentation = InstrumentationRegistry.getInstrumentation()
        val intent = Intent(instrumentation.targetContext, MainActivity::class.java)
            .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_CLEAR_TASK)
        ActivityScenario.launch<MainActivity>(intent).use { scenario ->
            instrumentation.waitForIdleSync()
            scenario.onActivity(::assertAttachedProductSurface)
            scenario.recreate()
            instrumentation.waitForIdleSync()
            scenario.onActivity(::assertAttachedProductSurface)
        }
    }

    private fun assertAttachedProductSurface(activity: MainActivity) {
        assertFalse(activity.isFinishing)
        assertFalse(activity.isDestroyed)
        val content = activity.findViewById<ViewGroup>(android.R.id.content)
        assertTrue("The Activity must have a content root", content.childCount > 0)
        val root = content.getChildAt(0)
        assertTrue("Insets appearance must be applied only to an attached root", root.isAttachedToWindow)
        assertNotNull("The root must have its real window insets controller", root.windowInsetsController)
        assertNotNull("The product WebView must survive startup", findWebView(root))
    }

    private fun findWebView(view: View): WebView? {
        if (view is WebView) return view
        if (view is ViewGroup) for (index in 0 until view.childCount) {
            findWebView(view.getChildAt(index))?.let { return it }
        }
        return null
    }
}
