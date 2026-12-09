package com.dealpilot.mobile

import org.junit.Assert.*
import org.junit.Test

class HybridRoutingTest {
    @Test fun searchVisionAndResultsAllUseDoubao() {
        for (search in listOf(true, false)) for (mode in listOf("collect", "structure"))
            assertEquals(ModelProvider.DOUBAO, ModelProvider.forRequest(search, mode))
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
