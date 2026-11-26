package com.dealpilot.mobile

import android.accessibilityservice.AccessibilityService
import android.content.Context
import android.content.res.ColorStateList
import android.graphics.PixelFormat
import android.graphics.Typeface
import android.graphics.drawable.GradientDrawable
import android.graphics.drawable.RippleDrawable
import android.view.Gravity
import android.view.MotionEvent
import android.view.View
import android.view.ViewConfiguration
import android.view.WindowManager
import android.widget.Button
import android.widget.FrameLayout
import android.widget.LinearLayout
import android.widget.ProgressBar
import android.widget.ScrollView
import android.widget.TextView
import org.json.JSONObject
import kotlin.math.abs
import kotlin.math.min

/** One movable, opaque card: the current action and the user's next step. */
internal class TaskProgressOverlay(
    private val service: AccessibilityService,
    private val onControl: (String, String) -> Unit,
    private val onOpen: (String) -> Unit,
    private val onChoice: (String, String, String) -> Unit
) {
    private val manager = service.getSystemService(Context.WINDOW_SERVICE) as WindowManager
    private val preferences = service.getSharedPreferences("task-overlay", Context.MODE_PRIVATE)
    private val visibility = OverlayVisibility(preferences.getString("hidden_task_id", null))
    private var root: LinearLayout? = null
    private var content: ScrollView? = null
    private var heading: TextView? = null
    private var instruction: TextView? = null
    private var actor: TextView? = null
    private var instructionRow: LinearLayout? = null
    private var handleView: TextView? = null
    private var stepView: TextView? = null
    private var collapseButton: Button? = null
    private var separator: View? = null
    private var progressBar: ProgressBar? = null
    private var primary: Button? = null
    private var secondary: Button? = null
    private var actionRow: LinearLayout? = null
    private var menu: LinearLayout? = null
    private var feedbackView: TextView? = null
    private var attached = false
    var removedWindowId: Int? = null
        private set
    fun diagnostics() = JSONObject().put("attached", attached).put("suppressed", visibility.suppressed)
        .put("removedWindowId", removedWindowId).put("viewAttached", root?.isAttachedToWindow == true)
    private var progress: OverlayProgress? = null
    private var expanded = true
    private var menuExpanded = false
    private var stopConfirmation = false
    private var manual = false
    private var pending: String? = null
    private var pendingControl: String? = null
    private var feedback = ""
    private val params = WindowManager.LayoutParams(
        min(dp(350), manager.currentWindowMetrics.bounds.width() - dp(24)), WindowManager.LayoutParams.WRAP_CONTENT,
        WindowManager.LayoutParams.TYPE_ACCESSIBILITY_OVERLAY,
        WindowManager.LayoutParams.FLAG_NOT_FOCUSABLE or WindowManager.LayoutParams.FLAG_NOT_TOUCH_MODAL,
        PixelFormat.TRANSLUCENT
    ).apply { gravity = Gravity.TOP or Gravity.LEFT; x = dp(12); y = dp(88) }

    fun update(status: JSONObject, foregroundAllowed: Boolean) {
        val next = OverlayProgress.from(status)
        val changedTask = progress?.taskId != next?.taskId
        val changedCheckpoint = changedTask || progress?.invitation != next?.invitation || progress?.state != next?.state
        val redraw = next != progress
        if (changedCheckpoint) {
            pending = null; pendingControl = null; feedback = ""; manual = false
            menuExpanded = false; stopConfirmation = false
            if (changedTask || next?.guidance?.needsUser == true) expanded = true
        }
        progress = next
        visibility.update(next?.taskId, foregroundAllowed)
        if (next != null && visibility.visible && root == null) createView()
        if (changedTask) content?.scrollTo(0, 0)
        if (redraw) render()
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
    fun close() {
        visibility.update(null, false); sync()
        root = null; content = null; heading = null; instruction = null; actor = null; instructionRow = null
        handleView = null; stepView = null; collapseButton = null; separator = null; progressBar = null
        primary = null; secondary = null; actionRow = null; menu = null; feedbackView = null
    }
    fun choiceFailed() {
        pending = null; pendingControl = null; feedback = "操作未完成，请重试或回 DP 查看。"; render()
    }
    private fun sendChoice(choice: String) {
        val value = progress ?: return
        if (value.invitation.isBlank() || pending != null || pendingControl != null || value.choices.none { it.first == choice }) return
        pending = value.invitation; feedback = ""; render()
        onChoice(value.taskId, value.invitation, choice)
    }
    private fun control(action: String) {
        val value = progress ?: return
        if (pendingControl != null) return
        pendingControl = action; feedback = ""; render()
        onControl(value.taskId, action)
    }

    private fun render() {
        val value = progress ?: return
        val guidance = value.guidance ?: return
        val bounds = manager.currentWindowMetrics.bounds
        val width = min(dp(if (expanded) 350 else 246), bounds.width() - dp(24))
        if (params.width != width) {
            params.width = width
            params.x = params.x.coerceIn(0, (bounds.width() - width).coerceAtLeast(0))
            if (attached) manager.updateViewLayout(root, params)
        }
        handleView?.text = if (expanded) "DealPilot · ${guidance.platform}" else "DP · ${guidance.title}"
        handleView?.contentDescription = "${guidance.title}，点按${if (expanded) "收起" else "展开"}指引，拖动可移动"
        stepView?.text = guidance.step
        stepView?.visibility = if (expanded) View.VISIBLE else View.GONE
        collapseButton?.text = if (expanded) "−" else "+"
        collapseButton?.contentDescription = if (expanded) "收起指引" else "展开指引"
        separator?.visibility = if (expanded) View.VISIBLE else View.GONE
        content?.visibility = if (expanded) View.VISIBLE else View.GONE
        val showingMenu = menuExpanded && !stopConfirmation
        heading?.text = when { stopConfirmation -> "终止这次任务？"; showingMenu -> "任务选项"; manual -> "由你准备当前页面"; else -> guidance.title }
        heading?.setTextColor(if (guidance.failed || stopConfirmation) WARNING else INK)
        instruction?.text = when {
            stopConfirmation -> "停止后不再继续操作，已有结果与截图会保留。"
            manual -> guidance.manualInstruction
            else -> guidance.instruction
        }
        actor?.apply {
            text = if (guidance.needsUser || manual || stopConfirmation) "你来" else "稍候"
            setTextColor(if (guidance.failed) WARNING else if (guidance.needsUser) BLUE else MUTED)
            background = surface(if (guidance.failed) 0xFFFAF3E7.toInt() else if (guidance.needsUser) 0xFFEFF3FF.toInt() else 0xFFF5F6F8.toInt(), 4)
            visibility = if (stopConfirmation || !guidance.canStop) View.GONE else View.VISIBLE
        }
        instructionRow?.visibility = if (showingMenu) View.GONE else View.VISIBLE
        progressBar?.visibility = if (expanded && guidance.busy && !showingMenu && !stopConfirmation) View.VISIBLE else View.GONE
        val waiting = pending != null || pendingControl != null
        menu?.apply {
            removeAllViews()
            visibility = if (showingMenu) View.VISIBLE else View.GONE
            if (showingMenu) {
                fun entry(label: String, dangerous: Boolean = false, availableWhileWaiting: Boolean = false, action: () -> Unit) {
                    addView(actionButton(label, dangerous = dangerous).apply {
                        isEnabled = !waiting || availableWhileWaiting; setOnClickListener { action() }
                    }, LinearLayout.LayoutParams(-1, -2).apply { topMargin = dp(7) })
                }
                entry("回 DP 查看", availableWhileWaiting = true) { onOpen(value.taskId) }
                value.choices.drop(1).forEach { (id, label) -> entry(label) { sendChoice(id) } }
                if (value.canPause) entry("暂停任务") { control("pause") }
                if (guidance.canResume) entry("继续任务") { control("resume") }
                entry("隐藏悬浮窗", availableWhileWaiting = true) { hide() }
                if (guidance.canStop) entry("终止任务", dangerous = true, availableWhileWaiting = pendingControl == null) {
                    stopConfirmation = true; menuExpanded = false; render()
                }
            }
        }
        var mainLabel: String? = null; var secondLabel: String? = null
        var mainAction: (() -> Unit)? = null; var secondAction: (() -> Unit)? = null
        when {
            stopConfirmation -> {
                mainLabel = "确认终止"; mainAction = { control("cancel") }
                secondLabel = "继续任务"; secondAction = { stopConfirmation = false; render() }
            }
            showingMenu -> Unit
            else -> {
                val first = value.choices.firstOrNull()
                if (first != null) { mainLabel = first.second; mainAction = { sendChoice(first.first) } }
                else if (guidance.canResume) {
                    mainLabel = if (manual) "准备好了，继续" else if (guidance.failed) "重试这一步" else "继续任务"
                    mainAction = { control("resume") }
                } else if (!guidance.busy || guidance.title == "正在整理购物车结果") {
                    mainLabel = "回 DP 查看"; mainAction = { onOpen(value.taskId) }
                }
                if (manual) { secondLabel = "返回指引"; secondAction = { manual = false; render() } }
                else if (guidance.failed && guidance.needsUser) { secondLabel = "我来操作"; secondAction = { manual = true; render() } }
            }
        }
        primary?.apply {
            visibility = if (mainLabel == null) View.GONE else View.VISIBLE
            val actionWaiting = if (stopConfirmation) pendingControl != null else waiting
            text = if (actionWaiting) if (pendingControl == "cancel") "正在终止…" else "处理中…" else mainLabel
            isEnabled = !actionWaiting; setOnClickListener { mainAction?.invoke() }
        }
        secondary?.apply {
            visibility = if (secondLabel == null) View.GONE else View.VISIBLE
            text = secondLabel; isEnabled = if (stopConfirmation) pendingControl == null else !waiting
            setOnClickListener { secondAction?.invoke() }
        }
        actionRow?.visibility = if (expanded && (mainLabel != null || secondLabel != null)) View.VISIBLE else View.GONE
        feedbackView?.apply {
            text = if (feedback.isNotEmpty()) feedback else if (guidance.failed) "已读取的结果会保留" else ""
            visibility = if (expanded && text.isNotEmpty() && !showingMenu && !stopConfirmation) View.VISIBLE else View.GONE
        }
    }

    private fun sync() {
        if (visibility.visible && progress != null) {
            if (root == null) createView()
            if (!attached) { manager.addView(root, params); attached = true }
        } else if (attached) {
            // An invisible view can still cover the shop's accessibility tree and screenshot.
            removedWindowId = root?.createAccessibilityNodeInfo()?.windowId?.takeIf { it >= 0 }
            manager.removeViewImmediate(root); attached = false
        }
    }
    private fun createView() {
        if (progress?.guided == true) params.y = manager.currentWindowMetrics.bounds.height() / 2
        val panel = LinearLayout(service).apply {
            orientation = LinearLayout.VERTICAL; setPadding(dp(16), dp(4), dp(16), dp(12))
            background = surface(WHITE, 15, LINE); elevation = dp(7).toFloat()
        }
        val header = LinearLayout(service).apply { gravity = Gravity.CENTER_VERTICAL }
        val handle = TextView(service).apply {
            textSize = 12f; setTextColor(MUTED); minHeight = dp(44)
            typeface = Typeface.create("sans-serif-medium", Typeface.NORMAL)
            setOnClickListener { toggleExpanded() }
        }
        handleView = handle
        header.addView(handle, LinearLayout.LayoutParams(0, -2, 1f))
        stepView = TextView(service).apply { textSize = 10f; setTextColor(BLUE) }
            .also { header.addView(it, LinearLayout.LayoutParams(-2, -2).apply { marginEnd = dp(6) }) }
        collapseButton = iconButton("−", "收起指引") { toggleExpanded() }
            .also { header.addView(it, LinearLayout.LayoutParams(dp(40), dp(44))) }
        header.addView(iconButton("⋯", "任务菜单，可暂停或终止任务") {
            expanded = true; menuExpanded = !menuExpanded; stopConfirmation = false; render()
        }, LinearLayout.LayoutParams(dp(40), dp(44)))
        panel.addView(header)
        separator = View(service).apply { setBackgroundColor(LINE) }
            .also { panel.addView(it, LinearLayout.LayoutParams(-1, dp(1))) }
        val maxBodyHeight = (manager.currentWindowMetrics.bounds.height() * 0.4).toInt()
        val scroller = object : ScrollView(service) {
            override fun onMeasure(widthMeasureSpec: Int, heightMeasureSpec: Int) {
                val available = if (View.MeasureSpec.getMode(heightMeasureSpec) == View.MeasureSpec.UNSPECIFIED) maxBodyHeight
                    else min(maxBodyHeight, View.MeasureSpec.getSize(heightMeasureSpec))
                super.onMeasure(widthMeasureSpec, View.MeasureSpec.makeMeasureSpec(available, View.MeasureSpec.AT_MOST))
            }
        }.apply { isFillViewport = false }
        val column = LinearLayout(service).apply { orientation = LinearLayout.VERTICAL }
        heading = TextView(service).apply {
            textSize = 17f; setTextColor(INK); typeface = Typeface.create("sans-serif-medium", Typeface.NORMAL)
            setPadding(0, dp(14), 0, dp(10)); setLineSpacing(dp(2).toFloat(), 1f)
        }.also { column.addView(it, LinearLayout.LayoutParams(-1, -2)) }
        val row = LinearLayout(service).apply { gravity = Gravity.TOP }
        instructionRow = row
        actor = TextView(service).apply { textSize = 10f; setPadding(dp(5), dp(3), dp(5), dp(3)) }
            .also { row.addView(it, LinearLayout.LayoutParams(-2, -2).apply { marginEnd = dp(8); topMargin = dp(2) }) }
        instruction = TextView(service).apply {
            textSize = 13f; setTextColor(MUTED); setLineSpacing(dp(3).toFloat(), 1f)
        }.also { row.addView(it, LinearLayout.LayoutParams(0, -2, 1f)) }
        column.addView(row, LinearLayout.LayoutParams(-1, -2).apply { bottomMargin = dp(4) })
        menu = LinearLayout(service).apply { orientation = LinearLayout.VERTICAL }.also { column.addView(it) }
        scroller.addView(column, FrameLayout.LayoutParams(-1, -2)); content = scroller
        panel.addView(scroller, LinearLayout.LayoutParams(-1, -2))
        progressBar = ProgressBar(service, null, android.R.attr.progressBarStyleHorizontal).apply {
            isIndeterminate = true; indeterminateTintList = ColorStateList.valueOf(BLUE)
            progressBackgroundTintList = ColorStateList.valueOf(LINE); contentDescription = "正在处理"
        }.also { panel.addView(it, LinearLayout.LayoutParams(-1, dp(3)).apply { topMargin = dp(12) }) }
        val actions = LinearLayout(service).apply { gravity = Gravity.CENTER_VERTICAL }; actionRow = actions
        primary = actionButton("", primary = true).also { actions.addView(it, LinearLayout.LayoutParams(0, -2, 1.4f)) }
        secondary = actionButton("").also { actions.addView(it, LinearLayout.LayoutParams(0, -2, 1f).apply { marginStart = dp(8) }) }
        panel.addView(actions, LinearLayout.LayoutParams(-1, -2).apply { topMargin = dp(12) })
        feedbackView = TextView(service).apply {
            textSize = 11f; setTextColor(MUTED); gravity = Gravity.CENTER; setPadding(0, dp(9), 0, 0)
        }.also { panel.addView(it) }
        var startX = 0; var startY = 0; var downX = 0f; var downY = 0f; var moving = false
        val slop = ViewConfiguration.get(service).scaledTouchSlop
        handle.setOnTouchListener { view, event ->
            when (event.actionMasked) {
                MotionEvent.ACTION_DOWN -> { startX = params.x; startY = params.y; downX = event.rawX; downY = event.rawY; moving = false; true }
                MotionEvent.ACTION_MOVE -> {
                    val dx = event.rawX - downX; val dy = event.rawY - downY; moving = moving || abs(dx) > slop || abs(dy) > slop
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
        panel.addOnLayoutChangeListener { _, _, _, _, _, _, _, _, _ ->
            val bounds = manager.currentWindowMetrics.bounds
            val safeY = params.y.coerceIn(dp(24), (bounds.height() - panel.height - dp(24)).coerceAtLeast(dp(24)))
            val safeX = params.x.coerceIn(0, (bounds.width() - panel.width).coerceAtLeast(0))
            if (params.x != safeX || params.y != safeY) {
                params.x = safeX; params.y = safeY; if (attached) manager.updateViewLayout(panel, params)
            }
        }
        root = panel; render()
    }
    private fun toggleExpanded() { expanded = !expanded; menuExpanded = false; stopConfirmation = false; render() }
    private fun iconButton(label: String, description: String, action: () -> Unit) = actionButton(label, border = false).apply {
        textSize = 21f; setPadding(0, 0, 0, 0); contentDescription = description; setOnClickListener { action() }
    }
    private fun actionButton(label: String, primary: Boolean = false, dangerous: Boolean = false, border: Boolean = true): Button = Button(service).apply {
        text = label; textSize = 13f; isAllCaps = false
        minHeight = dp(44); minimumHeight = dp(44); minWidth = 0; minimumWidth = 0
        setPadding(dp(10), dp(8), dp(10), dp(8)); typeface = Typeface.create("sans-serif-medium", Typeface.NORMAL)
        setTextColor(ColorStateList(arrayOf(intArrayOf(-android.R.attr.state_enabled), intArrayOf()),
            intArrayOf(if (primary) 0xFFB3B7BF.toInt() else 0xFF969DA8.toInt(), if (primary) WHITE else if (dangerous) DANGER else INK)))
        background = RippleDrawable(ColorStateList.valueOf(if (primary) 0x33FFFFFF else 0x142D5BFF),
            surface(if (primary) INK else WHITE, 9, if (!primary && border) LINE else null), null)
    }
    private fun surface(color: Int, radius: Int, stroke: Int? = null) = GradientDrawable().apply {
        setColor(color); cornerRadius = dp(radius).toFloat(); stroke?.let { setStroke(dp(1), it) }
    }
    private fun dp(value: Int) = (value * service.resources.displayMetrics.density).toInt()
    companion object {
        private const val WHITE = 0xFFFFFFFF.toInt()
        private const val INK = 0xFF17191E.toInt()
        private const val MUTED = 0xFF626975.toInt()
        private const val LINE = 0xFFE1E5EC.toInt()
        private const val BLUE = 0xFF2D5BFF.toInt()
        private const val WARNING = 0xFF9C783D.toInt()
        private const val DANGER = 0xFF9B6055.toInt()
    }
}
