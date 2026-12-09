package com.dealpilot.mobile

import java.net.URI
import java.net.URLEncoder
import java.util.concurrent.TimeUnit
import okhttp3.OkHttpClient
import okhttp3.Request

/** Resolve only product identity; never substitute a search for a supplied link. */
internal object ProductLinkTarget {
    private val client = OkHttpClient.Builder().callTimeout(8, TimeUnit.SECONDS)
        .followRedirects(false).followSslRedirects(false).build()
    private fun allowed(host: String) = host == "3.cn" || host.endsWith(".3.cn") ||
        host == "jd.com" || host.endsWith(".jd.com")
    fun sku(url: String): String? {
        val uri = runCatching { URI(url) }.getOrNull() ?: return null
        if (uri.scheme !in setOf("http", "https") || uri.host !in setOf("item.jd.com", "item.m.jd.com")) return null
        return Regex("/(?:product/)?([0-9]{1,20})\\.html").find(uri.path.orEmpty())?.groupValues?.get(1)
    }
    data class Page(val location: String? = null, val body: String = "")
    fun resolve(url: String, fetch: (String) -> Page = ::fetch): String {
        var current = url
        val visited = mutableSetOf<String>()
        repeat(5) {
            sku(current)?.let { id ->
                val params = "{\"category\":\"jump\",\"des\":\"productDetail\",\"skuId\":\"$id\"}"
                return "openapp.jdmobile://virtual?params=" + URLEncoder.encode(params, "UTF-8")
            }
            val uri = URI(current)
            require(uri.scheme == "https" && allowed(uri.host.orEmpty()) && visited.add(current))
            val page = fetch(current)
            if (page.location != null) current = uri.resolve(page.location).toString()
            else {
                val candidate = Regex("https?://(?:item\\.jd\\.com|item\\.m\\.jd\\.com)/(?:product/)?[0-9]{1,20}\\.html")
                    .findAll(page.body).map { it.value }.distinct().toList()
                require(candidate.size == 1) { "Product link destination is ambiguous" }
                current = candidate.single()
            }
        }
        error("Product link redirect limit")
    }
    private fun fetch(url: String): Page = client.newCall(Request.Builder().url(url).build()).execute().use {
        if (it.code in 300..399) Page(location = it.header("Location") ?: error("Missing redirect"))
        else { check(it.isSuccessful); Page(body = it.peekBody(262144).string()) }
    }
}
