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
    private var instructionRow: LinearLayout? = null
    private var handleView: TextView? = null
    private var busySubtitle: TextView? = null
    private var identityDot: View? = null
    private var collapseButton: Button? = null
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
    private var viewportSize = 0 to 0
    private var expanded = false
    private var menuExpanded = false
    private var stopConfirmation = false
    private var manual = false
    private var pending: String? = null
    private var pendingControl: String? = null
    private var feedback = ""
    private val params = WindowManager.LayoutParams(
        min(dp(350), manager.currentWindowMetrics.bounds.width() - dp(32)), WindowManager.LayoutParams.WRAP_CONTENT,
        WindowManager.LayoutParams.TYPE_ACCESSIBILITY_OVERLAY,
        WindowManager.LayoutParams.FLAG_NOT_FOCUSABLE or WindowManager.LayoutParams.FLAG_NOT_TOUCH_MODAL,
        PixelFormat.TRANSLUCENT
    ).apply { gravity = Gravity.TOP or Gravity.LEFT; x = dp(16); y = dp(88) }

    fun update(status: JSONObject, foregroundAllowed: Boolean) {
        val next = OverlayProgress.from(status)
        val changedTask = progress?.taskId != next?.taskId
        val changedCheckpoint = changedTask || progress?.invitation != next?.invitation || progress?.state != next?.state
        val bounds = manager.currentWindowMetrics.bounds
        val size = bounds.width() to bounds.height()
        val resized = size != viewportSize
        viewportSize = size
        val redraw = next != progress || resized
        if (changedCheckpoint) {
            pending = null; pendingControl = null; feedback = ""; manual = false
            menuExpanded = false; stopConfirmation = false
            if (changedTask || next?.guidance?.needsUser == true) expanded = false
        }
        progress = next
        visibility.update(next?.taskId, foregroundAllowed)
        if (next != null && visibility.visible && root == null) createView()
        if (changedTask) content?.scrollTo(0, 0)
        if (redraw) render()
        if (resized) root?.requestLayout()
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
        root = null; content = null; heading = null; instruction = null; instructionRow = null
        handleView = null; busySubtitle = null; identityDot = null; collapseButton = null
        primary = null; secondary = null; actionRow = null; menu = null; feedbackView = null
    }
    fun choiceFailed() {
        pending = null; pendingControl = null; feedback = "操作未完成，请重试或回 DP 查看。"; expanded = true; render()
    }
    private fun sendChoice(choice: String) {
        val value = progress ?: return
        if (value.invitation.isBlank() || pending != null || pendingControl != null || value.choices.none { it.first == choice }) return
        pending = value.invitation; feedback = ""; expanded = false; render()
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
        val showingMenu = menuExpanded && !stopConfirmation
        val layout = OverlayLayout.from(guidance, expanded, showingMenu, stopConfirmation, manual, feedback.isNotEmpty())
        val full = layout == OverlayLayout.GUIDANCE
        val busy = layout == OverlayLayout.BUSY
        val bounds = manager.currentWindowMetrics.bounds
        val width = min(dp(if (layout == OverlayLayout.COLLAPSED) 260 else 310), bounds.width() - dp(32))
        if (params.width != width) {
            params.width = width
            params.x = params.x.coerceIn(0, (bounds.width() - width).coerceAtLeast(0))
            if (attached) manager.updateViewLayout(root, params)
        }
        root?.setPadding(dp(if (busy) 14 else 16), dp(if (busy) 10 else 2), dp(if (busy) 14 else 16), dp(if (full) 14 else if (busy) 10 else 2))
        handleView?.apply {
            text = if (full && (showingMenu || stopConfirmation || manual)) "DP · ${guidance.platform}" else if (full || busy) guidance.title else "DP · ${guidance.title}"
            textSize = if (full && !showingMenu && !stopConfirmation && !manual) 16f else 13f
            setTextColor(if (busy || full) INK else MUTED)
            minHeight = if (busy) 0 else dp(36)
        }
        handleView?.contentDescription = "${guidance.title}，点按${if (expanded) "收起" else "展开"}指引，拖动可移动"
        actionRow?.layoutParams = (actionRow?.layoutParams as? LinearLayout.LayoutParams)?.apply { topMargin = dp(if (full) 12 else 3) }
        busySubtitle?.apply {
            text = when {
                layout == OverlayLayout.COLLAPSED && guidance.failed -> guidance.compactFailure
                guidance.title == "正在整理购物车结果" -> "截图已保存，可回 DP 查看"
                guidance.instruction.startsWith("先保持") -> "先保持当前页面"
                else -> "暂时不用操作"
            }
            visibility = if (busy || layout == OverlayLayout.COLLAPSED && guidance.failed && guidance.needsUser) View.VISIBLE else View.GONE
        }
        identityDot?.layoutParams = LinearLayout.LayoutParams(dp(if (busy) 7 else 5), dp(if (busy) 7 else 5)).apply { marginEnd = dp(if (busy) 12 else 8) }
        collapseButton?.text = if (expanded) "−" else "+"
        collapseButton?.contentDescription = if (expanded) "收起指引" else "展开指引"
        collapseButton?.visibility = if (busy) View.GONE else View.VISIBLE
        content?.visibility = if (full) View.VISIBLE else View.GONE
        heading?.text = when { stopConfirmation -> "终止这次任务？"; showingMenu -> "任务选项"; manual -> "由你准备当前页面"; else -> guidance.title }
        heading?.setTextColor(INK)
        heading?.visibility = if (showingMenu || stopConfirmation || manual) View.VISIBLE else View.GONE
        instruction?.text = when {
            stopConfirmation -> "停止后不再继续操作，已有结果与截图会保留。"
            manual -> guidance.manualInstruction
            else -> guidance.instruction
        }
        instructionRow?.visibility = if (showingMenu) View.GONE else View.VISIBLE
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
                secondLabel = "暂不终止"; secondAction = { stopConfirmation = false; render() }
            }
            showingMenu -> Unit
            else -> {
                val first = value.primaryChoice(manual)
                if (first != null) { mainLabel = first.second; mainAction = { sendChoice(first.first) } }
                else if (guidance.canResume) {
                    mainLabel = if (manual) "准备好了，继续" else if (guidance.failed) "重试这一步" else "继续任务"
                    mainAction = { control("resume") }
                } else if (!guidance.busy || guidance.title == "正在整理购物车结果") {
                    mainLabel = "回 DP 查看"; mainAction = { onOpen(value.taskId) }
                }
                if (manual) { secondLabel = "返回指引"; secondAction = { manual = false; render() } }
                else if (guidance.failed && guidance.needsUser) { secondLabel = "我来手动处理"; secondAction = { manual = true; expanded = true; render() } }
            }
        }
        primary?.apply {
            visibility = if (mainLabel == null) View.GONE else View.VISIBLE
            val actionWaiting = if (stopConfirmation) pendingControl != null else waiting
            text = if (actionWaiting) if (pendingControl == "cancel") "正在终止…" else "处理中…" else mainLabel
            isEnabled = !actionWaiting; setOnClickListener { mainAction?.invoke() }
        }
        secondary?.apply {
            visibility = if (secondLabel == null || !layout.showsRecovery(guidance)) View.GONE else View.VISIBLE
            text = secondLabel; isEnabled = if (stopConfirmation) pendingControl == null else !waiting
            setOnClickListener { secondAction?.invoke() }
        }
        actionRow?.visibility = if (layout.showsAction(guidance) && (mainLabel != null || secondLabel != null)) View.VISIBLE else View.GONE
        feedbackView?.apply {
            text = feedback
            visibility = if (full && text.isNotEmpty() && !showingMenu && !stopConfirmation) View.VISIBLE else View.GONE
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
        // Start above price and offer sections, rather than covering the middle of the page.
        params.y = dp(88)
        val panel = LinearLayout(service).apply {
            orientation = LinearLayout.VERTICAL; setPadding(dp(20), dp(4), dp(20), dp(20))
            background = surface(WHITE, 20, LINE); elevation = dp(3).toFloat()
        }
        val header = LinearLayout(service).apply { gravity = Gravity.CENTER_VERTICAL }
        identityDot = View(service).apply { background = surface(GOLD, 8) }
            .also { header.addView(it, LinearLayout.LayoutParams(dp(5), dp(5)).apply { marginEnd = dp(8) }) }
        val handleColumn = LinearLayout(service).apply { orientation = LinearLayout.VERTICAL; gravity = Gravity.CENTER_VERTICAL }
        val handle = TextView(service).apply {
            textSize = 11f; setTextColor(MUTED); minHeight = dp(44)
            maxLines = 2; ellipsize = android.text.TextUtils.TruncateAt.END
            typeface = Typeface.create("sans-serif-medium", Typeface.NORMAL)
            setOnClickListener { toggleExpanded() }
            background = RippleDrawable(ColorStateList.valueOf(0x1F9B804C), null, surface(WHITE, 8))
        }
        handleView = handle
        handleColumn.addView(handle, LinearLayout.LayoutParams(-1, -2))
        busySubtitle = TextView(service).apply { textSize = 11f; setTextColor(MUTED); setLineSpacing(dp(2).toFloat(), 1f) }
            .also { handleColumn.addView(it, LinearLayout.LayoutParams(-1, -2).apply { topMargin = dp(3) }) }
        header.addView(handleColumn, LinearLayout.LayoutParams(0, -2, 1f))
        collapseButton = iconButton("−", "收起指引") { toggleExpanded() }
            .also { header.addView(it, LinearLayout.LayoutParams(dp(40), dp(40))) }
        header.addView(iconButton("⋯", "任务菜单，可暂停或终止任务") {
            expanded = true; menuExpanded = !menuExpanded; stopConfirmation = false; render()
        }, LinearLayout.LayoutParams(dp(40), dp(40)))
        panel.addView(header)
        val scroller = object : ScrollView(service) {
            override fun onMeasure(widthMeasureSpec: Int, heightMeasureSpec: Int) {
                val maxBodyHeight = (manager.currentWindowMetrics.bounds.height() * 0.4).toInt()
                val available = if (View.MeasureSpec.getMode(heightMeasureSpec) == View.MeasureSpec.UNSPECIFIED) maxBodyHeight
                    else min(maxBodyHeight, View.MeasureSpec.getSize(heightMeasureSpec))
                super.onMeasure(widthMeasureSpec, View.MeasureSpec.makeMeasureSpec(available, View.MeasureSpec.AT_MOST))
            }
        }.apply { isFillViewport = false }
        val column = LinearLayout(service).apply { orientation = LinearLayout.VERTICAL }
        heading = TextView(service).apply {
            textSize = 16f; setTextColor(INK); typeface = Typeface.create("sans-serif-medium", Typeface.NORMAL)
            setPadding(0, dp(4), 0, dp(8)); setLineSpacing(dp(2).toFloat(), 1f)
        }.also { column.addView(it, LinearLayout.LayoutParams(-1, -2)) }
        val row = LinearLayout(service).apply { gravity = Gravity.TOP }
        instructionRow = row
        instruction = TextView(service).apply {
            textSize = 12f; setTextColor(MUTED); setLineSpacing(dp(2).toFloat(), 1f)
        }.also { row.addView(it, LinearLayout.LayoutParams(0, -2, 1f)) }
        column.addView(row, LinearLayout.LayoutParams(-1, -2))
        menu = LinearLayout(service).apply { orientation = LinearLayout.VERTICAL }.also { column.addView(it) }
        scroller.addView(column, FrameLayout.LayoutParams(-1, -2)); content = scroller
        panel.addView(scroller, LinearLayout.LayoutParams(-1, -2))
        val actions = LinearLayout(service).apply { orientation = LinearLayout.VERTICAL }; actionRow = actions
        primary = actionButton("", primary = true).also { actions.addView(it, LinearLayout.LayoutParams(-1, -2)) }
        secondary = actionButton("", border = false).apply {
            setTextColor(ColorStateList(arrayOf(intArrayOf(-android.R.attr.state_enabled), intArrayOf()), intArrayOf(DISABLED, MUTED)))
            textSize = 12f
        }
            .also { actions.addView(it, LinearLayout.LayoutParams(-1, -2).apply { topMargin = dp(4) }) }
        panel.addView(actions, LinearLayout.LayoutParams(-1, -2).apply { topMargin = dp(12) })
        feedbackView = TextView(service).apply {
            textSize = 11f; setTextColor(MUTED); gravity = Gravity.CENTER; setPadding(0, dp(9), 0, 0)
        }.also { panel.addView(it) }
        var startX = 0; var startY = 0; var downX = 0f; var downY = 0f; var moving = false
        val slop = ViewConfiguration.get(service).scaledTouchSlop
        handle.setOnTouchListener { view, event ->
            when (event.actionMasked) {
                MotionEvent.ACTION_DOWN -> {
                    startX = params.x; startY = params.y; downX = event.rawX; downY = event.rawY; moving = false
                    view.drawableHotspotChanged(event.x, event.y); view.isPressed = true; true
                }
                MotionEvent.ACTION_MOVE -> {
                    val dx = event.rawX - downX; val dy = event.rawY - downY; moving = moving || abs(dx) > slop || abs(dy) > slop
                    view.isPressed = !moving
                    if (moving) {
                        val bounds = manager.currentWindowMetrics.bounds
                        params.x = (startX + dx.toInt()).coerceIn(0, (bounds.width() - panel.width).coerceAtLeast(0))
                        params.y = (startY + dy.toInt()).coerceIn(dp(24), (bounds.height() - panel.height - dp(24)).coerceAtLeast(dp(24)))
                        if (attached) manager.updateViewLayout(panel, params)
                    }
                    true
                }
                MotionEvent.ACTION_UP -> { if (!moving) view.performClick(); view.isPressed = false; true }
                MotionEvent.ACTION_CANCEL -> { view.isPressed = false; true }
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
        minHeight = dp(if (primary) 46 else 44); minimumHeight = dp(if (primary) 46 else 44); minWidth = 0; minimumWidth = 0
        setPadding(dp(10), dp(8), dp(10), dp(8)); typeface = Typeface.create("sans-serif-medium", Typeface.NORMAL)
        setTextColor(ColorStateList(arrayOf(intArrayOf(-android.R.attr.state_enabled), intArrayOf()),
            intArrayOf(DISABLED, if (dangerous) DANGER else if (primary) GOLD_INK else INK)))
        background = RippleDrawable(ColorStateList.valueOf(0x1F9B804C),
            if (primary) GradientDrawable(GradientDrawable.Orientation.LEFT_RIGHT, intArrayOf(0xFFE9D9B6.toInt(), 0xFFDFCA9E.toInt())).apply {
                cornerRadius = dp(11).toFloat(); setStroke(dp(1), 0xFFDDC89E.toInt())
            } else surface(WHITE, 11, if (border) LINE else null), null)
    }
    private fun surface(color: Int, radius: Int, stroke: Int? = null) = GradientDrawable().apply {
        setColor(color); cornerRadius = dp(radius).toFloat(); stroke?.let { setStroke(dp(1), it) }
    }
    private fun dp(value: Int) = (value * service.resources.displayMetrics.density).toInt()
    companion object {
        private const val WHITE = 0xFFFFFFFF.toInt()
        private const val INK = 0xFF665638.toInt()
        private const val MUTED = 0xFF8C7957.toInt()
        private const val LINE = 0xFFE4D8BB.toInt()
        private const val GOLD = 0xFFBA9D62.toInt()
        private const val GOLD_INK = 0xFF725A2E.toInt()
        private const val DISABLED = 0xFFB4A995.toInt()
        private const val DANGER = 0xFF9B6055.toInt()
    }
}
