package com.dealpilot.mobile

import android.accessibilityservice.AccessibilityService
import android.content.Context
import android.graphics.PixelFormat
import android.graphics.drawable.GradientDrawable
import android.view.Gravity
import android.view.MotionEvent
import android.view.View
import android.view.ViewConfiguration
import android.view.WindowManager
import android.widget.Button
import android.widget.FrameLayout
import android.widget.LinearLayout
import android.widget.ScrollView
import android.widget.TextView
import org.json.JSONObject
import kotlin.math.abs
import kotlin.math.min

/** One readable, movable window. The notification restores it after Hide. */
internal class TaskProgressOverlay(
    private val service: AccessibilityService,
    private val onPause: () -> Unit,
    private val onOpen: () -> Unit,
    private val onChoice: (String,String,String) -> Unit
) {
    private val manager = service.getSystemService(Context.WINDOW_SERVICE) as WindowManager
    private val preferences = service.getSharedPreferences("task-overlay", Context.MODE_PRIVATE)
    private val visibility = OverlayVisibility(preferences.getString("hidden_task_id", null))
    private var root: LinearLayout? = null
    private var title: TextView? = null
    private var body: TextView? = null
    private var scroll: ScrollView? = null
    private var pause: Button? = null
    private var attached = false
    var removedWindowId: Int? = null
        private set
    fun diagnostics() = JSONObject().put("attached",attached).put("suppressed",visibility.suppressed)
        .put("removedWindowId",removedWindowId).put("viewAttached",root?.isAttachedToWindow == true)
    private var progress: OverlayProgress? = null
    private var handleView: TextView? = null
    private var primary: Button? = null
    private var moreChoices: LinearLayout? = null
    private var toolbar: LinearLayout? = null
    private var footer: TextView? = null
    private var expanded = false
    private var pending: String? = null
    private val params = WindowManager.LayoutParams(
        min(dp(328), manager.currentWindowMetrics.bounds.width() - dp(24)), WindowManager.LayoutParams.WRAP_CONTENT,
        WindowManager.LayoutParams.TYPE_ACCESSIBILITY_OVERLAY,
        WindowManager.LayoutParams.FLAG_NOT_FOCUSABLE or WindowManager.LayoutParams.FLAG_NOT_TOUCH_MODAL,
        PixelFormat.TRANSLUCENT
    ).apply { gravity = Gravity.TOP or Gravity.LEFT; x = dp(12); y = dp(88) }

    fun update(status: JSONObject, foregroundAllowed: Boolean) {
        val next = OverlayProgress.from(status)
        val changedTask = progress?.taskId != next?.taskId
        val redraw = next != progress
        if (progress?.invitation != next?.invitation || changedTask) pending = null
        if (changedTask) expanded = false
        progress = next
        visibility.update(next?.taskId, foregroundAllowed)
        if (next != null && visibility.visible && root == null) createView()
        title?.let { if (it.text.toString() != next?.title) it.text = next?.title.orEmpty() }
        body?.let { if (it.text.toString() != next?.body) it.text = next?.body.orEmpty() }
        pause?.isEnabled = next?.canPause == true
        if (changedTask) scroll?.scrollTo(0, 0)
        if (redraw) renderChoices()
        sync()
    }

    fun hide() {
        visibility.hide()
        preferences.edit().putString("hidden_task_id", visibility.hiddenTaskId).apply()
        sync()
    }
    fun show() { visibility.show(); preferences.edit().remove("hidden_task_id").apply(); sync() }
    fun suppress() { visibility.suppress(); sync() }
    fun restore(foregroundAllowed: Boolean) { visibility.update(progress?.taskId, foregroundAllowed); visibility.restore(); sync() }
    fun close() { visibility.update(null, false); sync(); root = null; title = null; body = null; scroll = null; pause = null; primary = null; moreChoices = null; handleView = null; toolbar = null; footer = null }
    fun choiceFailed() { pending = null; renderChoices() }

    private fun sendChoice(choice: String) {
        val value = progress ?: return
        if (value.invitation.isBlank() || pending == value.invitation) return
        pending = value.invitation
        renderChoices()
        onChoice(value.taskId,value.invitation,choice)
    }

    private fun renderChoices() {
        val value = progress ?: return
        val full = !value.guided || expanded
        val bounds = manager.currentWindowMetrics.bounds
        val width = min(dp(if (full) 328 else 246),bounds.width()-dp(24))
        if (params.width != width) {
            params.width = width
            params.x = params.x.coerceIn(0,(bounds.width()-width).coerceAtLeast(0))
            if (attached) manager.updateViewLayout(root,params)
        }
        handleView?.text = if (value.guided) value.headline + if (expanded) "  ▾" else "  ▸" else "任务进度 · 拖动可移动"
        scroll?.visibility = if (full) View.VISIBLE else View.GONE
        toolbar?.visibility = if (full) View.VISIBLE else View.GONE
        footer?.visibility = if (full) View.VISIBLE else View.GONE
        val choices = value.choices
        primary?.apply {
            visibility = if (choices.isEmpty()) View.GONE else View.VISIBLE
            text = if (pending == value.invitation) "已收到，处理中…" else choices.firstOrNull()?.second.orEmpty()
            isEnabled = pending != value.invitation
            setOnClickListener { choices.firstOrNull()?.let { sendChoice(it.first) } }
        }
        moreChoices?.apply {
            removeAllViews()
            for ((id,label) in choices.drop(1)) addView(Button(service).apply {
                text = label; isEnabled = pending != value.invitation; setOnClickListener { sendChoice(id) }
            }, LinearLayout.LayoutParams(-1,dp(48)))
        }
    }

    private fun sync() {
        if (visibility.visible && progress != null) {
            if (root == null) createView()
            if (!attached) { manager.addView(root, params); attached = true }
        } else if (attached) {
            // Remove the window itself: an invisible view can leave a covering
            // accessibility window in the input guard or the screenshot frame.
            removedWindowId = root?.createAccessibilityNodeInfo()?.windowId?.takeIf { it >= 0 }
            manager.removeViewImmediate(root)
            attached = false
        }
    }

    private fun createView() {
        if (progress?.guided == true) params.y = manager.currentWindowMetrics.bounds.height()/4
        val panel = LinearLayout(service).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(dp(14), dp(6), dp(14), dp(10))
            background = GradientDrawable().apply { setColor(0xFFF6F9F5.toInt()); cornerRadius = dp(14).toFloat(); setStroke(dp(1), 0xFFD1DDD5.toInt()) }
            elevation = dp(6).toFloat()
        }
        val header = LinearLayout(service).apply { gravity = Gravity.CENTER_VERTICAL }
        val handle = TextView(service).apply {
            text = "任务进度 · 拖动可移动"; textSize = 14f; setTextColor(0xFF195D4B.toInt())
            contentDescription = "任务进度，点按展开或收起，拖动可移动悬浮窗"
            setOnClickListener { expanded = !expanded; renderChoices() }
            setPadding(0, dp(12), 0, dp(12))
        }
        handleView = handle
        header.addView(handle, LinearLayout.LayoutParams(0, -2, 1f))
        header.addView(Button(service).apply {
            text = "隐藏"; textSize = 14f; setOnClickListener { hide() }
            contentDescription = "隐藏悬浮窗，可从通知栏的显示进度恢复"
        }, LinearLayout.LayoutParams(dp(72), dp(48)))
        panel.addView(header)
        primary = Button(service).apply { visibility = View.GONE }.also { panel.addView(it, LinearLayout.LayoutParams(-1,dp(48))) }
        val maxBodyHeight = (manager.currentWindowMetrics.bounds.height() * 0.46).toInt()
        val content = object : ScrollView(service) {
            override fun onMeasure(widthMeasureSpec: Int, heightMeasureSpec: Int) {
                val available = if (View.MeasureSpec.getMode(heightMeasureSpec) == View.MeasureSpec.UNSPECIFIED) maxBodyHeight
                    else min(maxBodyHeight, View.MeasureSpec.getSize(heightMeasureSpec))
                super.onMeasure(widthMeasureSpec, View.MeasureSpec.makeMeasureSpec(available, View.MeasureSpec.AT_MOST))
            }
        }.apply { isFillViewport = false }
        val textColumn = LinearLayout(service).apply { orientation = LinearLayout.VERTICAL }
        title = TextView(service).apply {
            text = progress?.title.orEmpty(); textSize = 16f; setTextColor(0xFF163D33.toInt())
            setPadding(0, dp(4), 0, dp(10)); setLineSpacing(dp(2).toFloat(), 1f)
        }
        body = TextView(service).apply {
            text = progress?.body.orEmpty(); textSize = 14f; setTextColor(0xFF263D34.toInt())
            setLineSpacing(dp(3).toFloat(), 1f)
        }
        textColumn.addView(title, LinearLayout.LayoutParams(-1, -2))
        textColumn.addView(body, LinearLayout.LayoutParams(-1, -2))
        moreChoices = LinearLayout(service).apply { orientation = LinearLayout.VERTICAL }.also { textColumn.addView(it) }
        content.addView(textColumn, FrameLayout.LayoutParams(-1, -2))
        panel.addView(content, LinearLayout.LayoutParams(-1, -2))
        scroll = content
        val actions = LinearLayout(service)
        toolbar = actions
        pause = Button(service).apply { text = "暂停"; textSize = 14f; isEnabled = progress?.canPause == true; setOnClickListener { onPause() } }
        actions.addView(pause, LinearLayout.LayoutParams(0, dp(48), 1f))
        actions.addView(Button(service).apply { text = "打开任务"; textSize = 14f; setOnClickListener { onOpen() } }, LinearLayout.LayoutParams(0, dp(48), 1f))
        panel.addView(actions)
        footer = TextView(service).apply {
            text = "隐藏后可从通知栏「显示进度」恢复"; textSize = 12f; setTextColor(0xFF52685E.toInt())
        }.also { panel.addView(it) }
        var startX = 0; var startY = 0; var downX = 0f; var downY = 0f; var moving = false
        val slop = ViewConfiguration.get(service).scaledTouchSlop
        handle.setOnTouchListener { view, event ->
            when (event.actionMasked) {
                MotionEvent.ACTION_DOWN -> { startX = params.x; startY = params.y; downX = event.rawX; downY = event.rawY; moving = false; true }
                MotionEvent.ACTION_MOVE -> {
                    val dx = event.rawX - downX; val dy = event.rawY - downY
                    moving = moving || abs(dx) > slop || abs(dy) > slop
                    if (moving) {
                        val bounds = manager.currentWindowMetrics.bounds
                        params.x = (startX + dx.toInt()).coerceIn(0, (bounds.width() - panel.width).coerceAtLeast(0))
                        params.y = (startY + dy.toInt()).coerceIn(dp(24), (bounds.height() - panel.height - dp(24)).coerceAtLeast(dp(24)))
                        if (attached) manager.updateViewLayout(panel, params)
                    }
                    true
                }
                MotionEvent.ACTION_UP -> { if (!moving) view.performClick(); true }
                MotionEvent.ACTION_CANCEL -> true
                else -> false
            }
        }
        root = panel
        renderChoices()
    }
    private fun dp(value: Int) = (value * service.resources.displayMetrics.density).toInt()
}
