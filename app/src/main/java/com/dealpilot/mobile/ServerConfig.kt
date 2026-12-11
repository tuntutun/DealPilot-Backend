package com.dealpilot.mobile

import java.net.URI

/** Where this phone's kernel runs, and the token that identifies this phone there. */
data class ServerConfig(val url: String, val token: String) {
    override fun toString() = "ServerConfig(url=$url, token=[REDACTED])"

    /** Origin without a trailing slash, e.g. https://115.190.223.196:8443 */
    fun base(): String = url.trim().trimEnd('/')
    fun host(): String? = runCatching { URI(base()).host }.getOrNull()

    fun validate(requireToken: Boolean = true) {
        val uri = runCatching { URI(base()) }.getOrNull()
        require(uri != null && uri.scheme == "https" && !uri.host.isNullOrBlank() && uri.userInfo == null &&
            uri.rawPath.isNullOrEmpty() && uri.rawQuery == null && uri.rawFragment == null) {
            "服务地址需为 https://主机:端口"
        }
        if (requireToken || token.isNotBlank()) {
            require(token.trim().length >= 16 && token.trim().all { it.code in 33..126 && it !in ";," }) {
                "请在设置中填写有效的设备 token"
            }
        }
    }

    companion object {
        val DEFAULT_URL: String = BuildConfig.DEALPILOT_SERVER_URL
        /** Public-key pin of the server's TLS certificate (OkHttp format: sha256/<base64>). */
        val PIN: String = BuildConfig.DEALPILOT_SERVER_PIN
    }
}
