package com.dealpilot.mobile

import android.accessibilityservice.AccessibilityService
import android.accessibilityservice.GestureDescription
import android.app.KeyguardManager
import android.content.Intent
import android.graphics.Bitmap
import android.graphics.Path
import android.graphics.PixelFormat
import android.graphics.Rect
import android.os.Bundle
import android.os.Handler
import android.os.Looper
import android.os.PowerManager
import android.view.Display
import android.view.Gravity
import android.view.View
import android.view.WindowManager
import android.view.accessibility.AccessibilityEvent
import android.view.accessibility.AccessibilityNodeInfo
import android.view.accessibility.AccessibilityWindowInfo
import android.widget.Button
import android.widget.LinearLayout
import android.widget.TextView
import kotlinx.coroutines.delay
import kotlinx.coroutines.suspendCancellableCoroutine
import kotlinx.coroutines.withTimeout
import org.json.JSONArray
import org.json.JSONObject
import java.io.File
import java.security.MessageDigest
import java.util.UUID
import kotlin.coroutines.resume
import kotlin.coroutines.resumeWithException

class PhoneAccessibilityService : AccessibilityService() {
    companion object {
        @Volatile private var reference = java.lang.ref.WeakReference<PhoneAccessibilityService>(null)
        val instance: PhoneAccessibilityService? get() = reference.get()
    }
    private val handler = Handler(Looper.getMainLooper())
    private val epoch = UUID.randomUUID().toString()
    private var revision = 0L
    private var lastEvent = 0L
    private var overlay: LinearLayout? = null
    private var overlayParams: WindowManager.LayoutParams? = null
    private var lastScreenshotAt = 0L
    private var statusText: TextView? = null
    private var overlaySuppression = 0
    private val dispatched = LinkedHashSet<String>()
    private val shops = setOf("com.taobao.taobao", "com.tmall.wireless", "com.jingdong.app.mall")
    override fun onServiceConnected() { super.onServiceConnected(); reference = java.lang.ref.WeakReference(this) }
    private val transientTexts = TransientTextLog()
    override fun onAccessibilityEvent(event: AccessibilityEvent?) {
        recordTransient(event)
        if (event?.eventType in setOf(AccessibilityEvent.TYPE_WINDOWS_CHANGED, AccessibilityEvent.TYPE_WINDOW_STATE_CHANGED,
                AccessibilityEvent.TYPE_WINDOW_CONTENT_CHANGED, AccessibilityEvent.TYPE_VIEW_SCROLLED, AccessibilityEvent.TYPE_VIEW_TEXT_CHANGED)) {
            revision++; lastEvent = android.os.SystemClock.elapsedRealtime()
        }
    }
    private fun recordTransient(event: AccessibilityEvent?) {
        event ?: return
        val pkg = event.packageName?.toString().orEmpty()
        val now = android.os.SystemClock.elapsedRealtime()
        when (event.eventType) {
            // Toasts arrive as notification-state events without a Notification payload.
            AccessibilityEvent.TYPE_NOTIFICATION_STATE_CHANGED ->
                if (event.parcelableData !is android.app.Notification && (pkg in shops || pkg == "android" || pkg == "com.android.systemui"))
                    transientTexts.record("toast", pkg, event.text, now)
            // Short result popups in the shop apps announce their text on appearance.
            AccessibilityEvent.TYPE_WINDOW_STATE_CHANGED ->
                if (pkg in shops) transientTexts.record("window", pkg, event.text, now)
        }
    }
    override fun onInterrupt() { pauseAfterPermissionLoss() }
    override fun onUnbind(intent: Intent?): Boolean { reference.clear(); removeOverlay(); pauseAfterPermissionLoss(); return super.onUnbind(intent) }
    override fun onDestroy() { if (instance === this) reference.clear(); removeOverlay(); super.onDestroy() }
    private fun pauseAfterPermissionLoss() { (application as MobileApplication).controller.bridge.owner = "PAUSED" }
    private fun applicationRoot(): AccessibilityNodeInfo? {
        val visible = windows
        val selected = ForegroundWindowPolicy.select(visible.map {
            ObservedWindow(it.id, it.type == AccessibilityWindowInfo.TYPE_APPLICATION, it.isFocused, it.isActive, it.layer)
        })
        return visible.firstOrNull { it.id == selected }?.root
    }
    // INVISIBLE alone keeps the overlay window attached and touchable, so a
    // gesture under it would be swallowed. Make it untouchable while hidden.
    private fun setOverlayTouchable(touchable: Boolean) {
        val view = overlay ?: return
        val params = overlayParams ?: return
        val flags = if (touchable) params.flags and WindowManager.LayoutParams.FLAG_NOT_TOUCHABLE.inv()
            else params.flags or WindowManager.LayoutParams.FLAG_NOT_TOUCHABLE
        if (flags == params.flags) return
        params.flags = flags
        runCatching { (getSystemService(WINDOW_SERVICE) as WindowManager).updateViewLayout(view, params) }
    }
    private fun hideControls() { overlaySuppression++; overlay?.visibility = View.INVISIBLE; setOverlayTouchable(false) }
    private fun restoreControls() {
        overlaySuppression = (overlaySuppression - 1).coerceAtLeast(0)
        overlay?.visibility = if (overlaySuppression == 0) View.VISIBLE else View.INVISIBLE
        if (overlaySuppression == 0) setOverlayTouchable(true)
    }
    private fun ownOverlayBox(): WindowBox? {
        val view = overlay?.takeIf { it.isAttachedToWindow } ?: return null
        val origin = IntArray(2).also { view.getLocationOnScreen(it) }
        return WindowBox(origin[0], origin[1], origin[0] + view.width, origin[1] + view.height)
    }
    private fun screenReady() = (getSystemService(POWER_SERVICE) as PowerManager).isInteractive &&
        !(getSystemService(KEYGUARD_SERVICE) as KeyguardManager).isKeyguardLocked
    private data class Node(val json: JSONObject, val live: AccessibilityNodeInfo)
    private val maxNodes = 600
    private fun nodes(root: AccessibilityNodeInfo?): List<Node> {
        if (root == null) return emptyList()
        val result = mutableListOf<Node>()
        fun visit(node: AccessibilityNodeInfo, depth: Int, parent: String?) {
            if (depth > 40 || result.size >= maxNodes) return
            val rect = Rect().also { node.getBoundsInScreen(it) }
            val text = listOfNotNull(node.text?.toString(), node.contentDescription?.toString()).distinct().joinToString(" ").take(300)
            var nextParent = parent
            if (node.isVisibleToUser && rect.width() > 0 && rect.height() > 0 &&
                (text.isNotBlank() || node.isClickable || node.isEditable || node.viewIdResourceName != null)) {
                val ref = "n${result.size}"
                val json = JSONObject().put("ref", ref).put("text", text).put("resourceId", node.viewIdResourceName)
                    .put("className", node.className?.toString()).put("parentRef", parent)
                    .put("clickable", node.isClickable).put("editable", node.isEditable).put("focused", node.isFocused)
                    .put("selected", node.isSelected).put("checked", if (node.isCheckable) node.isChecked else JSONObject.NULL)
                    .put("value", node.text?.toString()).put("enabled", node.isEnabled)
                    .put("bounds", JSONObject().put("left", rect.left).put("top", rect.top).put("right", rect.right).put("bottom", rect.bottom))
                result += Node(json, node); nextParent = ref
            }
            for (index in 0 until node.childCount) node.getChild(index)?.let { visit(it, depth + 1, nextParent) }
        }
        visit(root, 0, null)
        return result
    }
    private fun snapshot(): JSONObject {
        val root = applicationRoot()
        val targets = JSONArray(nodes(root).map { it.json })
        val metrics = android.util.DisplayMetrics().also {
            (getSystemService(DISPLAY_SERVICE) as android.hardware.display.DisplayManager).getDisplay(Display.DEFAULT_DISPLAY).getRealMetrics(it)
        }
        val own = ownOverlayBox()
        val allWindows = JSONArray(windows.mapNotNull { window ->
            val box = Rect().also { window.getBoundsInScreen(it) }
            if (ForegroundWindowPolicy.isOwnOverlay(window.type, WindowBox(box.left, box.top, box.right, box.bottom),
                    AccessibilityWindowInfo.TYPE_ACCESSIBILITY_OVERLAY, own)) return@mapNotNull null
            JSONObject().put("id", window.id).put("type", window.type).put("layer", window.layer)
                .put("active", window.isActive).put("focused", window.isFocused)
                .put("bounds", JSONObject().put("left", box.left).put("top", box.top).put("right", box.right).put("bottom", box.bottom))
        })
        return JSONObject().put("protocol", 1).put("observerEpoch", epoch).put("stateVersion", revision)
            .put("packageName", root?.packageName?.toString().orEmpty()).put("windowId", root?.windowId ?: -1)
            .put("width", metrics.widthPixels).put("height", metrics.heightPixels)
            .put("targets", targets).put("windows", allWindows).put("screenReady", screenReady())
            .put("nativeTaskOwnsDevice", false).put("truncated", targets.length() >= maxNodes)
            .put("stable", android.os.SystemClock.elapsedRealtime() - lastEvent >= 180)
            .put("capturedAtMs", System.currentTimeMillis())
            .put("transientSequence", transientTexts.sequence)
            .put("transientTexts", transientTexts.snapshot(android.os.SystemClock.elapsedRealtime()))
    }
    fun state(): JSONObject = JSONObject().put("ok", true).put("state", snapshot())
    fun restoreShop(platform: String): JSONObject {
        val candidates = if (platform == "JD") listOf("com.jingdong.app.mall") else listOf("com.taobao.taobao", "com.tmall.wireless")
        val current = applicationRoot()?.packageName?.toString()
        if (current in candidates) return JSONObject().put("ok", true).put("launched", JSONObject.NULL).put("foreground", current)
        // Only leave DealPilot itself; never pull the shop over another app the user opened.
        if (current != packageName) return JSONObject().put("ok", true).put("launched", JSONObject.NULL).put("foreground", current.orEmpty())
        val pkg = candidates.firstOrNull { packageManager.getLaunchIntentForPackage(it) != null } ?: error("本次购物平台尚未安装")
        startActivity(packageManager.getLaunchIntentForPackage(pkg)!!.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK))
        return JSONObject().put("ok", true).put("launched", pkg).put("foreground", current)
    }
    private fun sameSurface(a: JSONObject, b: JSONObject): Boolean =
        a.optString("observerEpoch") == b.optString("observerEpoch") && a.optString("packageName") == b.optString("packageName") &&
            a.optInt("windowId") == b.optInt("windowId") && a.optInt("width") == b.optInt("width") && a.optInt("height") == b.optInt("height")

    private suspend fun awaitQuiet(maxMs: Long) {
        val deadline = android.os.SystemClock.elapsedRealtime() + maxMs
        delay(80)
        while (android.os.SystemClock.elapsedRealtime() - lastEvent < 180 && android.os.SystemClock.elapsedRealtime() < deadline) delay(60)
    }

    private suspend fun screenshotOnce(): Bitmap = withTimeout(5000) { suspendCancellableCoroutine<Bitmap> { continuation ->
        takeScreenshot(Display.DEFAULT_DISPLAY, mainExecutor, object : TakeScreenshotCallback {
            override fun onSuccess(result: ScreenshotResult) {
                val buffer = result.hardwareBuffer
                val hardware = Bitmap.wrapHardwareBuffer(buffer, result.colorSpace)
                val copy = hardware?.copy(Bitmap.Config.ARGB_8888, false)
                hardware?.recycle(); buffer.close()
                if (continuation.isActive) {
                    if (copy != null) continuation.resume(copy) else continuation.resumeWithException(ScreenshotFailure(-1))
                } else copy?.recycle()
            }
            override fun onFailure(errorCode: Int) {
                if (continuation.isActive) continuation.resumeWithException(ScreenshotFailure(errorCode))
            }
        })
    } }

    private class ScreenshotFailure(val code: Int) : IllegalStateException("系统截图暂不可用（$code）")

    // Android rate-limits accessibility screenshots (about one per 333 ms).
    private suspend fun screenshot(): Bitmap {
        var failure: ScreenshotFailure? = null
        repeat(3) {
            val wait = 350 - (android.os.SystemClock.elapsedRealtime() - lastScreenshotAt)
            if (wait > 0) delay(wait)
            try {
                return screenshotOnce().also { lastScreenshotAt = android.os.SystemClock.elapsedRealtime() }
            } catch (error: ScreenshotFailure) {
                lastScreenshotAt = android.os.SystemClock.elapsedRealtime()
                failure = error
                delay(400)
            }
        }
        throw failure ?: ScreenshotFailure(-1)
    }

    suspend fun observe(path: String): JSONObject {
        check(Looper.myLooper() == Looper.getMainLooper())
        if (!screenReady()) return JSONObject().put("ok", false).put("error", "screen_not_ready").put("message", "请亮屏解锁后继续任务")
        val destination = File(path).canonicalFile
        require(destination.path.startsWith(filesDir.canonicalPath + "/mobile-data/"))
        hideControls()
        try {
            // Retry while the page is still scrolling or loading, so the PNG and
            // the native tree describe the same layout. Text-only changes such
            // as countdowns do not count as motion.
            for (attempt in 0 until 3) {
                awaitQuiet(600)
                val before = snapshot()
                val bitmap = try { screenshot() } catch (error: ScreenshotFailure) {
                    return JSONObject().put("ok", false).put("error", "screenshot_unavailable").put("message", error.message)
                }
                try {
                    val after = snapshot()
                    val sameWindow = sameSurface(before, after) && bitmap.width == after.optInt("width") && bitmap.height == after.optInt("height")
                    val sameLayout = ForegroundWindowPolicy.sameLayout(before.getJSONArray("targets"), after.getJSONArray("targets"))
                    if ((sameWindow && sameLayout) || attempt == 2) {
                        destination.parentFile!!.mkdirs()
                        destination.outputStream().use { check(bitmap.compress(Bitmap.CompressFormat.PNG, 100, it)) }
                        return JSONObject().put("ok", true).put("state", after).put("consistent", sameWindow && sameLayout)
                            .put("window_consistent", sameWindow).put("layout_stable", sameLayout).put("capture_attempts", attempt + 1)
                    }
                } finally { bitmap.recycle() }
            }
            error("unreachable")
        } finally { restoreControls() }
    }

    private fun receipt(ok: Boolean, sent: Boolean, error: String? = null) = JSONObject().put("ok", ok).put("sent", sent)
        .put("system_accepted", ok).put("effect_verified", false).apply { if (error != null) put("error", error) }

    suspend fun execute(input: JSONObject, owner: String, taskId: String?): JSONObject {
        check(Looper.myLooper() == Looper.getMainLooper())
        val id = input.getString("request_id")
        if (owner != "AGENT" || taskId != input.getString("task_id")) return receipt(false, false, "manual_owner")
        if (id in dispatched) return receipt(false, false, "action_already_sent")
        if (!screenReady()) return receipt(false, false, "screen_not_ready")
        val expected = input.getJSONObject("expected")
        if (!sameSurface(expected, snapshot())) return receipt(false, false, "page_state_changed")
        val kind = input.getString("action")
        val args = input.getJSONObject("args")
        if (kind !in setOf("tap", "swipe", "type_text", "back", "open_app", "open_link")) return receipt(false, false, "unsupported_action")
        if (kind !in setOf("open_app", "open_link") && expected.optString("packageName") !in shops) return receipt(false, false, "unsupported_foreground")
        val label = args.optString("target_text")
        val authorizedClaim = PromotionClaimPolicy.permits(label, args.optString("native_intent"),
            args.optBoolean("verified_promotion_claim"), args.optBoolean("verified_free_global_red_packet"))
        if (CommerceControlPolicy.blocked(label) && !authorizedClaim) return receipt(false, false, "prohibited_commerce_action")
        val target = input.optJSONObject("target")
        val live = nodes(applicationRoot())
        var rebound: Node? = null
        if (target != null) {
            rebound = live.singleOrNull { node ->
                node.json.optString("text") == target.optString("text") && node.json.optString("resourceId") == target.optString("resourceId") &&
                    node.json.optString("className") == target.optString("className") &&
                    listOf("left", "top", "right", "bottom").all { edge ->
                        node.json.getJSONObject("bounds").optInt(edge, -1) == target.getJSONObject("bounds").optInt(edge, -1)
                    }
            }
            if (rebound == null || !rebound.live.isEnabled) return receipt(false, false, "target_changed")
        }
        if (kind == "type_text" && (rebound == null || !rebound.live.isEditable)) return receipt(false, false, "input_target_changed")
        hideControls()
        try {
            delay(80)
            val bridge = (application as MobileApplication).controller.bridge
            if (bridge.owner != "AGENT" || bridge.ownerTask != taskId || !sameSurface(expected, snapshot())) return receipt(false, false, "page_state_changed")
            if (kind == "tap" || kind == "swipe") {
                // A swipe starting under another window is delivered to that window.
                val px = args.getInt(if (kind == "tap") "x" else "x1")
                val py = args.getInt(if (kind == "tap") "y" else "y1")
                val current = snapshot()
                val visible = current.getJSONArray("windows")
                val inputWindows = (0 until visible.length()).map { index ->
                    val window = visible.getJSONObject(index)
                    val box = window.getJSONObject("bounds")
                    InputWindow(window.getInt("id"), window.getInt("layer"), box.getInt("left"), box.getInt("top"), box.getInt("right"), box.getInt("bottom"))
                }
                if (ForegroundWindowPolicy.pointCovered(current.getInt("windowId"), px, py, inputWindows))
                    return receipt(false, false, "input_point_obscured")
            }
            dispatched += id
            while (dispatched.size > 8192) dispatched.remove(dispatched.first())
            return when (kind) {
                "open_app", "open_link" -> {
                    val packages = args.getJSONArray("packages")
                    val pkg = (0 until packages.length()).map { packages.getString(it) }.firstOrNull {
                        it in shops && packageManager.getLaunchIntentForPackage(it) != null
                    } ?: return receipt(false, false, "app_not_installed")
                    val intent = if (kind == "open_link") Intent(Intent.ACTION_VIEW, android.net.Uri.parse(args.getString("url"))).setPackage(pkg)
                        else packageManager.getLaunchIntentForPackage(pkg)!!
                    if (kind == "open_app" && args.optBoolean("search_home"))
                        intent.addFlags(Intent.FLAG_ACTIVITY_CLEAR_TOP or Intent.FLAG_ACTIVITY_SINGLE_TOP)
                    intent.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
                    startActivity(intent)
                    receipt(true, true)
                }
                "back" -> { val ok = performGlobalAction(GLOBAL_ACTION_BACK); receipt(ok, ok) }
                "type_text" -> {
                    val ok = rebound!!.live.performAction(AccessibilityNodeInfo.ACTION_SET_TEXT, Bundle().apply {
                        putCharSequence(AccessibilityNodeInfo.ACTION_ARGUMENT_SET_TEXT_CHARSEQUENCE, args.getString("text"))
                    })
                    receipt(ok, ok)
                }
                else -> {
                    val path = Path()
                    val duration = if (kind == "tap") {
                        path.moveTo(args.getInt("x").toFloat(), args.getInt("y").toFloat()); 120L
                    } else {
                        path.moveTo(args.getInt("x1").toFloat(), args.getInt("y1").toFloat())
                        path.lineTo(args.getInt("x2").toFloat(), args.getInt("y2").toFloat()); args.optLong("duration_ms", 350)
                    }
                    var sent = false
                    val ok = withTimeout(5000) { suspendCancellableCoroutine<Boolean> { continuation ->
                        sent = dispatchGesture(GestureDescription.Builder().addStroke(GestureDescription.StrokeDescription(path, 0, duration)).build(), object : GestureResultCallback() {
                            override fun onCompleted(gestureDescription: GestureDescription?) { if (continuation.isActive) continuation.resume(true) }
                            override fun onCancelled(gestureDescription: GestureDescription?) { if (continuation.isActive) continuation.resume(false) }
                        }, handler)
                        if (!sent && continuation.isActive) continuation.resume(false)
                    } }
                    receipt(ok, sent, if (ok) null else "gesture_not_confirmed")
                }
            }
        } finally { restoreControls() }
    }

    fun showStatus(status: JSONObject) {
        val task = status.optJSONObject("task")
        if (task == null || task.optString("status") in setOf("COMPLETED", "ERROR", "CANCELLED") || applicationRoot()?.packageName?.toString() == packageName) { removeOverlay(); return }
        // Status polling must not create a visible overlay while capture/input
        // is suspended waiting for an Android callback.
        if (overlaySuppression > 0) return
        if (overlay == null) {
            val row = LinearLayout(this).apply { orientation = LinearLayout.VERTICAL; setPadding(12, 8, 12, 8); setBackgroundColor(0xEEF5F8F2.toInt()) }
            statusText = TextView(this).apply { textSize = 12f; setTextColor(0xFF1C5044.toInt()); maxLines = 3 }
            row.addView(statusText)
            val buttons = LinearLayout(this)
            buttons.addView(Button(this).apply { text = "暂停"; textSize = 11f; setOnClickListener { MobileService.send(this@PhoneAccessibilityService, "pause") } })
            buttons.addView(Button(this).apply { text = "打开任务"; textSize = 11f; setOnClickListener { startActivity(Intent(this@PhoneAccessibilityService, MainActivity::class.java).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_SINGLE_TOP)) } })
            row.addView(buttons)
            val params = WindowManager.LayoutParams((210 * resources.displayMetrics.density).toInt(), WindowManager.LayoutParams.WRAP_CONTENT,
                WindowManager.LayoutParams.TYPE_ACCESSIBILITY_OVERLAY, WindowManager.LayoutParams.FLAG_NOT_FOCUSABLE or WindowManager.LayoutParams.FLAG_NOT_TOUCH_MODAL,
                PixelFormat.TRANSLUCENT).apply { gravity = Gravity.TOP or Gravity.END; y = (90 * resources.displayMetrics.density).toInt() }
            (getSystemService(WINDOW_SERVICE) as WindowManager).addView(row, params)
            overlay = row
            overlayParams = params
        }
        statusText?.text = "DealPilot · ${task.optString("side")} · ${task.optString("phase")}\n${task.optJSONObject("manual_request")?.optString("title") ?: task.optString("status")}"
    }
    private fun removeOverlay() { overlay?.let { runCatching { (getSystemService(WINDOW_SERVICE) as WindowManager).removeView(it) } }; overlay = null; overlayParams = null; statusText = null }
}
