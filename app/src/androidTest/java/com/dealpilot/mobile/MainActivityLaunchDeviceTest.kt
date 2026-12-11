package com.dealpilot.mobile

import android.content.Intent
import android.content.pm.ActivityInfo
import android.content.res.Configuration
import android.view.View
import android.view.ViewGroup
import android.webkit.WebView
import androidx.test.core.app.ActivityScenario
import androidx.test.platform.app.InstrumentationRegistry
import org.junit.Assert.*
import org.junit.Test
import java.util.concurrent.CountDownLatch
import java.util.concurrent.TimeUnit
import java.util.concurrent.atomic.AtomicReference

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

    @Test fun rotationKeepsTheLiveDocumentDraftAndScrollPosition() {
        val instrumentation = InstrumentationRegistry.getInstrumentation()
        val intent = Intent(instrumentation.targetContext, MainActivity::class.java)
            .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_CLEAR_TASK)
        ActivityScenario.launch<MainActivity>(intent).use { scenario ->
            waitUntil(scenario) { activity -> findWebView(activity.findViewById(android.R.id.content))?.url?.startsWith(ServerConfig.DEFAULT_URL) == true }
            waitForDocument(scenario)
            val web = AtomicReference<WebView>()
            scenario.onActivity { web.set(findWebView(it.findViewById(android.R.id.content))) }
            // This state belongs to the live document, not history or a server response.
            assertEquals("true", javascript(scenario, """(() => {
                window.rotationProbe = { draft: '只要 256G', cursor: 17 };
                const node = document.createElement('div'); node.id = 'rotation-probe';
                node.style.cssText = 'position:fixed;height:80px;width:80px;overflow:auto;left:0;top:0;z-index:999999';
                node.innerHTML = '<div style="height:800px">旋转测试</div>';
                document.body.appendChild(node); node.scrollTop = 123;
                return true;
            })()"""))
            for ((requested, actual) in listOf(
                ActivityInfo.SCREEN_ORIENTATION_LANDSCAPE to Configuration.ORIENTATION_LANDSCAPE,
                ActivityInfo.SCREEN_ORIENTATION_PORTRAIT to Configuration.ORIENTATION_PORTRAIT)) {
                scenario.onActivity { it.requestedOrientation = requested }
                waitUntil(scenario) { it.resources.configuration.orientation == actual }
                scenario.onActivity { assertSame("Rotation must resize the same WebView", web.get(), findWebView(it.findViewById(android.R.id.content))) }
                assertEquals("true", javascript(scenario, "window.rotationProbe?.draft === '只要 256G' && window.rotationProbe.cursor === 17 && document.getElementById('rotation-probe')?.scrollTop === 123"))
            }
        }
    }

    @Test fun activityRecreationRestoresTheCurrentLocalRoute() {
        val instrumentation = InstrumentationRegistry.getInstrumentation()
        val intent = Intent(instrumentation.targetContext, MainActivity::class.java)
            .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_CLEAR_TASK)
        ActivityScenario.launch<MainActivity>(intent).use { scenario ->
            waitUntil(scenario) { findWebView(it.findViewById(android.R.id.content))?.url?.startsWith(ServerConfig.DEFAULT_URL) == true }
            waitForDocument(scenario)
            javascript(scenario, "history.replaceState(null, '', '#home?task=rotation-probe'); true")
            scenario.recreate()
            waitUntil(scenario) { findWebView(it.findViewById(android.R.id.content))?.url?.endsWith("#home?task=rotation-probe") == true }
        }
    }

    private fun waitForDocument(scenario: ActivityScenario<MainActivity>) {
        repeat(100) {
            if (javascript(scenario, "document.readyState === 'complete'") == "true") return
            Thread.sleep(100)
        }
        fail("The local page did not finish loading")
    }

    private fun javascript(scenario: ActivityScenario<MainActivity>, script: String): String? {
        val latch = CountDownLatch(1)
        val result = AtomicReference<String>()
        scenario.onActivity { activity ->
            findWebView(activity.findViewById(android.R.id.content))!!.evaluateJavascript(script) { result.set(it); latch.countDown() }
        }
        assertTrue("JavaScript callback must complete", latch.await(5, TimeUnit.SECONDS))
        return result.get()
    }

    private fun waitUntil(scenario: ActivityScenario<MainActivity>, ready: (MainActivity) -> Boolean) {
        val deadline = System.nanoTime() + TimeUnit.SECONDS.toNanos(20)
        while (System.nanoTime() < deadline) {
            var done = false
            scenario.onActivity { done = ready(it) }
            if (done) return
            Thread.sleep(100)
        }
        fail("Activity did not reach the expected viewport or local route")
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
