package com.dealpilot.mobile

import android.content.Context
import android.graphics.Color
import android.graphics.PixelFormat
import android.graphics.Typeface
import android.graphics.drawable.GradientDrawable
import android.graphics.drawable.RippleDrawable
import android.os.SystemClock
import android.provider.Settings
import android.text.TextUtils
import android.view.Gravity
import android.view.MotionEvent
import android.view.View
import android.view.ViewConfiguration
import android.view.WindowInsets
import android.view.WindowManager
import android.widget.Button
import android.widget.FrameLayout
import android.widget.LinearLayout
import android.widget.ScrollView
import android.widget.TextView
import kotlinx.coroutines.delay
import kotlin.math.abs

/** The touchable region is only the system orb or panel, never a display-sized backdrop. */
internal class CompareWindow(service: Context, private val act: (String) -> Unit) {
    companion object {
        // removeViewImmediate can precede disappearance from the accessibility window stack.
        private val removed=mutableMapOf<Int,Long>()
        fun wasOurs(id: Int): Boolean = (removed[id] ?: 0L)>SystemClock.elapsedRealtime()
    }

    private val display=service.getSystemService(android.hardware.display.DisplayManager::class.java)
        .getDisplay(android.view.Display.DEFAULT_DISPLAY)
    private val context=service.createDisplayContext(display)
        .createWindowContext(WindowManager.LayoutParams.TYPE_APPLICATION_OVERLAY,null)
    private val wm=context.getSystemService(WindowManager::class.java)
    private fun dp(n: Int)=(n*context.resources.displayMetrics.density).toInt()
    private val baseFlags=WindowManager.LayoutParams.FLAG_NOT_FOCUSABLE or
        WindowManager.LayoutParams.FLAG_NOT_TOUCH_MODAL or WindowManager.LayoutParams.FLAG_SECURE
    private val params=WindowManager.LayoutParams(
        -2,-2,WindowManager.LayoutParams.TYPE_APPLICATION_OVERLAY,baseFlags,PixelFormat.TRANSLUCENT
    ).apply { gravity=Gravity.TOP or Gravity.START }
    private var window: View?=null
    private var current=""
    private var pressed=false
    private var afterTouch: (() -> Unit)?=null
    private var more=false
    private val prefs=context.getSharedPreferences("dp_compare_read",Context.MODE_PRIVATE)
    private val ink=Color.rgb(25,36,33)
    private val mint=Color.rgb(175,250,213)
    private val dim=Color.rgb(197,210,204)
    private val warn=Color.rgb(255,218,165)
    private val white=Color.rgb(244,250,246)
    private val soft=Color.rgb(45,56,53)
    private val faint=Color.rgb(38,48,45)
    private val pick=Color.rgb(59,81,72)
    private val dark=Color.rgb(14,22,20)
    private val muted=Color.rgb(174,189,181)
    private val outline=Color.rgb(68,83,77)
    private val transparent=Color.TRANSPARENT

    private fun bg(fill: Int,round: Int=11)=GradientDrawable().apply {
        setColor(fill)
        cornerRadius=dp(round).toFloat()
    }

    fun touching()=pressed
    suspend fun awaitRelease() {
        while (touching()) delay(32)
    }

    // Give the system time to register the newly rendered progress window
    // before switching apps. This is not a guarantee against process suspension.
    suspend fun awaitLaunchWindow() {
        if (android.os.Build.MANUFACTURER.lowercase() !in setOf("xiaomi","redmi","poco")) return
        var stable:View?=null
        var since=0L
        repeat(22) {
            val shown=window?.takeIf { it.isAttachedToWindow && it.isShown && it.isLaidOut && !pressed }
            val now=SystemClock.uptimeMillis()
            if (stable!==shown) { stable=shown; since=now }
            if (shown!=null && now-since>=240L) return
            delay(32)
        }
        throw CompareHold("比价悬浮窗尚未稳定，请松手后继续","launch_window")
    }

    fun hide() {
        window?.let { old ->
            val id=runCatching { old.createAccessibilityNodeInfo()?.windowId }.getOrNull() ?: -1
            val now=SystemClock.elapsedRealtime()
            removed.entries.removeAll { it.value<=now }
            if (id>=0) removed[id]=now+2500
            runCatching { wm.removeViewImmediate(old) }
        }
        window=null
        afterTouch=null
        pressed=false
        current=""
    }

    private fun room(): Pair<Int,Int> {
        val metrics=wm.currentWindowMetrics
        val edge=metrics.windowInsets.getInsetsIgnoringVisibility(
            WindowInsets.Type.systemBars() or WindowInsets.Type.displayCutout())
        return (metrics.bounds.width()-edge.left-edge.right).coerceAtLeast(dp(56)) to
            (metrics.bounds.height()-edge.top-edge.bottom).coerceAtLeast(dp(56))
    }

    private fun moveHandle(handle: View, kind: String) {
        val slop=ViewConfiguration.get(context).scaledTouchSlop
        var x=0f
        var y=0f
        var left=0
        var top=0
        var moving=false
        handle.setOnTouchListener { view,e ->
            val root=window ?: return@setOnTouchListener true
            val (width,height)=room()
            val maxX=(width-root.width).coerceAtLeast(0)
            val maxY=(height-root.height).coerceAtLeast(0)
            when (e.actionMasked) {
                MotionEvent.ACTION_DOWN -> {
                    x=e.rawX; y=e.rawY
                    left=params.x; top=params.y
                    moving=false
                }
                MotionEvent.ACTION_MOVE -> {
                    if (abs(e.rawX-x)+abs(e.rawY-y)>slop) moving=true
                    if (moving) {
                        params.x=(left+e.rawX-x).toInt().coerceIn(0,maxX)
                        params.y=(top+e.rawY-y).toInt().coerceIn(0,maxY)
                        wm.updateViewLayout(root,params)
                    }
                }
                MotionEvent.ACTION_CANCEL,MotionEvent.ACTION_UP -> {
                    if (moving) {
                        val save=prefs.edit().putInt(kind+"Top",params.y)
                        if (kind=="orb") {
                            val right = params.x >= maxX / 2
                            val edge = minOf(dp(5), maxX / 2)
                            params.x = if (right) {
                                maxX - edge
                            } else {
                                edge
                            }
                            save.putBoolean("dockRight",right)
                            wm.updateViewLayout(root,params)
                        } else save.putInt(kind+"Left",params.x)
                        save.apply()
                    } else if (e.actionMasked==MotionEvent.ACTION_UP) view.performClick()
                    moving=false
                }
            }
            true
        }
    }

    private fun label(value: String,size: Float=14f,color: Int=white,bold: Boolean=false)=TextView(context).apply {
        text=value
        textSize=size
        setTextColor(color)
        setLineSpacing(0f,1.13f)
        includeFontPadding=false
        gravity=Gravity.CENTER_VERTICAL
        if (bold) typeface=Typeface.create("sans-serif-medium",Typeface.NORMAL)
    }

    private fun button(value: String,cmd: String,fill: Int=soft,color: Int=white,size: Float=14f)=Button(context).apply {
        text=value
        isAllCaps=false
        textSize=size
        setTextColor(color)
        typeface=Typeface.create("sans-serif-medium",Typeface.NORMAL)
        includeFontPadding=false
        minimumWidth=0; minWidth=0
        minimumHeight=0; minHeight=0
        gravity=Gravity.CENTER
        setPadding(dp(4),dp(3),dp(4),dp(3))
        background=RippleDrawable(android.content.res.ColorStateList.valueOf(0x24ffffff),bg(fill),bg(white))
        stateListAnimator=null
        setOnClickListener { act(cmd) }
        // The secure overlay is obscured in screen captures. Expose only
        // this temporary test control's bounds to the local debug runner.
        if (BuildConfig.DEBUG && cmd=="jdEntryProbe") post {
            val b=android.graphics.Rect()
            if (isShown && getGlobalVisibleRect(b)) {
                val xy=IntArray(2)
                getLocationOnScreen(xy)
                android.util.Log.i("DPJdEntry","button x="+(xy[0]+width/2)+" y="+(xy[1]+height/2))
            }
        }
    }

    private fun line()=LinearLayout(context).apply { gravity=Gravity.CENTER_VERTICAL }
    private fun column()=LinearLayout(context).apply { orientation=LinearLayout.VERTICAL }
    private fun LinearLayout.put(child: View, w: Int=-1, h: Int=-2, weight: Float=0f, gap: Int=0) {
        val lp=LinearLayout.LayoutParams(if (w>0) dp(w) else w,if (h>0) dp(h) else h,weight)
        if (orientation==LinearLayout.VERTICAL) lp.topMargin=dp(gap) else lp.marginStart=dp(gap)
        addView(child,lp)
    }

    private fun root(ball: Boolean)=object : LinearLayout(context) {
        override fun dispatchTouchEvent(event: MotionEvent): Boolean {
            when (event.actionMasked) {
                MotionEvent.ACTION_DOWN -> pressed=true
                MotionEvent.ACTION_CANCEL, MotionEvent.ACTION_UP -> pressed=false
                MotionEvent.ACTION_OUTSIDE -> if (!ball && !pressed) act("fold")
            }
            val handled=super.dispatchTouchEvent(event)
            if (!handled && event.actionMasked==MotionEvent.ACTION_DOWN) pressed=false
            if (!pressed && afterTouch!=null) post {
                if (!touching() && window===this) {
                    val refresh=afterTouch
                    afterTouch=null
                    refresh?.invoke()
                }
            }
            return handled
        }
    }

    private fun orb(badge: String): View {
        val tint=if (badge in setOf("接管","暂停","待处理")) warn else mint
        val running=badge=="比价中"
        val sign=when {
            running -> "◌"
            badge=="结果" -> "✓"
            badge=="暂停" -> "Ⅱ"
            badge=="接管" -> "!"
            else -> "⇄"
        }
        return root(true).apply {
            orientation=LinearLayout.VERTICAL
            gravity=Gravity.CENTER
            background=bg(ink,28).apply { setStroke(dp(2),tint) }
            contentDescription="DP 悬浮比价，$badge，点按展开，拖动贴边"
            setOnClickListener { act("menu") }
            moveHandle(this,"orb")
            put(label(sign,18f,tint,true).apply { gravity=Gravity.CENTER },h=20)
            put(label(badge,if (badge.length>2) 11f else 14f,tint,true).apply {
                gravity=Gravity.CENTER
                isSingleLine=true
            },h=19)
        }
    }

    private fun heading(name: String, kind: String): View = line().apply {
        val compact=kind=="compact"
        val grip=label("⠿  "+name,if (compact) 12.5f else 14f,mint,true).apply {
            maxLines=if (compact) 2 else 1
            ellipsize=TextUtils.TruncateAt.END
            contentDescription="$name，拖动标题栏移动悬浮窗"
            if (compact) setOnClickListener { act("expand") }
        }
        moveHandle(grip,kind)
        put(grip,0,42,1f)
        put(button("↘  收起","fold",faint,dim,12f),65,34,gap=6)
    }

    private fun LinearLayout.site(value: String) {
        val name=listOf("淘宝","天猫","京东").firstOrNull { it in value }
        if (name!=null) {
            val brand=when(name) {
                "淘宝" -> Color.rgb(255,88,0)
                "京东" -> Color.rgb(231,42,51)
                else -> Color.rgb(254,0,54)
            }
            put(label(if (name=="京东") "JD" else name.take(1),10f,Color.WHITE,true).apply {
                gravity=Gravity.CENTER
                background=bg(brand,5)
            },19,19)
        }
        put(label(value,13f,white,true),-2,-2,gap=if(name==null) 0 else 5)
    }

    private fun LinearLayout.menu(title: String, actions: Map<String,String>) {
        if (title.isNotBlank()) put(label(title).apply { setLineSpacing(0f,1.3f) },gap=5)
        put(button("⌗  "+actions.getValue("read")+"   ›","read",mint,ink,15f),h=44,gap=13)
        val secondary=line()
        for (cmd in listOf("detail","history","hide")) {
            val value=actions[cmd] ?: continue
            val text=if(cmd=="detail") "非标品" else value
            secondary.put(button(text,cmd,transparent,dim,12f).apply { contentDescription=value },0,40,1f)
        }
        put(secondary,gap=5)
        actions["probe"]?.let { put(button(it,"probe"),h=40,gap=5) }
    }

    private fun LinearLayout.setup(title: String, actions: Map<String,String>) {
        val lines=title.lines()
        val route=lines.first().split('→')
        put(line().apply {
            if (route.size==2) {
                site(route[0].trim())
                put(label(" → ",14f,muted),-2)
                site(route[1].trim())
            } else put(label("本次权限",13f),-2)
            put(label("仅本次",12f,muted).apply { gravity=Gravity.END or Gravity.CENTER_VERTICAL },0,36,1f)
            actions["switchTarget"]?.let { text ->
                put(button(text,"switchTarget",soft,mint,12f),-2,36,gap=7)
            }
        })
        put(View(context).apply { setBackgroundColor(outline) },h=1,gap=6)
        put(label("允许自动加购",13.5f,white,true),gap=12)
        val options=line().apply {
            setPadding(dp(4),dp(4),dp(4),dp(4))
            background=bg(dark)
        }
        for (cmd in listOf("off","same","near")) {
            val raw=actions.getValue(cmd)
            val picked=raw.startsWith("✓")
            val item=button(raw.removePrefix("✓").trim(),cmd,if(picked) pick else transparent,if(picked) mint else dim,13f)
            item.isSelected=picked
            options.put(item,0,36,1f,gap=if(cmd=="off") 0 else 3)
        }
        put(options,gap=9)
        actions["mark"]?.let { value ->
            val enabled=value.contains("开启")
            val toggle=FrameLayout(context).apply {
                background=bg(if(enabled) mint else Color.rgb(86,98,94),16)
                addView(View(context).apply { background=bg(if(enabled) ink else Color.WHITE,8) },
                    FrameLayout.LayoutParams(dp(16),dp(16),Gravity.CENTER_VERTICAL or
                        (if(enabled) Gravity.END else Gravity.START)).apply {
                        marginStart=dp(3); marginEnd=dp(3)
                    })
            }
            put(line().apply {
                put(label("只勾选目标行",13.5f,white,true),0,-2,1f)
                put(toggle,37,22)
                contentDescription=value
                setOnClickListener { act("mark") }
            },h=48)
        }
        val note=(if(route.size==2) lines.drop(1) else lines).joinToString("\n")
        if (note.isNotBlank()) put(label(note,12f,dim).apply { setLineSpacing(0f,1.25f) })
        put(line().apply {
            put(button(actions["cancelSetup"] ?: "返回","cancelSetup"),72,42)
            put(button(actions.getValue("begin"),"begin",mint,ink),0,42,1f,8)
        },gap=14)
    }

    private fun LinearLayout.steps(stage: Int,gap: Int) {
        if (stage !in 0..4) return
        val bar=line()
        repeat(5) { i ->
            bar.put(View(context).apply { background=bg(if(i<=stage) mint else outline,2) },
                0,3,1f,if(i==0) 0 else 4)
        }
        bar.contentDescription="第${stage+1}步，共5步"
        put(bar,gap=gap)
    }

    private fun LinearLayout.progress(title: String, actions: Map<String,String>, stage: Int, refresh: ()->Unit) {
        val paused="confirm" in actions || "resume" in actions || "assist" in actions
        val lines=title.lines()
        put(label(lines.first(),15f,if(paused) warn else white,true),gap=2)
        for (msg in lines.drop(1).filter { it.isNotBlank() }) {
            put(label(msg,12.5f,if ("已核 ¥" in msg) mint else dim),gap=5)
        }
        steps(stage,12)
        val primary=listOf("confirm","assist","resume","pause").firstOrNull { it in actions }
        val extras=actions.filterKeys { it!=primary && it!="stop" }
        put(line().apply {
            if (primary!=null) {
                val text=actions.getValue(primary)
                put(button(text,primary,if(paused) mint else soft,if(paused) ink else mint,13f),0,40,1f)
            }
            actions["stop"]?.let { put(button(it,"stop",soft,white,13f),74,40,gap=7) }
            if (extras.isNotEmpty()) put(button("⋯","",soft,white,19f).apply {
                contentDescription="更多操作"
                setOnClickListener { more=!more; refresh() }
            },40,40,gap=7)
        },gap=12)
        if (more) for ((cmd,name) in extras) put(button(name,cmd,soft,white,13f),h=40,gap=7)
    }

    private fun LinearLayout.result(title: String, actions: Map<String,String>) {
        val lines=title.lines().filter { it.isNotBlank() }
        put(label(lines.firstOrNull().orEmpty(),22f,mint,true),gap=3)
        val note=lines.drop(1).joinToString("\n")
        if (note.isNotBlank()) put(label(note,12.5f,dim),gap=6)
        for (cmd in listOf("source","target")) {
            val value=actions[cmd] ?: continue
            val summary=value.substringBefore('\n')
            val spec=value.substringAfter('\n',"")
            val name=summary.substringBefore('¥').trim().take(2)
            val amount=summary.substringAfter('¥',"").let { if(it.isEmpty()) "" else "¥$it" }
            val cheaper=lines.firstOrNull()?.startsWith(name+"便宜")==true
            val entry=column().apply {
                background=bg(if(cheaper) pick else faint)
                setPadding(dp(10),dp(10),dp(10),dp(10))
                put(line().apply {
                    site(name)
                    put(label(summary.substringBefore('¥').trim().drop(2).trim(),11f,muted),0,-2,1f,6)
                    put(label(amount,16f,if(cheaper) mint else white,true),-2)
                    put(label("›",17f),-2,gap=6)
                })
                if (spec.isNotEmpty()) put(label(spec,11.5f,dim),gap=5)
                contentDescription=value
                setOnClickListener { act(cmd) }
            }
            put(entry,gap=8)
        }
        put(line().apply {
            actions["history"]?.let { put(button(it,"history",soft,white,13f),0,42,1f) }
            actions["adjust"]?.let { put(button(it,"adjust",mint,ink,14f),0,42,1f,8) }
        },gap=14)
    }

    fun show(title: String, actions: List<Pair<String,String>> = emptyList(), badge: String="比价",
             stage: Int=-1): Boolean {
        val (width,height)=room()
        val allowed=Settings.canDrawOverlays(context)
        val map=actions.toMap()
        val ball=title.isEmpty() && actions.isEmpty()
        val compact=actions.singleOrNull()?.first=="expand"
        val progress=!ball && !compact && "stop" in map && ("confirm" in map || "pause" in map || "resume" in map || "assist" in map)
        val setup="begin" in map && map.keys.containsAll(listOf("off","same","near"))
        val result="adjust" in map && "read" !in map
        val kind=when { ball -> "orb"; compact -> "compact"; else -> "panel" }
        if (!progress) more=false
        val key="$title/$actions/$width/$height/$allowed/$badge/$stage/$more"
        if (allowed && window?.isAttachedToWindow==true) {
            if (current==key) { afterTouch=null; return true }
            if (touching()) {
                // Preserve the drag handle until release, then paint the newest state.
                afterTouch={ show(title,actions,badge,stage) }
                return true
            }
        }
        hide()
        if (!allowed) return false
        val widthDp=when { compact -> 284; progress -> 309; result -> 340; else -> 326 }
        params.width=if(ball) dp(56) else minOf(dp(widthDp),width-dp(20))
        val view=if(ball) orb(badge) else root(false).apply {
            orientation=LinearLayout.VERTICAL
            val side=if (width<dp(355)) 11 else 14
            background=bg(ink,if(progress) 18 else 21).apply { setStroke(maxOf(1,dp(1)),outline) }
            setPadding(dp(side),dp(6),dp(side),dp(if(compact) 6 else 12))
            val name=when {
                compact -> title.lineSequence().first()+"  ›"
                setup -> "标品比价"
                result -> "比价结果"
                "confirm" in map -> "比价 · 待确认"
                progress -> if ("resume" in map || "assist" in map) "比价 · 已暂停" else "DealPilot · 比价中"
                "assist" in map -> "比价 · 已暂停"
                "reviewed" in map -> "购物车待核对"
                else -> "DealPilot"
            }
            put(heading(name,kind))
            if (compact) steps(stage,2)
            if (!compact) {
                val body=column()
                when {
                    setup -> body.setup(title,map)
                    progress -> body.progress(title,map,stage) { show(title,actions,badge,stage) }
                    result -> body.result(title,map)
                    "read" in map -> body.menu(title,map)
                    else -> {
                        body.put(label(title),gap=4)
                        for ((cmd,text) in actions) body.put(button(text,cmd),h=42,gap=6)
                    }
                }
                put(ScrollView(context).apply { addView(body) })
            }
        }
        view.measure(View.MeasureSpec.makeMeasureSpec(params.width,View.MeasureSpec.EXACTLY),
            View.MeasureSpec.makeMeasureSpec((height-dp(10)).coerceAtLeast(dp(56)),View.MeasureSpec.AT_MOST))
        params.height=if(ball) dp(56) else view.measuredHeight
        val right=(width-params.width).coerceAtLeast(0)
        val bottom=(height-params.height).coerceAtLeast(0)
        val edge=minOf(dp(5),right/2)
        params.x=if (ball) {
            if (prefs.getBoolean("dockRight",true)) right-edge else edge
        } else prefs.getInt(kind+"Left",right/2).coerceIn(0,right)
        val initial=when {
            ball -> bottom/2
            compact -> dp(16)
            result -> bottom-dp(10)
            progress -> if(stage==1 || stage==4) dp(14) else bottom-dp(16)
            else -> (bottom*.64).toInt()
        }
        params.y=prefs.getInt(kind+"Top",initial).coerceIn(0,bottom)
        params.flags=baseFlags
        if (!ball) params.flags=params.flags or WindowManager.LayoutParams.FLAG_WATCH_OUTSIDE_TOUCH
        if (compact || "pause" in map || badge=="比价中")
            params.flags=params.flags or WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON
        return runCatching {
            wm.addView(view,params)
            window=view
            current=key
            true
        }.getOrDefault(false)
    }
}
