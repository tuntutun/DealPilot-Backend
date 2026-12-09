package com.dealpilot.mobile

import android.content.Context
import com.chaquo.python.Python
import com.chaquo.python.android.AndroidPlatform
import org.json.JSONObject
import java.io.File
import java.security.SecureRandom
import java.net.HttpURLConnection
import java.net.URL

class MobileController(private val context: Context) {
    val vault = SecretVault(context)
    // Vision, structured output and web research share the saved Doubao configuration.
    val bridge = NativeBridge(context, vault)
    val token = ByteArray(32).also { SecureRandom().nextBytes(it) }.joinToString("") { "%02x".format(it) }
    @Volatile var url: String? = null
        private set
    @Volatile var error: String? = null
        private set
    @Synchronized fun start(): String {
        url?.let { return it }
        try {
            if (!Python.isStarted()) Python.start(AndroidPlatform(context))
            val kernel = KernelInstaller.install(context)
            val profiles = context.assets.open("pc-search-profiles.json").bufferedReader().use { it.readText() }
            val module = Python.getInstance().getModule("mobile_host")
            val build = JSONObject().put("backend_commit", BuildConfig.BACKEND_COMMIT).put("version_name", BuildConfig.VERSION_NAME)
            val result = JSONObject(module.callAttr("start", kernel.absolutePath,
                File(context.filesDir, "mobile-data").absolutePath, bridge, token, profiles, build.toString()).toString())
            val base = result.getString("url")
            File(context.filesDir, "runtime-check.json").writeText(checkRuntime(base))
            if (BuildConfig.DEBUG) {
                // Only the app UID / an already authorized USB debugger can
                // read this. It contains a local UI session, never the API key.
                File(context.noBackupFilesDir, "workbench-session.json").apply {
                    writeText(JSONObject().put("url", base).put("cookie", "dp_mobile_session=$token").toString())
                    setReadable(false, false); setReadable(true, true)
                    setWritable(false, false); setWritable(true, true)
                }
            }
            url = base
            error = null
            return url!!
        } catch (failure: Exception) {
            error = "手机工作台启动失败：${failure.javaClass.simpleName}"
            File(context.filesDir, "startup-error.txt").writeText(failure.stackTraceToString().replace(Regex("sk-[A-Za-z0-9_-]+"), "[REDACTED]"))
            throw failure
        }
    }
    fun status(): JSONObject = if (url == null) JSONObject().put("ready", false) else
        JSONObject(Python.getInstance().getModule("mobile_host").callAttr("status").toString())
    fun workbenchEntered(expectedTaskId: String): JSONObject = JSONObject(Python.getInstance().getModule("mobile_host")
        .callAttr("workbench_entered", expectedTaskId).toString())
    fun control(action: String): JSONObject = JSONObject(Python.getInstance().getModule("mobile_host").callAttr("control_active", action).toString())
    fun controlTask(task: String, action: String): JSONObject {
        require(task.isNotBlank() && action in setOf("pause", "resume", "cancel"))
        return JSONObject(Python.getInstance().getModule("mobile_host").callAttr("control_task", task, action).toString())
    }
    fun retryCurrentStep(task: String, token: String): JSONObject {
        require(task.isNotBlank() && token.isNotBlank())
        return JSONObject(Python.getInstance().getModule("mobile_host").callAttr("retry_current_step", task, token).toString())
    }
    fun message(task: String, requestId: String, text: String): JSONObject =
        JSONObject(Python.getInstance().getModule("mobile_host")
            .callAttr("message_task", task, requestId, text).toString())
    fun guided(task: String, invitation: String, choice: String, automatic: Boolean): JSONObject =
        JSONObject(Python.getInstance().getModule("mobile_host").callAttr("control_guided",task,invitation,choice,automatic).toString())
    fun selfCheck(): String = checkRuntime(requireNotNull(url)).also {
        File(context.filesDir, "runtime-check.json").writeText(it)
    }
    private fun checkRuntime(base: String): String {
        val report = JSONObject(Python.getInstance().getModule("mobile_host").callAttr("self_check").toString())
        fun response(withSession: Boolean): Int {
            val connection = URL("$base/api/deployment").openConnection() as HttpURLConnection
            connection.connectTimeout = 3000
            connection.readTimeout = 3000
            if (withSession) connection.setRequestProperty("Cookie", "dp_mobile_session=$token")
            return try { connection.responseCode } finally { connection.disconnect() }
        }
        val rejected = response(false)
        val accepted = response(true)
        check(rejected == 403 && accepted == 200) { "手机工作台会话检查失败" }
        return report.put("loopback_without_session", rejected).put("loopback_with_session", accepted)
            .put("accessibility", AccessibilitySetup.inspect(context))
            .put("api", vault.publicInfo().put("research", vault.publicInfo().put("capability", "web_search"))).toString()
    }
    @Synchronized fun reconfigure(config: ModelConfig) {
        val state = status()
        require(state.isNull("active_task_id") && (state.optJSONArray("queued_task_ids")?.length() ?: 0) == 0) { "请先暂停或结束当前任务，再修改模型配置" }
        config.validate()
        require(config.provider == ModelProvider.DOUBAO) { "业务模型使用豆包配置" }
        if (url != null) Python.getInstance().getModule("mobile_host").callAttr("stop")
        url = null
        vault.save(config)
        start()
    }
}
