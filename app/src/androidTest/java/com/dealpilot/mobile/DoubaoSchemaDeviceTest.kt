package com.dealpilot.mobile

import androidx.test.platform.app.InstrumentationRegistry
import org.json.JSONArray
import org.json.JSONObject
import org.junit.Assert.*
import org.junit.Assume.assumeTrue
import org.junit.Test
import java.io.File

/** Explicit opt-in: uses the configured model, synthetic data, and no phone actions. */
class DoubaoSchemaDeviceTest {
    @Test fun configuredModelCanReadAnImageThenProduceAStrictTextResult() {
        assumeTrue(InstrumentationRegistry.getArguments().getString("liveModel") == "true")
        val context = InstrumentationRegistry.getInstrumentation().targetContext
        val vault = SecretVault(context)
        val configFile = File(context.filesDir, "model-config-import.json")
        if (InstrumentationRegistry.getArguments().getString("configureModel") == "true") {
            try {
                val config = JSONObject(configFile.readText())
                vault.save(ModelConfig(config.getString("endpoint"), config.getString("model"), config.getString("apiKey")))
            } finally { configFile.delete() }
        }
        NativeBridge(context, vault).checkModel(vault.load())
        val report = JSONObject(File(context.filesDir, "model-check.json").readText())
        assertTrue(report.getBoolean("ok"))
        assertEquals("json_schema", report.getString("output_mode"))
        assertTrue(report.getBoolean("strict"))
    }

    @Test fun configuredModelAcceptsThePublishedRoleContracts() {
        assumeTrue(InstrumentationRegistry.getArguments().getString("liveModel") == "true")
        val context = InstrumentationRegistry.getInstrumentation().targetContext
        // Cases are generated from the pinned Python contracts, not duplicated here.
        val cases = JSONArray(File(context.filesDir, "schema-smoke-cases.json").readText())
        assertTrue(cases.length() > 0)
        val bridge = NativeBridge(context, SecretVault(context))
        val report = JSONArray()
        for (i in 0 until cases.length()) {
            val input = cases.getJSONObject(i)
            val result = JSONObject(bridge.request("model", input.toString()))
            report.put(JSONObject().put("name", input.getString("request_id")).put("response", result))
            File(context.filesDir, "schema-smoke-report.json").writeText(report.toString())
            assertTrue(input.getString("request_id") + ": " + result.optString("message"), result.optBoolean("ok"))
            assertEquals("structure", result.getString("response_mode"))
            JSONObject(result.getString("content"))
        }
    }
}
