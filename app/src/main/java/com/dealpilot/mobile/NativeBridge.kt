package com.dealpilot.mobile

import android.content.Context
import android.graphics.Bitmap
import android.graphics.BitmapFactory
import android.util.Base64
import com.google.android.gms.tasks.Tasks
import com.google.mlkit.vision.common.InputImage
import com.google.mlkit.vision.text.TextRecognition
import com.google.mlkit.vision.text.chinese.ChineseTextRecognizerOptions
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.runBlocking
import kotlinx.coroutines.withContext
import okhttp3.Call
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.RequestBody.Companion.toRequestBody
import org.json.JSONArray
import org.json.JSONObject
import java.io.ByteArrayOutputStream
import java.util.concurrent.ConcurrentHashMap
import java.util.concurrent.TimeUnit

class NativeBridge(private val context: Context, private val vault: SecretVault) {
    private val client = OkHttpClient.Builder().connectTimeout(20, TimeUnit.SECONDS).readTimeout(120, TimeUnit.SECONDS)
        .callTimeout(150, TimeUnit.SECONDS).retryOnConnectionFailure(false).followRedirects(false).build()
    private val calls = ConcurrentHashMap<String, Pair<String, Call>>()
    // Requests are registered before the HTTP call exists, so a cancel that
    // arrives while the request is being prepared is not lost.
    private val pending = ConcurrentHashMap<String, String>()
    private val cancelledRequests = ConcurrentHashMap.newKeySet<String>()
    private val recognizer by lazy { TextRecognition.getClient(ChineseTextRecognizerOptions.Builder().build()) }
    @Volatile var owner = "NONE"
    @Volatile var ownerTask: String? = null
    fun request(method: String, payload: String): String = try {
        val input = JSONObject(payload)
        when (method) {
            "info" -> vault.publicInfo().put("ok", true).put("device_model", android.os.Build.MODEL)
                .put("accessibility", PhoneAccessibilityService.instance != null)
                .put("accessibility_setup", AccessibilitySetup.inspect(context))
            "owner" -> {
                owner = input.getString("owner"); ownerTask = input.optString("task_id").takeIf { it != "null" && it.isNotBlank() }
                JSONObject().put("ok", true)
            }
            "cancel" -> {
                val id = input.getString("task_id")
                pending.filterValues { it == id }.keys.forEach { cancelledRequests += it }
                calls.values.filter { it.first == id }.forEach { it.second.cancel() }
                JSONObject().put("ok", true)
            }
            "state" -> runBlocking { withContext(Dispatchers.Main) { phone().state() } }
            "observe" -> runBlocking { withContext(Dispatchers.Main) { phone().observe(input.getString("path")) } }
            "execute" -> runBlocking { withContext(Dispatchers.Main) { phone().execute(input, owner, ownerTask) } }
            "restore_shop" -> runBlocking { withContext(Dispatchers.Main) { phone().restoreShop(input.optString("platform")) } }
            "ocr" -> ocr(input.getString("path"))
            "model" -> model(input)
            else -> error("Unknown mobile bridge operation")
        }.toString()
    } catch (failure: Exception) {
        JSONObject().put("ok", false).put("error", "MOBILE_${failure.javaClass.simpleName.uppercase()}")
            .put("message", (failure.message ?: "手机端操作暂不可用").replace(Regex("sk-[A-Za-z0-9_-]+"), "[REDACTED]").take(400)).toString()
    }
    private fun phone() = PhoneAccessibilityService.instance ?: error("请在手机设置中开启 DealPilot 手机端屏幕辅助")
    private fun ocr(path: String): JSONObject {
        val bitmap = BitmapFactory.decodeFile(path) ?: error("截图不可读")
        try {
            val result = Tasks.await(recognizer.process(InputImage.fromBitmap(bitmap, 0)), 8, TimeUnit.SECONDS)
            val records = JSONArray()
            for (block in result.textBlocks) for (line in block.lines) {
                val bounds = line.boundingBox ?: continue
                records.put(JSONObject().put("text", line.text).put("bounds", JSONArray(listOf(bounds.left, bounds.top, bounds.right, bounds.bottom))))
            }
            return JSONObject().put("ok", true).put("records", records).put("width", bitmap.width).put("height", bitmap.height)
        } finally { bitmap.recycle() }
    }
    fun checkModel(config: ModelConfig): String {
        config.validate()
        val image = java.io.File(context.cacheDir, "qwen-vision-check.png")
        val bitmap = Bitmap.createBitmap(240, 120, Bitmap.Config.ARGB_8888)
        android.graphics.Canvas(bitmap).apply {
            drawColor(android.graphics.Color.WHITE)
            drawText("37", 60f, 86f, android.graphics.Paint().apply { color = android.graphics.Color.BLACK; textSize = 76f; isAntiAlias = true })
        }
        try { image.outputStream().use { bitmap.compress(Bitmap.CompressFormat.PNG, 100, it) } } finally { bitmap.recycle() }
        val input = JSONObject().put("task_id", "connection-check").put("request_id", java.util.UUID.randomUUID().toString())
            .put("instructions", "Read the two-digit number in this test image. Return only a JSON object with integer field code.")
            .put("input", JSONObject().put("purpose", "vision_and_json_connection_check"))
            .put("schema", JSONObject("""{"type":"object","properties":{"code":{"type":"integer"}},"required":["code"],"additionalProperties":false}"""))
            .put("images", JSONArray().put(image.absolutePath))
        val result = model(input, config)
        require(JSONObject(result.getString("content")).optInt("code", -1) == 37) { "HTTP 已返回，但看图或 JSON 检查未通过；请换用支持图片输入的千问模型" }
        java.io.File(context.filesDir, "model-check.json").writeText(JSONObject().put("ok", true)
            .put("model", config.model).put("endpoint", config.endpoint).put("checked_at_ms", System.currentTimeMillis())
            .put("http_status", 200).put("vision_code", 37).toString())
        return "HTTP 200；看图与 JSON 读取检查通过。真实双平台效果需继续用购物任务验收。"
    }
    private fun model(input: JSONObject, overrideConfig: ModelConfig? = null): JSONObject {
        val id = input.getString("request_id")
        pending[id] = input.getString("task_id")
        try { return modelRequest(input, overrideConfig, id) } finally { pending.remove(id); cancelledRequests.remove(id) }
    }
    private fun modelRequest(input: JSONObject, overrideConfig: ModelConfig?, id: String): JSONObject {
        val started = android.os.SystemClock.elapsedRealtimeNanos()
        fun elapsed(from: Long, to: Long) = (to - from) / 1_000_000.0
        var imageBytes = 0L
        val config = (overrideConfig ?: vault.load()).also { it.validate() }
        val content = JSONArray().put(JSONObject().put("type", "text").put("text",
            JSONObject().put("input", input.getJSONObject("input")).put("output_schema", input.getJSONObject("schema")).toString()))
        val images = input.optJSONArray("images") ?: JSONArray()
        for (index in 0 until images.length()) {
            val file = java.io.File(images.getString(index)).canonicalFile
            require(file.path.startsWith(context.filesDir.canonicalPath + "/") || file.path == java.io.File(context.cacheDir, "qwen-vision-check.png").canonicalPath) { "截图必须来自本机任务证据" }
            val mime = when (file.extension.lowercase()) { "png" -> "image/png"; "webp" -> "image/webp"; else -> "image/jpeg" }
            val bytes = file.readBytes()
            imageBytes += bytes.size
            require(bytes.size <= 16 * 1024 * 1024) { "单张截图超过传输限制" }
            // The PC kernel already selected the transport encoding. In
            // particular, independent cart review receives its original PNG.
            content.put(JSONObject().put("type", "image_url").put("image_url", JSONObject().put("url", "data:$mime;base64," + Base64.encodeToString(bytes, Base64.NO_WRAP))))
        }
        val research = input.optBoolean("web_search", false)
        val system = input.getString("instructions") + (if (research) "\n依据本次联网搜索资料核实，最终只输出 output_schema 对应的 JSON。" else "\n只输出与 output_schema 严格一致的 JSON。原始截图像素坐标，不调用工具。") + input.optString("repair")
        val body = if (research) {
            val researchContent = JSONArray()
            for (index in 0 until content.length()) {
                val part = content.getJSONObject(index)
                researchContent.put(if (part.getString("type") == "text") {
                    JSONObject().put("text", part.getString("text"))
                } else JSONObject().put("image", part.getJSONObject("image_url").getString("url")))
            }
            JSONObject().put("model", config.model)
                .put("parameters", JSONObject().put("enable_thinking", false).put("incremental_output", true)
                    .put("max_tokens", 4096).put("result_format", "message").put("enable_search", true)
                    .put("response_format", JSONObject().put("type", "json_object"))
                    .put("search_options", JSONObject().put("forced_search", true).put("search_strategy", "turbo")
                        .put("enable_source", true).put("enable_citation", true).put("citation_format", "[ref_<number>]")))
                .put("input", JSONObject().put("messages", JSONArray()
                    .put(JSONObject().put("role", "system").put("content", JSONArray().put(JSONObject().put("text", system))))
                    .put(JSONObject().put("role", "user").put("content", researchContent))))
        } else JSONObject().put("model", config.model).put("stream", false).put("enable_thinking", false)
            .put("max_tokens", 8192).put("response_format", if (images.length() == 0) {
                JSONObject().put("type", "json_schema").put("json_schema", JSONObject()
                    .put("name", "dealpilot_role").put("strict", true).put("schema", input.getJSONObject("schema")))
            } else JSONObject().put("type", "json_object"))
            .put("messages", JSONArray().put(JSONObject().put("role", "system").put("content", system))
                .put(JSONObject().put("role", "user").put("content", content)))
        val base = config.endpoint.trimEnd('/').removeSuffix("/chat/completions")
        val endpoint = if (research) java.net.URI(base).let {
            "${it.scheme}://${it.rawAuthority}/api/v1/services/aigc/multimodal-generation/generation"
        } else "$base/chat/completions"
        val bodyText = body.toString()
        val requestBytes = bodyText.toByteArray(Charsets.UTF_8).size
        val budgetMs = minOf(input.optLong("request_budget_ms", 45000).coerceIn(500, 45000), if (research) 20000L else 45000L)
        val transport = client.newBuilder().connectTimeout(minOf(20000L, budgetMs), TimeUnit.MILLISECONDS)
            .readTimeout(minOf(if (research) 15000L else 45000L, budgetMs), TimeUnit.MILLISECONDS)
            .callTimeout(budgetMs, TimeUnit.MILLISECONDS).build()
        val request = Request.Builder().url(endpoint).header("Authorization", "Bearer ${config.apiKey.trim()}")
            .post(bodyText.toRequestBody("application/json; charset=utf-8".toMediaType()))
        if (research) request.header("X-DashScope-SSE", "enable")
        val call = transport.newCall(request.build())
        calls[id] = input.getString("task_id") to call
        try {
            if (id in cancelledRequests) { call.cancel(); error("角色请求已取消") }
            val sentAt = android.os.SystemClock.elapsedRealtimeNanos()
            call.execute().use { response ->
                val headersAt = android.os.SystemClock.elapsedRealtimeNanos()
                val source = response.body?.source() ?: error("千问返回空内容")
                val errorHint = if (!response.isSuccessful) runCatching {
                    source.request(8192)
                    val errorBody = JSONObject(source.buffer.clone().readUtf8(minOf(source.buffer.size, 8192)))
                    val detail = errorBody.optJSONObject("error") ?: errorBody
                    (detail.optString("code") + " " + detail.optString("message"))
                        .replace(config.apiKey.trim(), "[REDACTED]").take(180)
                }.getOrDefault("") else ""
                require(response.isSuccessful) { when (response.code) {
                    401, 403 -> "千问 HTTP ${response.code}：请检查 API Key、业务空间地址和模型权限"
                    429 -> "千问 HTTP 429：请求频率或额度限制，进度已保留"
                    else -> "千问 HTTP ${response.code}：$errorHint；进度已保留"
                } }
                val outer = if (research) DashscopeSearchStream.read(sequence {
                    while (!source.exhausted()) yield(source.readUtf8LineStrict(2_000_000))
                }) else {
                    source.request(2_000_001)
                    require(source.buffer.size <= 2_000_000) { "千问输出超过长度限制" }
                    JSONObject(source.buffer.readUtf8())
                }
                val bodyAt = android.os.SystemClock.elapsedRealtimeNanos()
                val result = if (research) JSONObject().put("research_response", outer) else {
                    val choice = outer.getJSONArray("choices").getJSONObject(0)
                    require(choice.optString("finish_reason") != "length") { "千问输出被截断，未采用不完整结果" }
                    JSONObject().put("content", choice.getJSONObject("message").getString("content"))
                }
                val parsedAt = android.os.SystemClock.elapsedRealtimeNanos()
                return result.put("ok", true)
                    .put("usage", outer.optJSONObject("usage"))
                    .put("timings", JSONObject().put("prepare_ms", elapsed(started, sentAt))
                        .put("http_wait_headers_ms", elapsed(sentAt, headersAt))
                        .put("response_body_ms", elapsed(headersAt, bodyAt))
                        .put("response_parse_ms", elapsed(bodyAt, parsedAt))
                        .put("transport_total_ms", elapsed(started, parsedAt))
                        .put("request_bytes", requestBytes).put("image_bytes", imageBytes))
            }
        } finally { calls.remove(id) }
    }
}
