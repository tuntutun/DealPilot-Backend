package com.dealpilot.mobile

import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.app.Service
import android.content.Context
import android.content.Intent
import android.os.IBinder
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.cancel
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext

class MobileService : Service() {
    companion object {
        fun send(context: Context, action: String = "start") {
            context.startForegroundService(Intent(context, MobileService::class.java).setAction(action))
        }
        fun guided(context: Context, task: String, invitation: String, choice: String, automatic: Boolean = false) {
            context.startForegroundService(Intent(context, MobileService::class.java).setAction("guided")
                .putExtra("task",task).putExtra("invitation",invitation).putExtra("choice",choice).putExtra("automatic",automatic))
        }
        fun workbenchEntered(context: Context, task: String) {
            context.startForegroundService(Intent(context, MobileService::class.java).setAction("workbench_entered")
                .putExtra("task", task))
        }
        fun controlTask(context: Context, task: String, action: String) {
            context.startForegroundService(Intent(context, MobileService::class.java).setAction("task_control")
                .putExtra("task", task).putExtra("control", action))
        }
        fun retryCurrentStep(context: Context, task: String, token: String) {
            context.startForegroundService(Intent(context, MobileService::class.java).setAction("retry_current_step")
                .putExtra("task", task).putExtra("retry_token", token))
        }
        fun message(context: Context, task: String, requestId: String, text: String) {
            context.startForegroundService(Intent(context, MobileService::class.java).setAction("task_message")
                .putExtra("task", task).putExtra("request_id", requestId).putExtra("text", text))
        }
    }
    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.IO)
    private val controller get() = (application as MobileApplication).controller
    private var notificationTaskId: String? = null
    private fun notification(taskId: String?): Notification {
        val open = PendingIntent.getActivity(this, 0, MainActivity.taskIntent(this, taskId), PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT)
        val pause = PendingIntent.getService(this, 1, Intent(this, MobileService::class.java).setAction("pause"), PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT)
        val progress = PendingIntent.getService(this, 2, Intent(this, MobileService::class.java).setAction("show_progress"), PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT)
        return Notification.Builder(this, "mobile-task").setSmallIcon(R.drawable.ic_dealpilot_notification)
            .setContentTitle("DealPilot · 购物助手")
            .setContentText(if (taskId == null) "购物助手已就绪 · 点击返回" else "点击查看当前比价 · 可随时暂停")
            .setContentIntent(open).setOngoing(true).setOnlyAlertOnce(true)
            .addAction(Notification.Action.Builder(null, "显示进度", progress).build())
            .addAction(Notification.Action.Builder(null, "暂停任务", pause).build()).build()
    }
    private var comparePhone: PhoneAccessibilityService? = null
    private fun bindComparison() {
        val phone = PhoneAccessibilityService.instance
        if (phone === comparePhone && phone?.comparison != null) return
        comparePhone?.comparison?.disconnect()
        comparePhone?.comparison = null
        comparePhone = phone
        if (phone != null) phone.comparison = FloatingCompare(this, phone)
    }

    override fun onCreate() {
        super.onCreate()
        val notifications = getSystemService(NOTIFICATION_SERVICE) as NotificationManager
        notifications.createNotificationChannel(NotificationChannel("mobile-task", "手机任务运行", NotificationManager.IMPORTANCE_LOW))
        startForeground(71, notification(null))
        scope.launch { runCatching { CompareHistory.migrate(this@MobileService) } }
        scope.launch(Dispatchers.Main) {
            while (true) {
                bindComparison()
                comparePhone?.comparison?.tick()
                delay(300)
            }
        }
        scope.launch {
            var lastStart = 0L
            while (true) {
                // The kernel runs on the server: keep reconnecting after a network loss or restart.
                if (controller.url == null && System.currentTimeMillis() - lastStart > 10_000) {
                    lastStart = System.currentTimeMillis()
                    runCatching { controller.start() }
                }
                runCatching { controller.status() }.onSuccess { state ->
                    withContext(Dispatchers.Main) {
                        PhoneAccessibilityService.instance?.showStatus(state)
                        val taskId = NativeActionPolicy.taskId(state.optJSONObject("task")?.optString("id"))
                            .takeUnless { comparePhone?.comparison?.ownsOverlay == true }
                        if (taskId != notificationTaskId) {
                            notificationTaskId = taskId
                            notifications.notify(71, notification(taskId))
                        }
                    }
                }
                delay(1000)
            }
        }
    }
    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        if (intent?.action == "retry_current_step") scope.launch {
            val taskId = intent.getStringExtra("task").orEmpty()
            val token = intent.getStringExtra("retry_token").orEmpty()
            val result = runCatching { controller.retryCurrentStep(taskId, token) }
            withContext(Dispatchers.Main) {
                result.onSuccess { PhoneAccessibilityService.instance?.retrySucceeded(taskId, token, it) }
                    .onFailure { PhoneAccessibilityService.instance?.retryFailed(taskId, token) }
            }
        }
        if (intent?.action == "task_message") scope.launch {
            val taskId = intent.getStringExtra("task").orEmpty()
            val requestId = intent.getStringExtra("request_id").orEmpty()
            val result = runCatching { controller.message(taskId, requestId, intent.getStringExtra("text").orEmpty()) }
            withContext(Dispatchers.Main) {
                result.onSuccess { receipt ->
                    // Only the UI still holding this exact submission may consume its acknowledgement.
                    // A late message response must not replace the status of a newer task.
                    if (receipt.optBoolean("accepted") && receipt.optString("task_id") == taskId &&
                        receipt.optString("request_id") == requestId) {
                        PhoneAccessibilityService.instance?.messageAccepted(taskId, requestId)
                    } else {
                        PhoneAccessibilityService.instance?.messageFailed(taskId, requestId,
                            receipt.optString("message").takeIf { it.isNotBlank() } ?: "消息尚未确认接收，请重试")
                    }
                }.onFailure {
                    PhoneAccessibilityService.instance?.messageFailed(taskId, requestId,
                        "消息尚未确认接收，内容已保留，请重试或回 DP 查看")
                }
            }
        }
        if (intent?.action == "workbench_entered") scope.launch {
            val id = NativeActionPolicy.taskId(intent.getStringExtra("task")) ?: return@launch
            runCatching { controller.workbenchEntered(id) }.onSuccess { result ->
                withContext(Dispatchers.Main) {
                    if (result.optBoolean("paused")) android.widget.Toast.makeText(this@MobileService,
                        "任务已暂停；点击继续后才会恢复购物操作", android.widget.Toast.LENGTH_SHORT).show()
                }
            }.onFailure {
                withContext(Dispatchers.Main) {
                    android.widget.Toast.makeText(this@MobileService,
                        "暂停结果尚未确认，请在当前任务中重试暂停", android.widget.Toast.LENGTH_LONG).show()
                }
            }
        }
        if (intent?.action == "task_control") scope.launch {
            val result = runCatching { controller.controlTask(intent.getStringExtra("task").orEmpty(), intent.getStringExtra("control").orEmpty()) }
            withContext(Dispatchers.Main) {
                result.onSuccess { PhoneAccessibilityService.instance?.showStatus(it) }.onFailure {
                    PhoneAccessibilityService.instance?.choiceFailed(intent.getStringExtra("task").orEmpty())
                    android.widget.Toast.makeText(this@MobileService, "操作未完成，请重试或回 DP 查看", android.widget.Toast.LENGTH_SHORT).show()
                }
            }
        }
        if (intent?.action == "guided") scope.launch {
            val result = runCatching { controller.guided(intent.getStringExtra("task").orEmpty(),intent.getStringExtra("invitation").orEmpty(),
                intent.getStringExtra("choice").orEmpty(),intent.getBooleanExtra("automatic", false)) }
            withContext(Dispatchers.Main) {
                result.onSuccess { PhoneAccessibilityService.instance?.showStatus(it) }.onFailure {
                    PhoneAccessibilityService.instance?.choiceFailed(intent.getStringExtra("task").orEmpty())
                    if (!intent.getBooleanExtra("automatic",false))
                        android.widget.Toast.makeText(this@MobileService,"交接已更新，请查看当前任务进度",android.widget.Toast.LENGTH_SHORT).show()
                }
            }
        }
        if (intent?.action == "show_progress") PhoneAccessibilityService.instance?.showProgress()
        if (intent?.action=="pause" && comparePhone?.comparison?.pauseFromNotification()==true) return START_STICKY
        if (intent?.action in setOf("pause", "resume", "cancel")) scope.launch {
            runCatching { controller.control(intent!!.action!!) }
        }
        return START_STICKY
    }
    override fun onBind(intent: Intent?): IBinder? = null
    override fun onDestroy() {
        controller.bridge.owner = "PAUSED"
        comparePhone?.comparison?.disconnect()
        comparePhone?.comparison = null
        comparePhone = null
        scope.cancel()
        // Persist the pause independently of the service job being cancelled.
        CoroutineScope(Dispatchers.IO).launch { runCatching { controller.control("pause") } }
        super.onDestroy()
    }
}
