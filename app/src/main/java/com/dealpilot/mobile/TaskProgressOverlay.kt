package com.dealpilot.mobile

import android.accessibilityservice.AccessibilityService
import android.content.Context
import android.graphics.PixelFormat
import android.graphics.Typeface
import android.content.res.ColorStateList
import android.graphics.drawable.RippleDrawable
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
    private val onOpen: (String) -> Unit,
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
    private var detailsExpanded = false
    private var detailsToggle: Button? = null
    private var pending: String? = null
    private val params = WindowManager.LayoutParams(
        min(dp(350), manager.currentWindowMetrics.bounds.width() - dp(24)), WindowManager.LayoutParams.WRAP_CONTENT,
        WindowManager.LayoutParams.TYPE_ACCESSIBILITY_OVERLAY,
        WindowManager.LayoutParams.FLAG_NOT_FOCUSABLE or WindowManager.LayoutParams.FLAG_NOT_TOUCH_MODAL,
        PixelFormat.TRANSLUCENT
    ).apply { gravity = Gravity.TOP or Gravity.LEFT; x = dp(12); y = dp(88) }

    fun update(status: JSONObject, foregroundAllowed: Boolean) {
        val next = OverlayProgress.from(status)
        val changedTask = progress?.taskId != next?.taskId
        val redraw = next != progress
        val invitationChanged = progress?.invitation != next?.invitation
        if (invitationChanged || changedTask) {
            pending = null
            expanded = next != null && (!next.guided || next.choices.isNotEmpty())
            detailsExpanded = false
        }
        progress = next
        visibility.update(next?.taskId, foregroundAllowed)
        if (next != null && visibility.visible && root == null) createView()
        title?.let { if (it.text.toString() != next?.title) it.text = next?.title.orEmpty() }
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
    fun close() { visibility.update(null, false); sync(); root = null; title = null; body = null; scroll = null; pause = null; primary = null; moreChoices = null; handleView = null; toolbar = null; footer = null; detailsToggle = null; detailsExpanded = false }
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
        val full = expanded
        val bounds = manager.currentWindowMetrics.bounds
        val width = min(dp(if (full) 350 else 246),bounds.width()-dp(24))
        if (params.width != width) {
            params.width = width
            params.x = params.x.coerceIn(0,(bounds.width()-width).coerceAtLeast(0))
            if (attached) manager.updateViewLayout(root,params)
        }
        handleView?.text = if (full) "✦ DealPilot · 购物助手  ▾" else "✦ DealPilot · ${value.state}  ▸"
        handleView?.contentDescription = if (full) "收起购物助手，拖动可移动" else "展开购物助手，${value.headline.ifBlank { value.state }}，拖动可移动"
        body?.text = if (detailsExpanded || !value.guided) value.body else value.summary
        detailsToggle?.apply {
            visibility = if (full && value.guided) View.VISIBLE else View.GONE
            text = if (detailsExpanded) "收起完整进度" else "查看完整进度"
        }
        scroll?.visibility = if (full) View.VISIBLE else View.GONE
        toolbar?.visibility = if (full) View.VISIBLE else View.GONE
        footer?.visibility = if (full) View.VISIBLE else View.GONE
        val choices = value.choices
        primary?.apply {
            visibility = if (!full || choices.isEmpty()) View.GONE else View.VISIBLE
            text = if (pending == value.invitation) "已收到，处理中…" else choices.firstOrNull()?.second.orEmpty()
            isEnabled = pending != value.invitation
            setOnClickListener { choices.firstOrNull()?.let { sendChoice(it.first) } }
        }
        moreChoices?.apply {
            removeAllViews()
            for ((id,label) in choices.drop(1)) addView(actionButton(label).apply {
                isEnabled = pending != value.invitation; setOnClickListener { sendChoice(id) }
            }, LinearLayout.LayoutParams(-1, -2).apply { topMargin = dp(8) })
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
        if (progress?.guided == true) params.y = manager.currentWindowMetrics.bounds.height()/2
        val panel = LinearLayout(service).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(dp(17), dp(4), dp(17), dp(14))
            background = GradientDrawable().apply { setColor(0xFF20382F.toInt()); cornerRadius = dp(22).toFloat(); setStroke(dp(1), 0xFF3E5D4C.toInt()) }
            elevation = dp(10).toFloat()
        }
        val header = LinearLayout(service).apply { gravity = Gravity.CENTER_VERTICAL }
        val handle = TextView(service).apply {
            text = "✦ DealPilot · 购物助手"; textSize = 13f; setTextColor(0xFFC6DFCF.toInt()); minHeight = dp(48)
            contentDescription = "任务进度，点按展开或收起，拖动可移动悬浮窗"
            setOnClickListener { expanded = !expanded; renderChoices() }
            setPadding(0, dp(12), 0, dp(12))
        }
        handleView = handle
        header.addView(handle, LinearLayout.LayoutParams(0, -2, 1f))
        header.addView(actionButton("隐藏").apply {
            textSize = 12f; setOnClickListener { hide() }
            contentDescription = "隐藏悬浮窗，可从通知栏的显示进度恢复"
        }, LinearLayout.LayoutParams(dp(56), dp(48)))
        panel.addView(header)
        val maxBodyHeight = (manager.currentWindowMetrics.bounds.height() * 0.38).toInt()
        val content = object : ScrollView(service) {
            override fun onMeasure(widthMeasureSpec: Int, heightMeasureSpec: Int) {
                val available = if (View.MeasureSpec.getMode(heightMeasureSpec) == View.MeasureSpec.UNSPECIFIED) maxBodyHeight
                    else min(maxBodyHeight, View.MeasureSpec.getSize(heightMeasureSpec))
                super.onMeasure(widthMeasureSpec, View.MeasureSpec.makeMeasureSpec(available, View.MeasureSpec.AT_MOST))
            }
        }.apply { isFillViewport = false }
        val textColumn = LinearLayout(service).apply { orientation = LinearLayout.VERTICAL }
        title = TextView(service).apply {
            text = progress?.title.orEmpty(); textSize = 17f; setTextColor(0xFFF4FAF6.toInt()); typeface = Typeface.create("sans-serif", Typeface.BOLD)
            setPadding(0, dp(4), 0, dp(10)); setLineSpacing(dp(2).toFloat(), 1f)
        }
        body = TextView(service).apply {
            text = progress?.summary.orEmpty(); textSize = 14f; setTextColor(0xFFC1D3C7.toInt())
            setLineSpacing(dp(3).toFloat(), 1f)
        }
        textColumn.addView(title, LinearLayout.LayoutParams(-1, -2))
        textColumn.addView(body, LinearLayout.LayoutParams(-1, -2))
        detailsToggle = actionButton("查看完整进度").apply {
            textSize = 12f
            setOnClickListener { detailsExpanded = !detailsExpanded; renderChoices() }
        }.also { textColumn.addView(it, LinearLayout.LayoutParams(-1, -2)) }
        moreChoices = LinearLayout(service).apply { orientation = LinearLayout.VERTICAL }.also { textColumn.addView(it) }
        content.addView(textColumn, FrameLayout.LayoutParams(-1, -2))
        panel.addView(content, LinearLayout.LayoutParams(-1, -2))
        scroll = content
        primary = actionButton("", primary = true).apply { visibility = View.GONE }
            .also { panel.addView(it, LinearLayout.LayoutParams(-1, -2).apply { topMargin = dp(10) }) }
        val actions = LinearLayout(service)
        toolbar = actions
        pause = actionButton("暂停").apply { isEnabled = progress?.canPause == true; setOnClickListener { onPause() } }
        actions.addView(pause, LinearLayout.LayoutParams(0, dp(48), 1f))
        actions.addView(actionButton("查看比价").apply { setOnClickListener { progress?.taskId?.takeIf(String::isNotBlank)?.let(onOpen) } }, LinearLayout.LayoutParams(0, dp(48), 1f))
        panel.addView(actions)
        footer = TextView(service).apply {
            text = "可拖动位置 · 隐藏后从通知栏恢复"; textSize = 12f; setTextColor(0xFFB2C9BB.toInt())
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
        // Expanding a saved position must not push the primary action below the screen.
        panel.addOnLayoutChangeListener { _, _, _, _, _, _, _, _, _ ->
            val bounds = manager.currentWindowMetrics.bounds
            val safeY = params.y.coerceIn(dp(24), (bounds.height() - panel.height - dp(24)).coerceAtLeast(dp(24)))
            val safeX = params.x.coerceIn(0, (bounds.width() - panel.width).coerceAtLeast(0))
            if (params.x != safeX || params.y != safeY) {
                params.x = safeX; params.y = safeY
                if (attached) manager.updateViewLayout(panel, params)
            }
        }
        root = panel
        renderChoices()
    }
    private fun actionButton(label: String, primary: Boolean = false): Button = Button(service).apply {
        text = label; textSize = if (primary) 15f else 14f; isAllCaps = false
        minHeight = dp(48); minimumHeight = dp(48); minWidth = 0; minimumWidth = 0
        setPadding(dp(12), dp(10), dp(12), dp(10))
        setTextColor(ColorStateList(arrayOf(intArrayOf(-android.R.attr.state_enabled), intArrayOf()),
            intArrayOf(if (primary) 0xFF4C6A57.toInt() else 0xFF91AB9C.toInt(), if (primary) 0xFF193B2C.toInt() else 0xFFC6DFCF.toInt())))
        val surface = GradientDrawable().apply {
            setColor(if (primary) 0xFFC1F1D5.toInt() else 0xFF20382F.toInt())
            cornerRadius = dp(13).toFloat()
        }
        background = RippleDrawable(ColorStateList.valueOf(0x224D8B67), surface, null)
    }
    private fun dp(value: Int) = (value * service.resources.displayMetrics.density).toInt()
}
