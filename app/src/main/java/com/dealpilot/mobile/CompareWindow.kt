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
import android.widget.ImageView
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
    // Same deep jade and mint as the in-app comparison receipt. Keep the
    // merchant's images out of the text backdrop, including on unblurred devices.
    private val mint=0xFFB8F8DC.toInt()
    private val deep=0xFF102E29.toInt()
    private val ink=Color.WHITE
    private val dim=0xFFD1E9E2.toInt()
    private val soft=0x21FFFFFF
    private val faint=0x12FFFFFF
    private val track=0x38FFFFFF
    private val outline=0x28FFFFFF
    private val ripple=0x2BB8F8DC
    private val transparent=Color.TRANSPARENT

    private fun jade(radius:Int)=GradientDrawable(GradientDrawable.Orientation.TR_BL,
        intArrayOf(0xFF326B5D.toInt(),0xFF10372F.toInt(),deep)).apply {
        cornerRadius=dp(radius).toFloat()
        setStroke(maxOf(1,dp(1)),0x54D7FFF1)
    }

    private fun primary()=GradientDrawable(GradientDrawable.Orientation.TL_BR,
        intArrayOf(0xFFD0FFEB.toInt(),mint,0xFF99E9C7.toInt())).apply {
        cornerRadius=dp(15).toFloat()
        setStroke(maxOf(1,dp(1)),0x82FFFFFF.toInt())
    }

    private fun tag() = ImageView(context).apply {
        setImageResource(R.drawable.ic_dew_tag)
        importantForAccessibility=View.IMPORTANT_FOR_ACCESSIBILITY_NO
    }

    private fun foldButton() = ImageView(context).apply {
        setImageResource(R.drawable.ic_dealpilot)
        setColorFilter(mint)
        setPadding(dp(6),dp(6),dp(6),dp(6))
        background=RippleDrawable(android.content.res.ColorStateList.valueOf(ripple),
            bg(faint,24).apply { setStroke(dp(2),mint) },null)
        contentDescription="收起为悬浮球"
        setOnClickListener { act("fold") }
    }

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
        background=RippleDrawable(android.content.res.ColorStateList.valueOf(ripple),
            if (fill==mint) primary() else bg(fill,15),bg(ink,15))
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
        val tint=if (badge in setOf("接管","暂停","待处理","待确认")) ink else mint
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
            background=jade(28)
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
        put(if (collapse) button("收起详情","compact",soft,mint,12f)
            else button("↘  收起","fold",soft,mint,12f),72,34,gap=6)
    }

    private fun LinearLayout.site(value: String) {
        val name=listOf("淘宝","京东").firstOrNull { it in value }
        if (name!=null) {
            val brand=if (name=="京东") Color.rgb(233,39,48) else Color.rgb(255,91,8)
            put(label(if (name=="京东") "JD" else name.take(1),10f,Color.WHITE,true).apply {
                gravity=Gravity.CENTER
                background=bg(brand,5)
            },19,19)
        }
        put(label(value,13f,ink,true),-2,-2,gap=if(name==null) 0 else 5)
    }

    private fun LinearLayout.menu(title: String, actions: Map<String,String>,
                                  source: Store?, target: Store?) {
        val small = params.width < dp(350) || context.resources.configuration.fontScale > 1.12f
        val cmd = if ("begin" in actions) "begin" else "read"
        put(line().apply {
            val size = if (small) 41 else 55
            put(tag(),size,size)
            put(column().apply {
                put(label("帮你比同款，找平替",if (small) 14f else 16f,ink,true))
                if (source!=null && target!=null && small) {
                    put(label(source.title+" → "+target.title,12f,dim),gap=5)
                } else if (source!=null && target!=null) {
                    put(line().apply {
                        site(source.title)
                        put(label("→",13f,dim),-2,gap=6)
                        put(line().apply { site(target.title) },-2,gap=6)
                    },gap=6)
                } else put(label("购物车比价",12f,dim),gap=5)
            },0,-2,1f,6)
            put(button(actions.getValue(cmd)+" ›",cmd,mint,deep,14f).apply {
                contentDescription=actions.getValue(cmd)
                isSingleLine=true
                setAutoSizeTextTypeUniformWithConfiguration(11,14,1,android.util.TypedValue.COMPLEX_UNIT_SP)
            },if (small) 87 else 100,44,gap=5)
        },gap=6)
        // Always show the real authorization, recovery or error text before a tap.
        if (title.isNotBlank()) put(label(title,12.5f,dim),gap=9)
        val secondary=line()
        for (action in listOf("detail","history","hide","cancelSetup","fold")) {
            val value=if (action=="fold") "收起" else actions[action] ?: continue
            val text=when(action) {
                "detail" -> "非标品"
                "hide" -> "关闭悬浮球"
                else -> value
            }
            secondary.put(button(text,action,transparent,dim,12f).apply { contentDescription=value },0,40,1f)
        }
        put(secondary,gap=4)
        actions["probe"]?.let { put(button(it,"probe"),h=40,gap=5) }
    }

    private fun LinearLayout.steps(stage: Int,gap: Int) {
        if (stage !in 0..4) return
        val bar=line().apply { background=bg(track,2) }
        repeat(5) { i ->
            bar.put(View(context).apply { background=bg(if(i<=stage) mint else transparent,2) },
                0,3,1f)
        }
        bar.contentDescription="第${stage+1}步，共5步"
        put(bar,gap=gap)
    }

    private fun platformLogo(store: Store, state: LogoState, mini: Boolean = false): View {
        val jd = store == Store.JD
        val brand = if (jd) Color.rgb(233,39,48) else Color.rgb(255,91,8)
        val gray = Color.rgb(140,144,152)
        val fill = bg(if (state == LogoState.DONE) brand else gray, if(mini) 5 else 8)
        return label(if (jd) "JD" else "淘",if (mini) (if(jd) 10f else 12f) else (if(jd) 13f else 17f),Color.WHITE,true).apply {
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
            text=lines.firstOrNull().orEmpty()+"  ﹀"
            contentDescription=site.title+"，"+title+"，点按展开"
        }
        ribbonInfo?.text=lines.getOrNull(1).orEmpty()
    }

    private fun LinearLayout.runner(title:String, actions:Map<String,String>, stage:Int,
                                    source:Store, target:Store, ribbon:CompareRibbon) {
        val current=if(ribbon.onTarget) target else source
        put(line().apply {
            put(foldButton(),40,40)
            put(column().apply {
                put(label("",15f,ink,true).apply {
                    isSingleLine=true
                    ellipsize=TextUtils.TruncateAt.END
                    ribbonTitle=this
                },h=25)
                put(line().apply {
                    put(platformLogo(source,ribbon.source,mini=true),18,18)
                    put(platformLogo(target,ribbon.target,mini=true),18,18,gap=4)
                    val position=if (ribbon.onTarget) "2/2" else "1/2"
                    put(label(current.title+" · "+position,12f,dim),-2,gap=6)
                    put(label("",11f,dim).apply {
                        isSingleLine=true
                        ellipsize=TextUtils.TruncateAt.END
                        ribbonInfo=this
                    },0,-2,1f,4)
                },h=22)
                setOnClickListener { act("expand") }
            },0,-2,1f,9)
            if (params.width>=dp(355) && context.resources.configuration.fontScale<=1.15f) {
                put(label("已核 "+ribbon.count,13f,mint,true),-2,gap=3)
            }
            actions["pause"]?.let {
                put(button("Ⅱ","pause",soft,mint,16f).apply { contentDescription=it },40,40,gap=6)
            }
            actions["stop"]?.let {
                put(button("■","stop",soft,mint,15f).apply { contentDescription=it },40,40,gap=5)
            }
        })
        updateRibbon(title,current)
        steps(stage,9)
    }

    private fun LinearLayout.progress(title: String, actions: Map<String,String>, stage: Int, refresh: ()->Unit) {
        val paused="confirm" in actions || "resume" in actions || "assist" in actions
        val lines=title.lines()
        put(label(lines.first(),15f,if(paused) mint else ink,true),gap=2)
        for (msg in lines.drop(1).filter { it.isNotBlank() }) {
            put(label(msg,12.5f,if ("已核 ¥" in msg) mint else dim),gap=5)
        }
        steps(stage,12)
        val primary=listOf("confirm","assist","resume","pause").firstOrNull { it in actions }
        val extras=actions.filterKeys { it!=primary && it!="stop" && it!="compact" }
        put(line().apply {
            if (primary!=null) {
                val text=actions.getValue(primary)
                put(button(text,primary,if(paused) mint else soft,if(paused) deep else mint,13f),0,40,1f)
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
                                      ribbon:CompareRibbon, saving:CompareSavings?, expand:()->Unit) {
        val summary=title.substringBefore('\n')
        put(line().apply {
            put(foldButton(),40,40)
            put(label(if (saving!=null) "比价完成" else "比价结果",16f,ink,true),0,42,1f,10)
            put(button("展开 ﹀","",soft,mint,12f).apply {
                contentDescription="展开比价结果"
                setOnClickListener { expand() }
            },72,40)
        })
        val receipt=column().apply {
            if (saving==null) {
                put(label(summary,16f,ink,true).apply { setOnClickListener { expand() } },gap=12)
            } else {
                put(line().apply {
                    put(column().apply {
                        put(label(saving.store.title+"便宜",15f,ink,true))
                        put(label(saving.amount,44f,mint,true).apply {
                            isSingleLine=true
                            setAutoSizeTextTypeUniformWithConfiguration(18,44,1,android.util.TypedValue.COMPLEX_UNIT_SP)
                        },h=58)
                    },0,-2,1f)
                    put(tag(),85,78)
                    contentDescription=summary
                    setOnClickListener { expand() }
                },gap=9)
            }
            put(column().apply {
                background=bg(faint,16).apply { setStroke(maxOf(1,dp(1)),outline) }
                setPadding(dp(12),0,dp(12),0)
                fun price(cmd:String, store:Store, state:LogoState) {
                    val value=actions.getValue(cmd).substringBefore('\n')
                    val lower=store==saving?.store
                    put(line().apply {
                        put(platformLogo(store,state,mini=true),19,19)
                        put(label(store.title,13f,ink,true),-2,gap=7)
                        if (lower) put(label("更低",11f,mint,true).apply {
                            gravity=Gravity.CENTER
                            background=bg(soft,5)
                        },35,21,gap=6)
                        put(label(value.removePrefix(store.title).trim(),16f,if(lower) mint else ink,true).apply {
                            gravity=Gravity.END or Gravity.CENTER_VERTICAL
                            isSingleLine=true
                            setAutoSizeTextTypeUniformWithConfiguration(10,17,1,android.util.TypedValue.COMPLEX_UNIT_SP)
                        },0,38,1f,5)
                        put(label("›",18f,dim),-2,gap=8)
                        contentDescription=value+"，打开购物车"
                        setOnClickListener { act(cmd) }
                    },h=44)
                }
                price("source",source,ribbon.source)
                put(View(context).apply { setBackgroundColor(outline) },h=1)
                price("target",target,ribbon.target)
            },gap=12)
            put(line().apply {
                put(button("核价明细","history",soft,mint),0,44,1f)
                if (saving!=null) {
                    val cmd=if (saving.store==source) "source" else "target"
                    put(button("去"+saving.store.title+"购物车 ↗",cmd,mint,deep),0,44,1.35f,9)
                } else {
                    put(button(actions.getValue("adjust"),"adjust",mint,deep),0,44,1.35f,9)
                }
            },gap=13)
        }
        put(ScrollView(context).apply { addView(receipt) })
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
                background=bg(if(cheaper) soft else faint)
                setPadding(dp(10),dp(10),dp(10),dp(10))
                put(line().apply {
                    site(name)
                    put(label(summary.substringBefore('¥').trim().drop(2).trim(),11f,dim),0,-2,1f,6)
                    put(label(amount,16f,if(cheaper) mint else ink,true),-2)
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
            actions["adjust"]?.let { put(button(it,"adjust",mint,deep,14f),0,42,1f,8) }
        },gap=14)
    }

    fun show(title: String, actions: List<Pair<String,String>> = emptyList(), badge: String="比价",
             stage: Int=-1, source:Store?=null, target:Store?=null, ribbon:CompareRibbon?=null,
             saving:CompareSavings?=null): Boolean {
        val (width,height)=room()
        val allowed=Settings.canDrawOverlays(context)
        val map=actions.toMap()
        val ball=title.isEmpty() && actions.isEmpty()
        val compact="expand" in map
        val progress=!ball && !compact && "stop" in map && ("confirm" in map || "pause" in map || "resume" in map || "assist" in map)
        val result="adjust" in map && "read" !in map
        if (!progress && !result) more=false
        val offer="read" in map || "begin" in map
        val briefResult=result && !more && source!=null && target!=null && ribbon!=null
        val layoutKey="$actions/$width/$height/$allowed/$badge/$stage/$more/$source/$target/$ribbon/$saving"
        val key=if (ball) "orb/$badge/$width/$height/$allowed" else "$title/$layoutKey"
        if (allowed && window?.isAttachedToWindow==true) {
            if (current==key) { afterTouch=null; return true }
            if (touching()) {
                // Preserve the drag handle until release, then paint the newest state.
                afterTouch={ show(title,actions,badge,stage,source,target,ribbon,saving) }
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
        val widthDp=if (compact || result || progress || offer) 430 else 364
        params.width=if(ball) dp(56) else minOf(dp(widthDp),width-dp(20))
        val view=if(ball) orb(badge) else (mounted ?: root(false)).apply {
            orientation=LinearLayout.VERTICAL
            val side=if (width<dp(355)) 11 else 14
            background=jade(24)
            setPadding(dp(side),dp(if(compact || briefResult || offer) 12 else 6),dp(side),dp(if(offer) 4 else 12))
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
                finished(title,map,requireNotNull(source),requireNotNull(target),requireNotNull(ribbon),saving) {
                    more=true
                    show(title,actions,badge,stage,source,target,ribbon,saving)
                }
            } else if (!offer) put(heading(name,"compact" in map))
            if (!compact && !briefResult) {
                val body=column()
                when {
                    progress -> body.progress(title,map,stage) { show(title,actions,badge,stage,source,target,ribbon,saving) }
                    result -> body.result(title,map)
                    offer -> body.menu(title,map,source,target)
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
            if (mounted==null) {
                wm.addView(view,params)
                if (!ball && !compact && ValueAnimator.areAnimatorsEnabled()) {
                    // Fade the contents only. The window and its protected bounds stay fixed.
                    view.alpha=.86f
                    view.animate().alpha(1f).setDuration(160L).start()
                }
            } else wm.updateViewLayout(view,params)
            window=view
            runningOrb=ball && badge=="比价中"
            current=key
            true
        }.onFailure { hide() }.getOrDefault(false)
    }
}
