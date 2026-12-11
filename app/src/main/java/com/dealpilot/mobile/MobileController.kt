package com.dealpilot.mobile

import android.content.Context
import org.json.JSONObject
import java.io.File

/**
 * The app's handle on its kernel, which now runs on the DealPilot server.
 *
 * The method names and results are the ones the in-app (Chaquopy) kernel had, so
 * the overlay, the service and the workbench activity are unchanged: each call
 * goes to the server's copy of `mobile_host`, and [RemotePhoneLink] lets that
 * kernel observe and operate this phone.
 */
class MobileController(private val context: Context) {
    val vault = SecretVault(context)
    val bridge = NativeBridge(context)
    val server = ServerClient { vault.load() }
    val link = RemotePhoneLink(context, server, bridge)
    /** The WebView sends this as its `dp_mobile_session` cookie: the device token. */
    val token: String get() = vault.load().token.trim()
    @Volatile var url: String? = null
        private set
    @Volatile var error: String? = null
        private set

    @Synchronized fun start(): String {
        url?.let { return it }
        try {
            val config = vault.load()
            config.validate()
            // The kernel asks this phone for its state while it starts, so poll first.
            link.start()
            val build = JSONObject().put("backend_commit", BuildConfig.BACKEND_COMMIT).put("version_name", BuildConfig.VERSION_NAME)
            val result = server.call("start", build, timeoutMs = 120_000)
            check(result.optBoolean("ok")) { result.optString("message").ifBlank { "服务端购物助手启动失败" } }
            url = config.base() + "/"
            error = null
            return url!!
        } catch (failure: Exception) {
            error = when (failure) {
                is IllegalArgumentException, is ServerAuthException -> failure.message
                else -> "无法连接 DealPilot 服务端：${failure.message?.take(120) ?: failure.javaClass.simpleName}"
            }
            File(context.filesDir, "startup-error.txt").writeText(failure.stackTraceToString())
            throw IllegalStateException(error, failure)
        }
    }

    fun status(): JSONObject {
        if (url == null) return JSONObject().put("ready", false)
        val state = server.call("status", timeoutMs = 10_000)
        // A redeployed or restarted server has a fresh kernel; start it again.
        if (!state.optBoolean("ready")) synchronized(this) { url = null }
        return state
    }
    fun workbenchEntered(expectedTaskId: String): JSONObject = server.call("workbench_entered", expectedTaskId)
    fun control(action: String): JSONObject = server.call("control_active", action)
    fun controlTask(task: String, action: String): JSONObject {
        require(task.isNotBlank() && action in setOf("pause", "resume", "cancel"))
        return server.call("control_task", task, action)
    }
    fun retryCurrentStep(task: String, token: String): JSONObject {
        require(task.isNotBlank() && token.isNotBlank())
        return server.call("retry_current_step", task, token)
    }
    fun message(task: String, requestId: String, text: String): JSONObject = server.call("message_task", task, requestId, text)
    fun guided(task: String, invitation: String, choice: String, automatic: Boolean): JSONObject =
        server.call("control_guided", task, invitation, choice, automatic)

    /** The server's kernel self-check plus this phone's side of the connection. */
    fun selfCheck(): String {
        val report = server.call("self_check")
        return report.put("phone_link_connected", link.connected)
            .put("accessibility", AccessibilitySetup.inspect(context))
            .put("server", vault.publicInfo()).toString().also {
                File(context.filesDir, "runtime-check.json").writeText(it)
            }
    }

    /** Checks a configuration before it is saved: token accepted, server key reads a test picture. */
    fun checkServer(config: ServerConfig): String {
        config.validate()
        val result = ServerClient { config }.call("check_model", timeoutMs = 120_000)
        check(result.optBoolean("ok")) { result.optString("message").ifBlank { "服务端模型检查未通过" } }
        return result.optString("message")
    }

    @Synchronized fun reconfigure(config: ServerConfig) {
        val state = runCatching { status() }.getOrNull()
        require(state == null || (state.isNull("active_task_id") && (state.optJSONArray("queued_task_ids")?.length() ?: 0) == 0)) {
            "请先暂停或结束当前任务，再修改服务端配置"
        }
        config.validate()
        vault.save(config)
        url = null
        start()
    }
}
