package com.dealpilot.mobile

import java.net.URI

enum class ModelProvider(val id: String, val label: String, val defaultEndpoint: String, val defaultModel: String) {
    DOUBAO("doubao", "豆包", "https://ark.cn-beijing.volces.com/api/v3", "doubao-seed-2-1-lite-260915");

    companion object {
        fun forRequest(webSearch: Boolean, mode: String): ModelProvider {
            return DOUBAO
        }
    }
}

data class ModelConfig(val endpoint: String, val model: String, val apiKey: String,
                       val provider: ModelProvider = ModelProvider.DOUBAO) {
    override fun toString() = "ModelConfig(endpoint=$endpoint, model=$model, provider=$provider, apiKey=[REDACTED])"
    fun validate(requireKey: Boolean = true) {
        val uri = URI(endpoint)
        require(uri.scheme == "https" && !uri.host.isNullOrBlank() && uri.userInfo == null && uri.query == null && uri.fragment == null) {
            "${provider.label} API 地址需为完整 HTTPS 地址"
        }
        require(uri.host == "ark.cn-beijing.volces.com" && uri.path.trimEnd('/') in setOf("/api/v3", "/api/v3/responses")) {
            "请填写火山方舟豆包 API 地址"
        }
        require(model.matches(Regex("[A-Za-z0-9._:/+-]{1,120}"))) { "请填写${provider.label}模型名称" }
        if (requireKey || apiKey.isNotBlank()) {
            require(apiKey.trim().length >= 8 && apiKey.trim().all { it > ' ' && it <= '~' }) { "请填写有效的${provider.label} API Key" }
        }
    }
}
