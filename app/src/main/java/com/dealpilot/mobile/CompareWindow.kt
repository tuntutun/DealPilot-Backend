package com.dealpilot.mobile

import android.animation.ValueAnimator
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
    private val sea=Color.rgb(16,45,80)
    private val gold=Color.rgb(255,204,82)
    private val paper=Color.rgb(17,21,29)
    private val dim=Color.rgb(203,215,231)
    private val warn=Color.rgb(255,193,112)
    private val ink=Color.rgb(250,250,251)
    private val soft=Color.rgb(40,57,79)
    private val faint=Color.rgb(32,35,43)
    private val selectedFill=Color.rgb(56,49,38)
    private val track=Color.rgb(58,79,105)
    private val muted=Color.rgb(187,191,201)
    private val outline=Color.rgb(73,92,118)
    private val transparent=Color.TRANSPARENT

    private fun bg(fill: Int,round: Int=11)=GradientDrawable().apply {
        setColor(fill)
        cornerRadius=dp(round).toFloat()
    }

    private var shiftedFrom: Int? = null
    private var runningOrb = false

    fun pinnedRibbon(): PinnedRibbon? {
        val root = window ?: return null
        if (ribbonKey == null && !runningOrb) return null
        if (!root.isAttachedToWindow || !root.isShown || !root.isLaidOut) return null
        val id = runCatching { root.createAccessibilityNodeInfo()?.windowId }
            .getOrNull()?.takeIf { it >= 0 } ?: return null
        val xy = IntArray(2)
        root.getLocationOnScreen(xy)
        return PinnedRibbon(id, Box(xy[0], xy[1], xy[0] + root.width, xy[1] + root.height))
    }

    fun positionFor(target: Box?): Boolean {
        val root = window ?: return false
        // A first read can start in the same main-loop turn as addView. Allow
        // layout to finish during the pre-capture wait, then verify the live ID.
        if (target == null && (ribbonKey != null || runningOrb) && !root.isLaidOut) return true
        val ribbon = pinnedRibbon() ?: return false
        if (target == null || !ribbon.bounds.overlaps(target)) return true
        val available = room().second - params.height - params.y
        val offset = ribbon.offset(target, dp(4), available) ?: return false
        shiftedFrom = params.y
        params.y += offset
        return runCatching { wm.updateViewLayout(root, params) }.isSuccess
    }

    fun restorePosition() {
        val origin = shiftedFrom ?: return
        shiftedFrom = null
        val root = window ?: return
        params.y = origin
        if (root.isAttachedToWindow) runCatching { wm.updateViewLayout(root, params) }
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
        shiftedFrom = null
        window?.let { old ->
            val id=runCatching { old.createAccessibilityNodeInfo()?.windowId }.getOrNull() ?: -1
            val now=SystemClock.elapsedRealtime()
            removed.entries.removeAll { it.value<=now }
            if (id>=0) removed[id]=now+2500
            runCatching { wm.removeViewImmediate(old) }
        }
        window=null
        runningOrb=false
        ribbonKey=null
        ribbonTitle=null
        ribbonInfo=null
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

    private fun label(value: String,size: Float=14f,color: Int=ink,bold: Boolean=false)=TextView(context).apply {
        text=value
        textSize=size
        setTextColor(color)
        setLineSpacing(0f,1.13f)
        includeFontPadding=false
        gravity=Gravity.CENTER_VERTICAL
        if (bold) typeface=Typeface.create("sans-serif-medium",Typeface.NORMAL)
    }

    private fun button(value: String,cmd: String,fill: Int=soft,color: Int=ink,size: Float=14f)=Button(context).apply {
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
        background=RippleDrawable(android.content.res.ColorStateList.valueOf(0x20FFCC52),bg(fill),bg(ink))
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
                MotionEvent.ACTION_OUTSIDE -> if (!ball && !pressed && ribbonKey==null) act("fold")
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
        val tint=if (badge in setOf("接管","暂停","待处理","待确认")) warn else gold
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
            background=bg(sea,28).apply { setStroke(dp(2),tint) }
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

    private fun heading(name: String, collapse: Boolean): View = line().apply {
        put(label(name,15f,ink,true).apply {
            maxLines=1
            ellipsize=TextUtils.TruncateAt.END
        },0,36,1f)
        put(if (collapse) button("收起详情","compact",soft,gold,12f)
            else button("↘  收起","fold",soft,gold,12f),72,34,gap=6)
    }

    private fun LinearLayout.site(value: String) {
        val name=listOf("淘宝","京东").firstOrNull { it in value }
        if (name!=null) {
            val brand=if (name=="京东") Color.rgb(231,42,51) else Color.rgb(255,88,0)
            put(label(if (name=="京东") "JD" else name.take(1),10f,Color.WHITE,true).apply {
                gravity=Gravity.CENTER
                background=bg(brand,5)
            },19,19)
        }
        put(label(value,13f,ink,true),-2,-2,gap=if(name==null) 0 else 5)
    }

    private fun LinearLayout.menu(title: String, actions: Map<String,String>) {
        if (title.isNotBlank()) put(label(title).apply { setLineSpacing(0f,1.3f) },gap=5)
        put(button(actions.getValue("read"),"read",gold,paper,15f),h=44,gap=13)
        val secondary=line()
        for (cmd in listOf("detail","history","hide")) {
            val value=actions[cmd] ?: continue
            val text=if(cmd=="detail") "非标品" else value
            secondary.put(button(text,cmd,transparent,dim,12f).apply { contentDescription=value },0,40,1f)
        }
        put(secondary,gap=5)
        actions["probe"]?.let { put(button(it,"probe"),h=40,gap=5) }
    }

    private fun LinearLayout.steps(stage: Int,gap: Int) {
        if (stage !in 0..4) return
        val bar=line().apply { background=bg(track,2) }
        repeat(5) { i ->
            bar.put(View(context).apply { background=bg(if(i<=stage) gold else track,2) },
                0,3,1f)
        }
        bar.contentDescription="第${stage+1}步，共5步"
        put(bar,gap=gap)
    }

    private fun platformLogo(store: Store, state: LogoState): View {
        val jd = store == Store.JD
        val brand = if (jd) Color.rgb(233,39,48) else Color.rgb(255,91,8)
        val gray = Color.rgb(140,144,152)
        val fill = bg(if (state == LogoState.DONE) brand else gray, 8)
        return label(if (jd) "JD" else "淘",if (jd) 13f else 17f,Color.WHITE,true).apply {
            gravity=Gravity.CENTER
            background=fill
            contentDescription=store.title+"，"+state.hint
            if (state == LogoState.ACTIVE) {
                // The window, text and sibling logo stay opaque. Keep phase across brief hides.
                addOnAttachStateChangeListener(object : View.OnAttachStateChangeListener {
                    private var pulse: ValueAnimator?=null
                    override fun onViewAttachedToWindow(v: View) {
                        if (!ValueAnimator.areAnimatorsEnabled()) { fill.setColor(brand); return }
                        val animation=ValueAnimator.ofArgb(brand,gray,brand).apply {
                            duration=1600L
                            repeatCount=ValueAnimator.INFINITE
                            interpolator=android.view.animation.LinearInterpolator()
                            addUpdateListener { fill.setColor(it.animatedValue as Int) }
                        }
                        pulse=animation
                        animation.start()
                        animation.currentPlayTime=SystemClock.uptimeMillis()%animation.duration
                    }
                    override fun onViewDetachedFromWindow(v: View) {
                        pulse?.cancel()
                        pulse=null
                    }
                })
            }
        }
    }

    private var ribbonTitle: TextView?=null
    private var ribbonInfo: TextView?=null
    private var ribbonKey: String?=null

    private fun updateRibbon(title:String, site:Store) {
        val lines=title.lines().filter { it.isNotBlank() }
        ribbonTitle?.apply {
            text=lines.firstOrNull().orEmpty()
            contentDescription=site.title+"，"+title+"，点按展开"
        }
        ribbonInfo?.text=site.title+" · "+(lines.getOrNull(1) ?: "正在比价")
    }

    private fun LinearLayout.runner(title:String, actions:Map<String,String>, stage:Int,
                                    source:Store, target:Store, ribbon:CompareRibbon) {
        val current=if(ribbon.onTarget) target else source
        put(line().apply {
            put(column().apply {
                put(label(ribbon.count.toString(),25f,gold,true).apply { gravity=Gravity.CENTER },h=30)
                put(label("已核价",11f,dim).apply { gravity=Gravity.CENTER },h=16)
            },48,46)
            put(View(context).apply { setBackgroundColor(outline) },1,38,gap=6)
            put(column().apply {
                gravity=Gravity.CENTER_VERTICAL
                val heading=label("",15f,ink,true).apply { isSingleLine=true; ellipsize=TextUtils.TruncateAt.END }
                val note=label("",12f,dim).apply { isSingleLine=true; ellipsize=TextUtils.TruncateAt.END }
                ribbonTitle=heading
                ribbonInfo=note
                put(heading,h=24)
                put(note,h=19)
                setOnClickListener { act("expand") }
            },0,48,1f,11)
            put(button("DP","fold",gold,sea,16f).apply { contentDescription="收起为悬浮球" },40,40,gap=6)
        })
        updateRibbon(title,current)
        steps(stage,7)
        put(line().apply {
            put(platformLogo(source,ribbon.source),30,30)
            put(platformLogo(target,ribbon.target),30,30,gap=11)
            put(View(context),0,1,1f)
            put(label(if(ribbon.onTarget) "2/2" else "1/2",13f,ink,true).apply {
                gravity=Gravity.CENTER
                background=bg(track,14)
            },45,27)
            actions["pause"]?.let {
                put(button("Ⅱ","pause",gold,sea,15f).apply { contentDescription=it },38,38,gap=8)
            }
            actions["stop"]?.let {
                put(button("■","stop",soft,ink,15f).apply { contentDescription=it },38,38,gap=6)
            }
        },gap=7)
    }

    private fun LinearLayout.progress(title: String, actions: Map<String,String>, stage: Int, refresh: ()->Unit) {
        val paused="confirm" in actions || "resume" in actions || "assist" in actions
        val lines=title.lines()
        put(label(lines.first(),15f,if(paused) warn else ink,true),gap=2)
        for (msg in lines.drop(1).filter { it.isNotBlank() }) {
            put(label(msg,12.5f,if ("已核 ¥" in msg) gold else dim),gap=5)
        }
        steps(stage,12)
        val primary=listOf("confirm","assist","resume","pause").firstOrNull { it in actions }
        val extras=actions.filterKeys { it!=primary && it!="stop" && it!="compact" }
        put(line().apply {
            if (primary!=null) {
                val text=actions.getValue(primary)
                put(button(text,primary,if(paused) gold else soft,if(paused) paper else gold,13f),0,40,1f)
            }
            actions["stop"]?.let { put(button(it,"stop",soft,ink,13f),74,40,gap=7) }
            if (extras.isNotEmpty()) put(button("⋯","",soft,ink,19f).apply {
                contentDescription="更多操作"
                setOnClickListener { more=!more; refresh() }
            },40,40,gap=7)
        },gap=12)
        if (more) for ((cmd,name) in extras) put(button(name,cmd,soft,ink,13f),h=40,gap=7)
    }

    private fun LinearLayout.finished(title:String, actions:Map<String,String>, source:Store, target:Store,
                                      ribbon:CompareRibbon, expand:()->Unit) {
        val summary=title.substringBefore('\n')
        put(line().apply {
            put(label(summary+"  ﹀",16f,gold,true).apply {
                maxLines=2
                ellipsize=TextUtils.TruncateAt.END
                setOnClickListener { expand() }
            },0,47,1f)
            put(button("DP","fold",gold,sea,16f).apply { contentDescription="收起为悬浮球" },40,40,gap=5)
        })
        put(View(context).apply { setBackgroundColor(outline) },h=1,gap=7)
        put(line().apply {
            fun price(cmd:String, store:Store, state:LogoState) {
                val value=actions.getValue(cmd).substringBefore('\n')
                val entry=line().apply {
                    put(platformLogo(store,state),26,26)
                    put(label(value.removePrefix(store.title).trim(),13f,ink,true).apply {
                        isSingleLine=true
                        setAutoSizeTextTypeUniformWithConfiguration(10,14,1,android.util.TypedValue.COMPLEX_UNIT_SP)
                    },0,36,1f,5)
                    contentDescription=value
                    setOnClickListener { act(cmd) }
                }
                put(entry,0,40,1f)
            }
            price("source",source,ribbon.source)
            price("target",target,ribbon.target)
            put(button("详情","history",gold,sea,13f),57,35,gap=3)
        },gap=6)
    }

    private fun LinearLayout.result(title: String, actions: Map<String,String>) {
        val lines=title.lines().filter { it.isNotBlank() }
        put(label(lines.firstOrNull().orEmpty(),22f,gold,true),gap=3)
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
                background=bg(if(cheaper) selectedFill else faint)
                setPadding(dp(10),dp(10),dp(10),dp(10))
                put(line().apply {
                    site(name)
                    put(label(summary.substringBefore('¥').trim().drop(2).trim(),11f,muted),0,-2,1f,6)
                    put(label(amount,16f,if(cheaper) gold else ink,true),-2)
                    put(label("›",17f),-2,gap=6)
                })
                if (spec.isNotEmpty()) put(label(spec,11.5f,dim),gap=5)
                contentDescription=value
                setOnClickListener { act(cmd) }
            }
            put(entry,gap=8)
        }
        put(line().apply {
            actions["history"]?.let { put(button(it,"history",soft,ink,13f),0,42,1f) }
            actions["adjust"]?.let { put(button(it,"adjust",gold,paper,14f),0,42,1f,8) }
        },gap=14)
    }

    fun show(title: String, actions: List<Pair<String,String>> = emptyList(), badge: String="比价",
             stage: Int=-1, source:Store?=null, target:Store?=null, ribbon:CompareRibbon?=null): Boolean {
        val (width,height)=room()
        val allowed=Settings.canDrawOverlays(context)
        val map=actions.toMap()
        val ball=title.isEmpty() && actions.isEmpty()
        val compact="expand" in map
        val progress=!ball && !compact && "stop" in map && ("confirm" in map || "pause" in map || "resume" in map || "assist" in map)
        val result="adjust" in map && "read" !in map
        if (!progress && !result) more=false
        val briefResult=result && !more && source!=null && target!=null && ribbon!=null
        val layoutKey="$actions/$width/$height/$allowed/$badge/$stage/$more/$source/$target/$ribbon"
        val key=if (ball) "orb/$badge/$width/$height/$allowed" else "$title/$layoutKey"
        if (allowed && window?.isAttachedToWindow==true) {
            if (current==key) { afterTouch=null; return true }
            if (touching()) {
                // Preserve the drag handle until release, then paint the newest state.
                afterTouch={ show(title,actions,badge,stage,source,target,ribbon) }
                return true
            }
            if (compact && ribbon!=null && ribbonKey==layoutKey && source!=null && target!=null) {
                updateRibbon(title,if (ribbon.onTarget) target else source)
                current=key
                afterTouch=null
                return true
            }
        }
        if (!allowed) { hide(); return false }
        // Never remove the overlay for status, platform or progress updates.
        val mounted=if (compact && ribbonKey!=null)
            (window as? LinearLayout)?.takeIf { it.parent!=null } else null
        if (mounted==null) hide() else mounted.removeAllViews()
        val widthDp=if (compact || result || progress) 430 else 364
        params.width=if(ball) dp(56) else minOf(dp(widthDp),width-dp(20))
        val view=if(ball) orb(badge) else (mounted ?: root(false)).apply {
            orientation=LinearLayout.VERTICAL
            val side=if (width<dp(355)) 11 else 14
            background=bg(if(compact || result) sea else paper,16).apply { setStroke(maxOf(1,dp(1)),outline) }
            setPadding(dp(side),dp(if(compact) 11 else 6),dp(side),dp(if(compact) 10 else 12))
            val name=when {
                compact -> title.lineSequence().first()+"  ›"
                result -> "比价结果"
                "confirm" in map -> "比价 · 待确认"
                progress -> if ("resume" in map || "assist" in map) "比价 · 已暂停" else "DealPilot · 比价中"
                "assist" in map -> "比价 · 已暂停"
                "reviewed" in map -> "购物车待核对"
                else -> "DealPilot"
            }
            if (compact && source!=null && target!=null && ribbon!=null) {
                runner(title,map,stage,source,target,ribbon)
                ribbonKey=layoutKey
            } else if (briefResult) {
                finished(title,map,requireNotNull(source),requireNotNull(target),requireNotNull(ribbon)) {
                    more=true
                    show(title,actions,badge,stage,source,target,ribbon)
                }
            } else put(heading(name,"compact" in map))
            if (!compact && !briefResult) {
                val body=column()
                when {
                    progress -> body.progress(title,map,stage) { show(title,actions,badge,stage,source,target,ribbon) }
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
        } else right/2
        params.y=when {
            shiftedFrom!=null -> params.y.coerceIn(0,bottom)
            ball -> prefs.getInt("orbTop",bottom/2).coerceIn(0,bottom)
            else -> minOf(dp(10),bottom)
        }
        params.flags=baseFlags
        if (!ball) params.flags=params.flags or WindowManager.LayoutParams.FLAG_WATCH_OUTSIDE_TOUCH
        if (compact || "pause" in map || badge=="比价中")
            params.flags=params.flags or WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON
        return runCatching {
            if (mounted==null) wm.addView(view,params) else wm.updateViewLayout(view,params)
            window=view
            runningOrb=ball && badge=="比价中"
            current=key
            true
        }.onFailure { hide() }.getOrDefault(false)
    }
}
