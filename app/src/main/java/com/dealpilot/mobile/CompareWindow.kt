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
import android.view.WindowInsets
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
        dragging = false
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
    private var panelLeft = prefs.getInt("panelLeft",-1)
    private var panelTop = prefs.getInt("panelTop",dp(14))
    private var dragging = false

    private fun room(): Pair<Int,Int> {
        val metrics = wm.currentWindowMetrics
        val edge = metrics.windowInsets.getInsetsIgnoringVisibility(
            WindowInsets.Type.systemBars() or WindowInsets.Type.displayCutout())
        return (metrics.bounds.width()-edge.left-edge.right).coerceAtLeast(dp(50)) to
            (metrics.bounds.height()-edge.top-edge.bottom).coerceAtLeast(dp(50))
    }

    private fun moveHandle(handle: View, ball: Boolean) {
        val slop = ViewConfiguration.get(context).scaledTouchSlop
        var dx = 0f
        var dy = 0f
        var startX = 0
        var startY = 0
        handle.setOnTouchListener { view, event ->
            val root = window ?: return@setOnTouchListener true
            val (width,height) = room()
            val maxX = (width-root.width).coerceAtLeast(0)
            val maxY = (height-root.height).coerceAtLeast(0)
            when (event.actionMasked) {
                MotionEvent.ACTION_DOWN -> {
                    dx = event.rawX; dy = event.rawY
                    startX = params.x; startY = params.y; dragging = false
                }
                MotionEvent.ACTION_MOVE -> {
                    if (abs(event.rawX-dx)+abs(event.rawY-dy) > slop) dragging = true
                    if (dragging) {
                        params.x = (startX+event.rawX-dx).toInt().coerceIn(0,maxX)
                        params.y = (startY+event.rawY-dy).toInt().coerceIn(0,maxY)
                        wm.updateViewLayout(root,params)
                    }
                }
                MotionEvent.ACTION_UP, MotionEvent.ACTION_CANCEL -> {
                    if (dragging && ball) {
                        dockRight = params.x > maxX/2
                        params.x = if (dockRight) maxX else 0
                        orbTop = params.y
                        prefs.edit().putInt("orbTop",orbTop).putBoolean("dockRight",dockRight).apply()
                        wm.updateViewLayout(root,params)
                    } else if (dragging) {
                        panelLeft = params.x
                        panelTop = params.y
                        prefs.edit().putInt("panelLeft",panelLeft).putInt("panelTop",panelTop).apply()
                    } else if (event.actionMasked == MotionEvent.ACTION_UP) view.performClick()
                    dragging = false
                }
            }
            true
        }
    }

    fun show(title: String, actions: List<Pair<String,String>> = emptyList(), badge: String = "比价"): Boolean {
        val (width,height) = room()
        val allowed = Settings.canDrawOverlays(context)
        val key = "$title/$actions/$width/$height/$allowed/$badge"
        if ((dragging || current == key) && window?.isAttachedToWindow == true) return true
        hide()
        val ball = title.isEmpty()
        val compact = actions.singleOrNull()?.first == "expand"
        params.width = if (ball) dp(50) else minOf(dp(if (compact) 284 else 318),width-dp(16))
        val view = if (ball) button(badge, "menu", mint, ink).apply {
            textSize = if (badge.length>2) 12f else 14f
            setPadding(0,0,0,0)
            isSingleLine = true
            background = background(ink,25).apply { setStroke(dp(2),mint) }
            contentDescription = "DP 悬浮比价，点按展开，拖动贴边"
            moveHandle(this,true)
        } else object : LinearLayout(context) {
            override fun dispatchTouchEvent(event: MotionEvent): Boolean {
                if (event.actionMasked == MotionEvent.ACTION_OUTSIDE) act("fold")
                return super.dispatchTouchEvent(event)
            }
        }.apply {
            orientation = LinearLayout.VERTICAL
            setPadding(dp(8),dp(6),dp(8),dp(6))
            background = background(ink,18)
            // This row stays reachable even on a short landscape display or a long result.
            addView(LinearLayout(context).apply {
                orientation = LinearLayout.HORIZONTAL
                val grip = TextView(context).apply {
                    text = if (compact) "⠿  "+title.lineSequence().first()+"  ›" else "⠿  比价 · 拖动这里"
                    setTextColor(mint)
                    textSize = 14f
                    maxLines = 2
                    ellipsize = android.text.TextUtils.TruncateAt.END
                    gravity = Gravity.CENTER_VERTICAL
                    setPadding(dp(8),0,dp(4),0)
                    if (compact) setOnClickListener { act("expand") }
                    moveHandle(this,false)
                }
                addView(grip,LinearLayout.LayoutParams(0,dp(48),1f))
                addView(button("收起","fold",mint,Color.rgb(53,61,59)),LinearLayout.LayoutParams(dp(70),dp(48)))
            },LinearLayout.LayoutParams(-1,-2))
            if (!compact) {
                val content = LinearLayout(context).apply {
                    orientation = LinearLayout.VERTICAL
                    addView(TextView(context).apply {
                        text = title
                        textSize = 14f
                        setTextColor(Color.WHITE)
                        setPadding(dp(6),dp(6),dp(6),dp(8))
                    })
                    for ((i,pair) in actions.withIndex()) {
                        addView(button(pair.second,pair.first,if (i==0) ink else Color.WHITE,
                            if (i==0) mint else Color.rgb(53,61,59)),LinearLayout.LayoutParams(-1,-2).apply { topMargin=dp(4) })
                    }
                }
                addView(ScrollView(context).apply { addView(content) },LinearLayout.LayoutParams(-1,-2))
            }
        }
        view.measure(View.MeasureSpec.makeMeasureSpec(params.width,View.MeasureSpec.EXACTLY),
            View.MeasureSpec.makeMeasureSpec((height-dp(10)).coerceAtLeast(dp(50)),View.MeasureSpec.AT_MOST))
        params.height = if (ball) dp(50) else view.measuredHeight
        val right = (width-params.width).coerceAtLeast(0)
        params.x = if (ball) { if (dockRight) right else 0 }
            else if (panelLeft < 0) right/2 else panelLeft.coerceIn(0,right)
        params.y = (if (ball) orbTop else panelTop).coerceIn(0,(height-params.height).coerceAtLeast(0))
        params.flags = if (ball) params.flags and WindowManager.LayoutParams.FLAG_WATCH_OUTSIDE_TOUCH.inv()
            else params.flags or WindowManager.LayoutParams.FLAG_WATCH_OUTSIDE_TOUCH
        params.flags = if (compact || actions.any { it.first=="pause" } || badge=="比价中")
            params.flags or WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON
            else params.flags and WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON.inv()
        return allowed && runCatching {
            wm.addView(view,params)
            window = view
            current = key
            true
        }.getOrDefault(false)
    }
}
