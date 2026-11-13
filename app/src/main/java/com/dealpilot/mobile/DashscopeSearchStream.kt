package com.dealpilot.mobile

import org.json.JSONArray
import org.json.JSONObject

/** Single-search SSE: actual provider sources remain separate from generated text. */
internal object DashscopeSearchStream {
    fun read(lines: Sequence<String>): JSONObject {
        val text = StringBuilder()
        val frame = StringBuilder()
        val sources = linkedMapOf<String, JSONObject>()
        var complete = false
        var bytes = 0
        var usage: JSONObject? = null
        fun accept() {
            val data = frame.toString().trim()
            frame.setLength(0)
            if (data.isEmpty() || data == "[DONE]") return
            val value = JSONObject(data)
            require(value.optString("code").isBlank()) { "联网核验服务返回错误：${value.optString("code")}" }
            val output = value.optJSONObject("output") ?: return
            val found = output.optJSONObject("search_info")?.optJSONArray("search_results") ?: JSONArray()
            for (i in 0 until found.length()) {
                val source = found.optJSONObject(i) ?: continue
                val url = source.optString("url")
                if (url.isNotBlank()) sources[url] = JSONObject().put("url", url).put("title", source.optString("title"))
                    .put("index", source.optInt("index", -1))
            }
            val choices = output.optJSONArray("choices") ?: JSONArray()
            for (i in 0 until choices.length()) {
                val choice = choices.getJSONObject(i)
                val content = choice.optJSONObject("message")?.opt("content")
                if (content is String) text.append(content)
                if (content is JSONArray) for (j in 0 until content.length()) {
                    text.append(content.optJSONObject(j)?.optString("text").orEmpty())
                }
                val reason = choice.optString("finish_reason")
                require(reason != "length") { "联网核验输出被截断，未采用不完整结果" }
                if (reason == "stop") complete = true
            }
            value.optJSONObject("usage")?.let { usage = it }
        }
        for (line in lines) {
            bytes += line.toByteArray(Charsets.UTF_8).size + 1
            require(bytes <= 2_000_000) { "联网核验输出超过长度限制" }
            if (line.isBlank()) accept()
            else if (line.startsWith("data:")) frame.append(line.removePrefix("data:").trimStart()).append('\n')
        }
        accept()
        require(complete && text.isNotBlank()) { "联网核验输出未完成，未采用不完整结果" }
        return JSONObject().put("complete", true).put("content", text.toString())
            .put("search_sources", JSONArray(sources.values.toList())).put("usage", usage)
    }
}
