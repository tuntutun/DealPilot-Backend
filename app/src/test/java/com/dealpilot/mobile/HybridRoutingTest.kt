package com.dealpilot.mobile

import org.json.JSONArray
import org.json.JSONObject
import org.junit.Assert.*
import org.junit.Test

class HybridRoutingTest {
    @Test fun searchAndVisionShareDoubaoWithoutAllowingSearchInFinalOutput() {
        assertEquals(ModelProvider.DOUBAO, ModelProvider.forRequest(true, "collect"))
        assertEquals(ModelProvider.DOUBAO, ModelProvider.forRequest(false, "collect"))
        assertEquals(ModelProvider.DOUBAO, ModelProvider.forRequest(false, "structure"))
        try { ModelProvider.forRequest(true, "structure"); fail("Search allowed during final output") }
        catch (_: IllegalArgumentException) { }
    }

    @Test fun qwenSearchUsesNativeStreamingProtocolWithoutAnOutputContractInMessages() {
        val input = JSONObject().put("web_search", true).put("response_mode", "collect")
            .put("instructions", "核实本次购买目标的最新资料")
            .put("input", JSONObject().put("goal", "查找官方文档"))
            .put("schema", JSONObject().put("properties", JSONObject().put("must_not_leak", JSONObject())))
        val body = QwenSearchRequests.body("qwen3.8-flash", input, JSONArray().put(DoubaoRequests.text(input)))
        val params = body.getJSONObject("parameters")
        assertTrue(params.getBoolean("enable_search"))
        assertTrue(params.getBoolean("incremental_output"))
        assertTrue(params.getJSONObject("search_options").getBoolean("forced_search"))
        assertTrue(params.getJSONObject("search_options").getBoolean("enable_source"))
        assertFalse(params.has("response_format"))
        assertFalse(body.getJSONObject("input").toString().contains("must_not_leak"))
        assertFalse(body.has("tools"))
        assertEquals("https://workspace.cn-beijing.maas.aliyuncs.com/api/v1/services/aigc/multimodal-generation/generation",
            QwenSearchRequests.endpoint("https://workspace.cn-beijing.maas.aliyuncs.com/compatible-mode/v1"))
    }

    @Test fun eachConfigurationOnlyAcceptsItsProviderEndpoint() {
        val key = "test-fixture-key"
        ModelConfig(ModelProvider.DOUBAO.defaultEndpoint, ModelProvider.DOUBAO.defaultModel, key).validate()
        ModelConfig(ModelProvider.QWEN_SEARCH.defaultEndpoint, "qwen3.8-flash", key, ModelProvider.QWEN_SEARCH).validate()
        ModelConfig("https://workspace.cn-beijing.maas.aliyuncs.com/compatible-mode/v1", "qwen3.8-flash", key, ModelProvider.QWEN_SEARCH).validate()
        for (config in listOf(
            ModelConfig(ModelProvider.DOUBAO.defaultEndpoint, "qwen3.8-flash", key, ModelProvider.QWEN_SEARCH),
            ModelConfig(ModelProvider.QWEN_SEARCH.defaultEndpoint, ModelProvider.DOUBAO.defaultModel, key),
            ModelConfig("https://example.com/compatible-mode/v1", "qwen3.8-flash", key, ModelProvider.QWEN_SEARCH))) {
            try { config.validate(); fail("Cross-provider endpoint accepted") }
            catch (_: IllegalArgumentException) { }
        }
    }

    @Test fun missingSearchKeyCanBeSavedAsUnconfiguredButCannotBeCalled() {
        val config = ModelConfig(ModelProvider.QWEN_SEARCH.defaultEndpoint, "qwen3.8-flash", "", ModelProvider.QWEN_SEARCH)
        config.validate(requireKey = false)
        try { config.validate(); fail("Missing search key accepted") }
        catch (_: IllegalArgumentException) { }
    }
}
