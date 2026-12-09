package com.dealpilot.mobile

import org.junit.Assert.*
import org.junit.Test

class HybridRoutingTest {
    @Test fun searchVisionAndResultsAllUseDoubao() {
        for (search in listOf(true, false)) for (mode in listOf("collect", "structure"))
            assertEquals(ModelProvider.DOUBAO, ModelProvider.forRequest(search, mode))
        assertEquals(listOf(ModelProvider.DOUBAO), ModelProvider.values().toList())
    }

    @Test fun configurationOnlyAcceptsDoubaoEndpoints() {
        val key = "test-fixture-key"
        for (path in listOf("/api/v3", "/api/v3/responses"))
            ModelConfig("https://ark.cn-beijing.volces.com" + path, ModelProvider.DOUBAO.defaultModel, key).validate()
        for (endpoint in listOf("https://dashscope.aliyuncs.com/compatible-mode/v1", "https://example.com/api/v3",
            "http://ark.cn-beijing.volces.com/api/v3", "https://ark.cn-beijing.volces.com.evil.example/api/v3")) {
            try { ModelConfig(endpoint, ModelProvider.DOUBAO.defaultModel, key).validate(); fail("Invalid endpoint accepted") }
            catch (_: IllegalArgumentException) { }
        }
    }

    @Test fun missingKeyCanBeSavedAsUnconfiguredButCannotBeCalled() {
        val config = ModelConfig(ModelProvider.DOUBAO.defaultEndpoint, ModelProvider.DOUBAO.defaultModel, "")
        config.validate(requireKey = false)
        try { config.validate(); fail("Missing model key accepted") }
        catch (_: IllegalArgumentException) { }
    }
}
