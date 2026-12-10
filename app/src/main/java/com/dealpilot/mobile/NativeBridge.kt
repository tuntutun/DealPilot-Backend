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
    private val paddleOcr by lazy { PaddleOcrRuntime(context) }
    /** Engine of the last [imageText] call, reported with "ocr" results. */
    @Volatile var lastOcrEngine = "ppocr_v6_tiny"
    @Volatile var owner = "NONE"
    @Volatile var ownerTask: String? = null
    fun request(method: String, payload: String): String = try {
        val input = JSONObject(payload)
        when (method) {
            "info" -> vault.publicInfo().put("ok", true).put("device_model", android.os.Build.MODEL)
                .put("accessibility", PhoneAccessibilityService.instance != null)
                .put("accessibility_setup", AccessibilitySetup.inspect(context))
                .put("research", vault.publicInfo().put("capability", "web_search"))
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
            "state" -> runBlocking { withContext(Dispatchers.Main) { phone().state(input.optBoolean("window_only", false)) } }
            "guided_state" -> runBlocking { withContext(Dispatchers.Main) { phone().readGuidedState(input.getString("platform"), searchObservation = input.optString("surface") == "search") } }
            "guided_picture" -> runBlocking { withContext(Dispatchers.Main) {
                if (owner != "AGENT" || ownerTask != input.getString("task_id")) JSONObject().put("ok", false).put("error", "manual_owner")
                else if (input.optString("surface")=="offer_readonly" &&
                    !Regex("[a-f0-9]{32}").matches(input.optString("readonly_offer_handoff")))
                    JSONObject().put("ok",false).put("error","readonly_offer_handoff_required")
                else phone().observe(input.getString("path"), input.getString("platform"), input.getString("task_id"),input.getJSONObject("expected"),
                    cartHandoff = input.optString("surface") in setOf("open_cart","read_cart","reread_cart","picture_cart","refresh"),
                    confirmedCart = input.optString("surface") == "picture_cart", selectedSku = input.optString("surface") == "add_selected",
                    readonlyOfferHandoff = input.optString("readonly_offer_handoff").takeIf { input.optString("surface")=="offer_readonly" })
            } }
            "observe" -> runBlocking { withContext(Dispatchers.Main) { phone().observe(input.getString("path")) } }
            "execute" -> runBlocking { withContext(Dispatchers.Main) { phone().execute(input, owner, ownerTask) } }
            "add_selected_sku" -> runBlocking { withContext(Dispatchers.Main) { phone().execute(input, owner, ownerTask, selectedSku = true) } }
            "bind_selected_sku" -> runBlocking { withContext(Dispatchers.Main) { phone().bindSelectedSku(input, owner, ownerTask) } }
            "restore_shop" -> runBlocking { withContext(Dispatchers.Main) { phone().restoreShop(input.optString("platform")) } }
            "show_task" -> runBlocking { withContext(Dispatchers.Main) { phone().showTask(input.getString("task_id")) } }
            "ocr" -> ocr(input.getString("path"))
            "cart_offer_ocr" -> cartOfferOcr(input.getString("path"), input.getString("package"))
            "model" -> model(input)
            else -> error("Unknown mobile bridge operation")
        }.toString()
    } catch (failure: Exception) {
        JSONObject().put("ok", false).put("error", "MOBILE_${failure.javaClass.simpleName.uppercase()}")
            .put("error_kind", if (failure is SearchConfigurationRequired) "research_configuration" else JSONObject.NULL)
            .put("message", (failure.message ?: "手机端操作暂不可用").replace(Regex("sk-[A-Za-z0-9_-]+"), "[REDACTED]").take(400)).toString()
    }
    private fun phone() = PhoneAccessibilityService.instance ?: error("请在手机设置中开启 DealPilot 手机端屏幕辅助")
    internal fun imageText(bitmap: Bitmap): JSONArray {
        try {
            return paddleOcr.records(bitmap).also { lastOcrEngine = "ppocr_v6_tiny" }
        } catch (failure: Throwable) {
            android.util.Log.w("DealPilotOcr", "PP-OCR failed, using ML Kit", failure)
        }
        lastOcrEngine = "android_mlkit_chinese"
        val result = Tasks.await(recognizer.process(InputImage.fromBitmap(bitmap, 0)), 8, TimeUnit.SECONDS)
        val records = JSONArray()
        for (block in result.textBlocks) for (line in block.lines) {
            val bounds = line.boundingBox ?: continue
            records.put(JSONObject().put("text", line.text).put("bounds", JSONArray(listOf(bounds.left, bounds.top, bounds.right, bounds.bottom))))
        }
        return records
    }
    private fun ocr(path: String): JSONObject {
        val bitmap = BitmapFactory.decodeFile(path) ?: error("截图不可读")
        try {
            val records = imageText(bitmap)
            return JSONObject().put("ok", true).put("records", records).put("width", bitmap.width).put("height", bitmap.height)
                .put("engine", lastOcrEngine)
        } finally { bitmap.recycle() }
    }
    private fun cartOfferOcr(path: String, packageName: String): JSONObject {
        val bitmap = BitmapFactory.decodeFile(path) ?: error("截图不可读")
        try { return cartOfferText(bitmap, packageName) } finally { bitmap.recycle() }
    }

    /** The host and the final saved/fresh click guard share this exact OCR path. */
    internal fun cartOfferText(bitmap: Bitmap, packageName: String): JSONObject {
        val original = imageText(bitmap)
        val diagnostic = JSONObject().put("used", false).put("bounds", JSONObject.NULL).put("scale", 1)
        fun result(rows: JSONArray, reason: String) = JSONObject().put("ok", true).put("records", rows)
            .put("width", bitmap.width).put("height", bitmap.height)
            .put("footer_ocr", diagnostic.put("reason", reason))
        if (CartOfferEntry.find(original, bitmap.width, bitmap.height, packageName) != null)
            return result(original, "full_image_entry_found")
        val decision = CartOfferEntry.footerCrop(original, bitmap.width, bitmap.height, packageName)
        val plan = decision.crop ?: return result(original, decision.reason)
        diagnostic.put("used", true).put("bounds", JSONArray(plan.bounds)).put("scale", plan.scale)
        val bounds = plan.bounds
        val crop = Bitmap.createBitmap(bitmap, bounds[0], bounds[1], bounds[2]-bounds[0], bounds[3]-bounds[1])
        try {
            val enlarged = Bitmap.createScaledBitmap(crop, crop.width*plan.scale, crop.height*plan.scale, true)
            try {
                val combined = CartOfferEntry.mergeFooter(original, imageText(enlarged), plan, bitmap.width, bitmap.height)
                return result(combined, "refined_" + CartOfferEntry.inspect(combined, bitmap.width, bitmap.height, packageName).reason)
            } finally { if (enlarged !== crop) enlarged.recycle() }
        } catch (failure: Exception) {
            diagnostic.put("error_kind", failure.javaClass.simpleName)
            return result(original, "crop_ocr_failed")
        } finally { if (crop !== bitmap) crop.recycle() }
    }
    fun checkModel(config: ModelConfig): String {
        require(config.provider == ModelProvider.DOUBAO) { "看图检查使用豆包配置" }
        config.validate()
        val image = java.io.File(context.cacheDir, "doubao-vision-check.png")
        val bitmap = Bitmap.createBitmap(240, 120, Bitmap.Config.ARGB_8888)
        android.graphics.Canvas(bitmap).apply {
            drawColor(android.graphics.Color.WHITE)
            drawText("37", 60f, 86f, android.graphics.Paint().apply { color = android.graphics.Color.BLACK; textSize = 76f; isAntiAlias = true })
        }
        try { image.outputStream().use { bitmap.compress(Bitmap.CompressFormat.PNG, 100, it) } } finally { bitmap.recycle() }
        val input = JSONObject().put("task_id", "connection-check").put("request_id", java.util.UUID.randomUUID().toString())
            .put("instructions", "读取测试图片中可见的两位数，不要推测被遮挡的数字。")
            .put("input", JSONObject().put("purpose", "vision_and_json_connection_check"))
            .put("schema", JSONObject("""{"type":"object","properties":{"code":{"type":"integer","description":"测试图中实际可见的两位数"}},"required":["code"],"additionalProperties":false}"""))
            .put("images", JSONArray().put(image.absolutePath))
        val collected = model(JSONObject(input.toString()).put("response_mode", "collect"), config)
        input.put("images", JSONArray()).put("response_mode", "structure")
        input.getJSONObject("input").put("collected_observation", collected.getString("content"))
        val result = model(input, config)
        val answer = JSONObject(result.getString("content"))
        require(answer.keys().asSequence().toSet() == setOf("code") && answer.opt("code") is Int && answer.getInt("code") == 37) {
            "HTTP 已返回，但看图或严格结构化输出检查未通过；请检查模型能力"
        }
        java.io.File(context.filesDir, "model-check.json").writeText(JSONObject().put("ok", true)
            .put("provider", config.provider.id).put("capability", "vision_and_schema")
            .put("model", config.model).put("endpoint", config.endpoint).put("checked_at_ms", System.currentTimeMillis())
            .put("http_status", 200).put("vision_code", 37).put("output_mode", "json_schema").put("strict", true).toString())
        return "HTTP 200；看图采集与严格结构化输出检查通过。真实双平台效果需继续用购物任务验收。"
    }
    fun checkSearch(config: ModelConfig): String {
        require(config.provider == ModelProvider.DOUBAO) { "联网检查使用当前豆包配置" }
        config.validate()
        val input = JSONObject().put("task_id", "search-connection-check")
            .put("request_id", java.util.UUID.randomUUID().toString()).put("response_mode", "collect")
            .put("web_search", true).put("images", JSONArray()).put("request_budget_ms", 45000)
            .put("instructions", "请实际调用 web_search，检索火山方舟官方联网内容插件文档，简要说明文档主题并引用真实来源。")
            .put("input", JSONObject().put("purpose", "search_connection_check"))
        val result = model(input, config)
        val sources = DoubaoRequests.searchSources(result.getJSONObject("research_response"))
        java.io.File(context.filesDir, "search-model-check.json").writeText(JSONObject().put("ok", true)
            .put("provider", config.provider.id).put("model", config.model).put("endpoint", config.endpoint)
            .put("source_count", sources.length()).put("checked_at_ms", System.currentTimeMillis()).toString())
        return "豆包联网搜索通过，已完成实际搜索并返回 ${sources.length()} 条网页引用。检测不会保存配置，请点击保存后再运行任务。"
    }
    private class SearchConfigurationRequired : IllegalStateException("请先在模型设置中填写豆包 API Key，并确认已开通火山方舟联网内容插件")
    private fun model(input: JSONObject, overrideConfig: ModelConfig? = null): JSONObject {
        val id = input.getString("request_id")
        pending[id] = input.getString("task_id")
        try { return modelRequest(input, overrideConfig, id) } finally { pending.remove(id); cancelledRequests.remove(id) }
    }
    private fun modelRequest(input: JSONObject, overrideConfig: ModelConfig?, id: String): JSONObject {
        val started = android.os.SystemClock.elapsedRealtimeNanos()
        fun elapsed(from: Long, to: Long) = (to - from) / 1_000_000.0
        var imageBytes = 0L
        val research = input.optBoolean("web_search", false)
        val provider = ModelProvider.forRequest(research, input.optString("response_mode", "structure"))
        val config = overrideConfig ?: vault.load()
        require(config.provider == provider) { "模型配置与请求分工不一致" }
        if (research && config.apiKey.isBlank()) throw SearchConfigurationRequired()
        config.validate()
        val content = JSONArray().put(DoubaoRequests.text(input))
        val images = input.optJSONArray("images") ?: JSONArray()
        for (index in 0 until images.length()) {
            val file = java.io.File(images.getString(index)).canonicalFile
            require(file.path.startsWith(context.filesDir.canonicalPath + "/") || file.path == java.io.File(context.cacheDir, "doubao-vision-check.png").canonicalPath) { "截图必须来自本机任务证据" }
            val mime = when (file.extension.lowercase()) { "png" -> "image/png"; "webp" -> "image/webp"; else -> "image/jpeg" }
            val bytes = file.readBytes()
            imageBytes += bytes.size
            require(bytes.size <= 16 * 1024 * 1024) { "单张截图超过传输限制" }
            // The PC kernel already selected the transport encoding. In
            // particular, independent cart review receives its original PNG.
            content.put(JSONObject().put("type", "image_url").put("image_url", JSONObject().put("url", "data:$mime;base64," + Base64.encodeToString(bytes, Base64.NO_WRAP))))
        }
        val body = DoubaoRequests.body(config.model, input, content)
        val endpoint = DoubaoRequests.endpoint(config.endpoint)
        val bodyText = body.toString()
        val requestBytes = bodyText.toByteArray(Charsets.UTF_8).size
        val budgetMs = input.optLong("request_budget_ms", 45000).coerceIn(500, 45000)
        val transport = client.newBuilder().connectTimeout(minOf(20000L, budgetMs), TimeUnit.MILLISECONDS)
            .readTimeout(budgetMs, TimeUnit.MILLISECONDS)
            .callTimeout(budgetMs, TimeUnit.MILLISECONDS).build()
        val request = Request.Builder().url(endpoint).header("Authorization", "Bearer ${config.apiKey.trim()}")
            .post(bodyText.toRequestBody("application/json; charset=utf-8".toMediaType()))
        val call = transport.newCall(request.build())
        calls[id] = input.getString("task_id") to call
        try {
            if (id in cancelledRequests) { call.cancel(); error("角色请求已取消") }
            val sentAt = android.os.SystemClock.elapsedRealtimeNanos()
            call.execute().use { response ->
                val headersAt = android.os.SystemClock.elapsedRealtimeNanos()
                val source = response.body?.source() ?: error("${provider.label}返回空内容")
                val errorHint = if (!response.isSuccessful) runCatching {
                    source.request(8192)
                    val errorBody = JSONObject(source.buffer.clone().readUtf8(minOf(source.buffer.size, 8192)))
                    val detail = errorBody.optJSONObject("error") ?: errorBody
                    (detail.optString("code") + " " + detail.optString("message"))
                        .replace(config.apiKey.trim(), "[REDACTED]").take(180)
                }.getOrDefault("") else ""
                require(response.isSuccessful) { when (response.code) {
                    401, 403 -> "${provider.label} HTTP ${response.code}：请检查对应服务的 API Key、地址和模型权限"
                    429 -> "${provider.label} HTTP 429：请求频率或额度限制，进度已保留"
                    else -> "${provider.label} HTTP ${response.code}：$errorHint；进度已保留"
                } }
                val outer = run {
                    source.request(2_000_001)
                    require(source.buffer.size <= 2_000_000) { "豆包输出超过长度限制" }
                    JSONObject(source.buffer.readUtf8())
                }
                val bodyAt = android.os.SystemClock.elapsedRealtimeNanos()
                val result = DoubaoRequests.result(outer, research)
                val parsedAt = android.os.SystemClock.elapsedRealtimeNanos()
                return result.put("ok", true).put("response_mode", input.optString("response_mode", "structure"))
                    .put("provider", provider.id).put("model", config.model)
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
