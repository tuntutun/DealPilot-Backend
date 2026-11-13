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
    private val onOpen: () -> Unit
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
    private var progress: OverlayProgress? = null
    private val params = WindowManager.LayoutParams(
        min(dp(328), manager.currentWindowMetrics.bounds.width() - dp(24)), WindowManager.LayoutParams.WRAP_CONTENT,
        WindowManager.LayoutParams.TYPE_ACCESSIBILITY_OVERLAY,
        WindowManager.LayoutParams.FLAG_NOT_FOCUSABLE or WindowManager.LayoutParams.FLAG_NOT_TOUCH_MODAL,
        PixelFormat.TRANSLUCENT
    ).apply { gravity = Gravity.TOP or Gravity.LEFT; x = dp(12); y = dp(88) }

    fun update(status: JSONObject, foregroundAllowed: Boolean) {
        val next = OverlayProgress.from(status)
        val changedTask = progress?.taskId != next?.taskId
        progress = next
        visibility.update(next?.taskId, foregroundAllowed)
        if (next != null && visibility.visible && root == null) createView()
        title?.let { if (it.text.toString() != next?.title) it.text = next?.title.orEmpty() }
        body?.let { if (it.text.toString() != next?.body) it.text = next?.body.orEmpty() }
        pause?.isEnabled = next?.canPause == true
        if (changedTask) scroll?.scrollTo(0, 0)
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
    fun close() { visibility.update(null, false); sync(); root = null; title = null; body = null; scroll = null; pause = null }

    private fun sync() {
        if (visibility.visible && progress != null) {
            if (root == null) createView()
            if (!attached) { manager.addView(root, params); attached = true }
        } else if (attached) {
            // Remove the window itself: an invisible view can leave a covering
            // accessibility window in the input guard or the screenshot frame.
            manager.removeViewImmediate(root)
            attached = false
        }
    }

    private fun createView() {
        val panel = LinearLayout(service).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(dp(14), dp(6), dp(14), dp(10))
            background = GradientDrawable().apply { setColor(0xFFF6F9F5.toInt()); cornerRadius = dp(14).toFloat(); setStroke(dp(1), 0xFFD1DDD5.toInt()) }
            elevation = dp(6).toFloat()
        }
        val header = LinearLayout(service).apply { gravity = Gravity.CENTER_VERTICAL }
        val handle = TextView(service).apply {
            text = "任务进度 · 拖动可移动"; textSize = 14f; setTextColor(0xFF195D4B.toInt())
            contentDescription = "任务进度，拖动此处移动悬浮窗"
            setPadding(0, dp(12), 0, dp(12))
        }
        header.addView(handle, LinearLayout.LayoutParams(0, -2, 1f))
        header.addView(Button(service).apply {
            text = "隐藏"; textSize = 14f; setOnClickListener { hide() }
            contentDescription = "隐藏悬浮窗，可从通知栏的显示进度恢复"
        }, LinearLayout.LayoutParams(dp(72), dp(48)))
        panel.addView(header)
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
        content.addView(textColumn, FrameLayout.LayoutParams(-1, -2))
        panel.addView(content, LinearLayout.LayoutParams(-1, -2))
        scroll = content
        val actions = LinearLayout(service)
        pause = Button(service).apply { text = "暂停"; textSize = 14f; isEnabled = progress?.canPause == true; setOnClickListener { onPause() } }
        actions.addView(pause, LinearLayout.LayoutParams(0, dp(48), 1f))
        actions.addView(Button(service).apply { text = "打开任务"; textSize = 14f; setOnClickListener { onOpen() } }, LinearLayout.LayoutParams(0, dp(48), 1f))
        panel.addView(actions)
        panel.addView(TextView(service).apply {
            text = "隐藏后可从通知栏「显示进度」恢复"; textSize = 12f; setTextColor(0xFF52685E.toInt())
        })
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
    }
    private fun dp(value: Int) = (value * service.resources.displayMetrics.density).toInt()
}
