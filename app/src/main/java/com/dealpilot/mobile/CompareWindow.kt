package com.dealpilot.mobile

import android.content.Context
import android.graphics.Color
import android.provider.Settings
import android.graphics.PixelFormat
import android.graphics.drawable.GradientDrawable
import android.view.Gravity
import android.view.MotionEvent
import android.view.View
import android.view.ViewConfiguration
import android.view.WindowManager
import android.widget.Button
import android.widget.LinearLayout
import android.widget.ScrollView
import android.widget.TextView
import kotlin.math.abs

/** One touchable window, bounded to the control. Use the system overlay only after a user grant. */
internal class CompareWindow(service: Context, private val act: (String) -> Unit) {
    private val display = service.getSystemService(android.hardware.display.DisplayManager::class.java)
        .getDisplay(android.view.Display.DEFAULT_DISPLAY)
    private val context = service.createDisplayContext(display)
        .createWindowContext(WindowManager.LayoutParams.TYPE_APPLICATION_OVERLAY,null)
    private val wm = context.getSystemService(WindowManager::class.java)
    private fun dp(n: Int) = (n * context.resources.displayMetrics.density).toInt()
    private val params = WindowManager.LayoutParams(
        WindowManager.LayoutParams.WRAP_CONTENT, WindowManager.LayoutParams.WRAP_CONTENT,
        WindowManager.LayoutParams.TYPE_APPLICATION_OVERLAY,
        WindowManager.LayoutParams.FLAG_NOT_FOCUSABLE or WindowManager.LayoutParams.FLAG_NOT_TOUCH_MODAL or
            WindowManager.LayoutParams.FLAG_SECURE,
        PixelFormat.TRANSLUCENT
    ).apply { gravity = Gravity.TOP or Gravity.START }
    private var window: View? = null
    private var current = ""
    private val prefs = context.getSharedPreferences("dp_compare_read", Context.MODE_PRIVATE)
    private var dockRight = prefs.getBoolean("dockRight", true)
    private var orbTop = prefs.getInt("orbTop", dp(140))
    private val ink = Color.rgb(28,35,33)
    private val mint = Color.rgb(192,249,222)
    private fun background(color: Int, round: Int) = GradientDrawable().apply {
        setColor(color)
        cornerRadius = dp(round).toFloat()
    }
    fun hide() {
        window?.let { runCatching { wm.removeViewImmediate(it) } }
        window = null
        current = ""
    }
    private fun button(label: String, cmd: String, color: Int, bg: Int) = Button(context).apply {
        text = label
        setTextColor(color)
        textSize = 14f
        isAllCaps = false
        minHeight = 0
        minimumHeight = dp(42)
        setPadding(dp(10),dp(4),dp(10),dp(4))
        background = background(bg, 12)
        setOnClickListener { act(cmd) }
    }
    private fun orb(): View = button("比价", "menu", mint, ink).apply {
        textSize = 15f
        setPadding(0,0,0,0)
        isSingleLine = true
        background = background(ink, 25).apply { setStroke(dp(2),mint) }
        contentDescription = "DP 悬浮比价，点按展开，拖动贴边"
        val slop = ViewConfiguration.get(context).scaledTouchSlop
        var dx = 0f
        var dy = 0f
        var startX = 0
        var startY = 0
        var moved = false
        setOnTouchListener { view, event ->
            val box = wm.currentWindowMetrics.bounds
            val maxX = (box.width() - view.width).coerceAtLeast(0)
            when (event.actionMasked) {
                MotionEvent.ACTION_DOWN -> {
                    dx = event.rawX; dy = event.rawY
                    startX = params.x; startY = params.y; moved = false
                }
                MotionEvent.ACTION_MOVE -> {
                    moved = moved || abs(event.rawX-dx) + abs(event.rawY-dy) > slop
                    if (moved) {
                        params.x = (startX + event.rawX - dx).toInt().coerceIn(0,maxX)
                        params.y = (startY + event.rawY - dy).toInt().coerceIn(0,(box.height()-dp(92)).coerceAtLeast(0))
                        if (window === view) wm.updateViewLayout(view,params)
                    }
                }
                MotionEvent.ACTION_UP, MotionEvent.ACTION_CANCEL -> {
                    if (moved && window === view) {
                        dockRight = params.x > maxX / 2
                        params.x = if (dockRight) maxX else 0
                        orbTop = params.y
                        prefs.edit().putInt("orbTop", orbTop).putBoolean("dockRight", dockRight).apply()
                        wm.updateViewLayout(view, params)
                    } else if (event.actionMasked == MotionEvent.ACTION_UP) view.performClick()
                }
            }
            true
        }
    }

    fun show(title: String, actions: List<Pair<String,String>> = emptyList()): Boolean {
        val bounds = wm.currentWindowMetrics.bounds
        val allowed = Settings.canDrawOverlays(context)
        val key = "$title/$actions/$bounds/$allowed"
        if (current == key && window?.isAttachedToWindow == true) return true
        hide()
        val ball = title.isEmpty()
        val compact = actions.size == 1 && actions[0].first == "expand"
        params.width = if (ball) dp(50) else minOf(dp(if (compact) 242 else 318),bounds.width() - dp(24))
        params.height = if (ball) dp(50) else WindowManager.LayoutParams.WRAP_CONTENT
        params.x = if (ball) { if (dockRight) bounds.width()-dp(50) else 0 } else (bounds.width()-params.width)/2
        params.y = if (ball) minOf(orbTop, (bounds.height()-dp(94)).coerceAtLeast(0)) else dp(14)
        params.flags = params.flags or WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON
        if (ball || actions.none { it.first == "pause" }) params.flags = params.flags and WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON.inv()
        val view = if (ball) orb() else {
            val content = LinearLayout(context).apply {
                if (compact) {
                    addView(button(title + "  ›", "expand", ink, mint), LinearLayout.LayoutParams(-1,-2))
                    return@apply
                }
                orientation = LinearLayout.VERTICAL
                setPadding(dp(12),dp(12),dp(12),dp(12))
                addView(TextView(context).apply {
                    text = title
                    textSize = 14f
                    setTextColor(Color.WHITE)
                    setPadding(dp(5),dp(4),dp(5),dp(8))
                })
                for ((index, pair) in actions.withIndex()) {
                    val primary = index == 0
                    addView(button(pair.second,pair.first,if (primary) ink else Color.WHITE,
                        if (primary) mint else Color.rgb(53,61,59)),
                        LinearLayout.LayoutParams(-1,-2).apply { topMargin = dp(4) })
                }
            }
            object : ScrollView(context) {
                override fun dispatchTouchEvent(event: MotionEvent): Boolean {
                    if (event.actionMasked == MotionEvent.ACTION_OUTSIDE) act("fold")
                    return super.dispatchTouchEvent(event)
                }
            }.apply {
                background = background(ink,18)
                addView(content)
            }
        }
        params.flags = if (ball) params.flags and WindowManager.LayoutParams.FLAG_WATCH_OUTSIDE_TOUCH.inv()
            else params.flags or WindowManager.LayoutParams.FLAG_WATCH_OUTSIDE_TOUCH
        return allowed && runCatching {
            wm.addView(view, params)
            window = view
            current = key
            true
        }.getOrDefault(false)
    }
}
