package com.dealpilot.mobile

import androidx.test.platform.app.InstrumentationRegistry
import org.json.JSONObject
import org.junit.Assert.*
import org.junit.Test
import java.net.HttpURLConnection
import java.net.URL

class KernelDeviceTest {
    @Test fun currentPcKernelRunsEntirelyOnThePhone() {
        val context = InstrumentationRegistry.getInstrumentation().targetContext
        val controller = (context.applicationContext as MobileApplication).controller
        val url = controller.start()
        val result = JSONObject(controller.selfCheck())
        assertTrue(result.getBoolean("ok"))
        assertFalse(result.getBoolean("desktop_required"))
        assertTrue(result.getJSONObject("accessibility").getBoolean("registered"))
        assertEquals(403, result.getInt("loopback_without_session"))
        assertEquals(200, result.getInt("loopback_with_session"))
        val manifest = JSONObject(context.assets.open("manifest.json").bufferedReader().use { it.readText() })
        assertEquals(manifest.getJSONObject("component_commits").getString("algorithm"),
            result.getJSONObject("deployment").getString("algorithm_commit"))
        val unauthorized = URL("$url/api/deployment").openConnection() as HttpURLConnection
        assertEquals(403, unauthorized.responseCode)
        unauthorized.disconnect()
        val allowed = URL("$url/api/deployment").openConnection() as HttpURLConnection
        allowed.setRequestProperty("Cookie", "dp_mobile_session=${controller.token}")
        assertEquals(200, allowed.responseCode)
        val deployment = JSONObject(allowed.inputStream.bufferedReader().readText())
        assertEquals("ANDROID", deployment.getString("platform"))
        assertFalse(deployment.getBoolean("desktop_required"))
        allowed.disconnect()
    }
}
