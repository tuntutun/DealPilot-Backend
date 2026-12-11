package com.dealpilot.mobile

import android.content.Context
import android.util.Base64
import org.json.JSONArray
import org.json.JSONObject
import java.io.File
import java.util.concurrent.Executors
import java.util.concurrent.atomic.AtomicBoolean

/**
 * Carries the server kernel's requests to [NativeBridge] and the answers back.
 *
 * The phone long-polls the server (`/v1/device/poll`). Each request is run by the
 * same bridge methods the in-app kernel used to call, and answered once with
 * `/v1/device/reply`. Request paths are relative to the server's data directory;
 * they are placed under this phone's `mobile-data`, so file names stay the same on
 * both sides. Screenshots go back with their reply; an image the server made
 * (an OCR crop) comes with its request.
 */
class RemotePhoneLink(private val context: Context, private val server: ServerClient, private val bridge: NativeBridge) {
    companion object {
        private val CAPTURE = setOf("observe", "guided_picture")
        // Screenshots the server already holds; the phone only needs recent ones.
        private const val KEEP_FILES_MS = 2L * 24 * 3600 * 1000

        fun localPath(root: File, relative: String): File {
            require(relative.isNotBlank() && !relative.startsWith("/") &&
                relative.split('/').none { it.isEmpty() || it == "." || it == ".." }) { "非法的证据路径" }
            val file = File(root, relative).canonicalFile
            require(file.path.startsWith(root.canonicalPath + "/")) { "非法的证据路径" }
            return file
        }
    }

    private val running = AtomicBoolean(false)
    private val workers = Executors.newFixedThreadPool(4)
    @Volatile var connected = false
        private set
    @Volatile var lastError: String? = null
        private set
    private val root get() = File(context.filesDir, "mobile-data")

    fun start() {
        if (!running.compareAndSet(false, true)) return
        Thread({ prune(); loop() }, "dealpilot-phone-link").apply { isDaemon = true }.start()
    }

    fun stop() { running.set(false) }

    private fun loop() {
        var backoff = 1_000L
        while (running.get()) {
            try {
                val answer = server.post("/v1/device/poll", JSONObject().put("wait", 20), 35_000)
                connected = true; lastError = null; backoff = 1_000L
                val requests = answer.optJSONArray("requests") ?: JSONArray()
                for (index in 0 until requests.length()) {
                    val item = requests.getJSONObject(index)
                    workers.execute { handle(item) }
                }
            } catch (failure: Exception) {
                connected = false
                lastError = failure.message?.take(200) ?: failure.javaClass.simpleName
                Thread.sleep(backoff)
                backoff = minOf(backoff * 2, 15_000L)
            }
        }
    }

    internal fun handle(item: JSONObject) {
        val method = item.getString("method")
        val payload = item.getJSONObject("payload")
        val reply = JSONObject().put("id", item.getString("id"))
        try {
            var local: File? = null
            if (payload.has("path")) {
                local = localPath(root, payload.getString("path"))
                local.parentFile?.mkdirs()
                item.optString("image_b64").takeIf { it.isNotEmpty() }?.let { local.writeBytes(Base64.decode(it, Base64.NO_WRAP)) }
                payload.put("path", local.path)
            }
            val result = bridge.request(method, payload.toString())
            reply.put("result", result)
            if (method in CAPTURE && local?.isFile == true && runCatching { JSONObject(result).optBoolean("ok") }.getOrDefault(false))
                reply.put("png_b64", Base64.encodeToString(local.readBytes(), Base64.NO_WRAP))
        } catch (failure: Exception) {
            reply.put("result", JSONObject().put("ok", false).put("error", "MOBILE_${failure.javaClass.simpleName.uppercase()}")
                .put("message", failure.message?.take(400) ?: "手机端操作暂不可用").toString())
        }
        // Only the reply is retried. The request itself already ran once and is never run again.
        for (attempt in 1..3) {
            try { server.post("/v1/device/reply", reply, 60_000); return } catch (_: Exception) { Thread.sleep(500L * attempt) }
        }
    }

    private fun prune() {
        val cutoff = System.currentTimeMillis() - KEEP_FILES_MS
        runCatching { root.walkBottomUp().filter { it.isFile && it.lastModified() < cutoff }.forEach { it.delete() } }
    }
}
