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
    private var receiptExpanded=false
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

    private fun glyph(id: Int) = ImageView(context).apply {
        setImageResource(id)
        importantForAccessibility=View.IMPORTANT_FOR_ACCESSIBILITY_NO
    }

    private fun control(id: Int, name: String, primary: Boolean=false, click: ()->Unit) = glyph(id).apply {
        contentDescription=name
        importantForAccessibility=View.IMPORTANT_FOR_ACCESSIBILITY_YES
        setColorFilter(if (primary) deep else mint)
        setPadding(dp(10),dp(10),dp(10),dp(10))
        background=RippleDrawable(android.content.res.ColorStateList.valueOf(ripple),
            bg(if (primary) mint else soft,24),null)
        setOnClickListener { click() }
    }

    private fun foldButton() = ImageView(context).apply {
        setImageResource(R.drawable.ic_dealpilot)
        setColorFilter(mint)
        setPadding(dp(6),dp(6),dp(6),dp(6))
        background=RippleDrawable(android.content.res.ColorStateList.valueOf(ripple),
            bg(faint,11).apply { setStroke(dp(1),0x66B8F8DC) },null)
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

    private fun LinearLayout.menu(title: String, actions: Map<String,String>,
                                  source: Store?, target: Store?) {
        val small=params.width<dp(350) || context.resources.configuration.fontScale>1.12f
        val cmd=if ("begin" in actions) "begin" else "read"
        put(line().apply {
            put(foldButton(),34,34)
            put(line().apply {
                if (source!=null && target!=null) {
                    put(platformLogo(source,LogoState.DONE,true).apply { contentDescription=source.title },19,19)
                    if (!small) put(label(source.title,13f,ink,true),-2,gap=4)
                    put(label("→",14f,dim),-2,gap=6)
                    put(platformLogo(target,LogoState.DONE,true).apply { contentDescription=target.title },19,19,gap=6)
                    if (!small) put(label(target.title,13f,ink,true),-2,gap=4)
                } else put(label("购物车比价",14f,ink,true))
            },0,-2,1f,if (small) 12 else 18)
            put(button(actions.getValue(cmd)+"  →",cmd,mint,deep,14f).apply {
                contentDescription=actions.getValue(cmd)
                isSingleLine=true
                setAutoSizeTextTypeUniformWithConfiguration(11,14,1,android.util.TypedValue.COMPLEX_UNIT_SP)
            },if (small) 98 else 108,48,gap=4)
        })
        // Keep all authorization and recovery text visible, including on small screens.
        title.lines().filter(String::isNotBlank).forEachIndexed { i, text ->
            put(line().apply {
                put(glyph(if (i==0) R.drawable.ic_compare_filter else R.drawable.ic_compare_shield),16,16)
                put(label(text,12.5f,dim),0,-2,1f,7)
            },gap=if (i==0) 8 else 4)
        }
        put(View(context).apply { setBackgroundColor(outline) },h=1,gap=8)
        put(line().apply {
            for ((cmd,icon) in listOf("detail" to R.drawable.ic_compare_layers,
                    "history" to R.drawable.ic_compare_history,"hide" to R.drawable.ic_compare_off,
                    "cancelSetup" to 0)) {
                val value=actions[cmd] ?: continue
                put(button(if (cmd=="detail") "非标品" else value,cmd,transparent,dim,12f).apply {
                    contentDescription=value
                    if (!small && icon!=0) {
                        setCompoundDrawablesRelativeWithIntrinsicBounds(icon,0,0,0)
                        compoundDrawablePadding=dp(4)
                        val margin=dp(if (cmd=="detail") 16 else 10)
                        setPaddingRelative(margin,0,margin,0)
                    }
                    setAutoSizeTextTypeUniformWithConfiguration(10,12,1,android.util.TypedValue.COMPLEX_UNIT_SP)
                    maxLines=1
                },0,42,if (cmd=="hide") 1.2f else 1f)
            }
        })
        actions["probe"]?.let { put(button(it,"probe"),h=40,gap=5) }
    }

    private fun LinearLayout.steps(stage: Int,gap: Int) {
        if (stage !in 0..4) return
        val bar=line()
        repeat(5) { i ->
            bar.put(View(context).apply { background=bg(if(i<=stage) mint else track,2) },
                0,3,1f,if (i==0) 0 else 4)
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
    private var ribbonKey: String?=null

    private fun updateRibbon(title:String, site:Store) {
        ribbonTitle?.apply {
            text=title.substringBefore('\n')
            contentDescription=site.title+"，"+title+"，点按展开"
        }
    }

    private fun LinearLayout.runner(title:String, actions:Map<String,String>, stage:Int,
                                    source:Store, target:Store, ribbon:CompareRibbon) {
        val current=if(ribbon.onTarget) target else source
        put(line().apply {
            put(foldButton(),34,34)
            put(column().apply {
                put(line().apply {
                    put(label("",14f,ink,true).apply {
                        isSingleLine=true
                        ellipsize=TextUtils.TruncateAt.END
                        ribbonTitle=this
                    },0,21,1f)
                    put(glyph(R.drawable.ic_compare_down),14,14)
                })
                put(line().apply {
                    put(platformLogo(source,ribbon.source,mini=true),18,18)
                    put(platformLogo(target,ribbon.target,mini=true),18,18,gap=4)
                    val summary=ribbon.sourceCents?.let { source.title+" "+receiptMoney(it) }
                        ?: current.title+" · 第"+(stage+1)+"步"
                    put(label(summary,12f,dim).apply {
                        isSingleLine=true
                        ellipsize=TextUtils.TruncateAt.END
                    },0,-2,1f,6)
                },h=21)
                setOnClickListener { act("expand") }
            },0,-2,1f,9)
            actions["pause"]?.let {
                put(control(R.drawable.ic_compare_pause,it,true) { act("pause") },40,40,gap=7)
            }
            actions["stop"]?.let {
                put(control(R.drawable.ic_compare_stop,it) { act("stop") },40,40,gap=7)
            }
        })
        updateRibbon(title,current)
        steps(stage,7)
    }

    private fun LinearLayout.progress(title: String, actions: Map<String,String>, stage: Int, refresh: ()->Unit) {
        val paused="confirm" in actions || "resume" in actions || "assist" in actions
        val lines=title.lines()
        put(label(lines.first(),15f,if(paused) mint else ink,true),gap=2)
        for (msg in lines.drop(1).filter { it.isNotBlank() }) {
            put(label(msg,12.5f,if ("已核 ¥" in msg) mint else dim),gap=5)
        }
        steps(stage,10)
        if (!paused && stage in 0..4) {
            listOf("读取原商品","搜索候选","核对规格","核对加购与勾选","核实购物车合计").forEachIndexed { i,text ->
                put(line().apply {
                    put(label((i+1).toString(),11f,if (stage==i) deep else dim,true).apply {
                        background=bg(if (stage==i) mint else soft,10)
                        gravity=Gravity.CENTER
                    },20,20)
                    put(label(text,13f,if (stage==i) mint else dim,i==stage),0,-2,1f,8)
                    if (i==stage) put(label("进行中",12f,mint),-2)
                },gap=7)
            }
        }
        actions["allowAdd"]?.let { put(button(it,"allowAdd",soft,mint),h=44,gap=10) }
        val primary=listOf("confirm","assist","resume","pause").firstOrNull { it in actions }
        val extras=actions.filterKeys { it!=primary && it!="stop" && it!="compact" && it!="allowAdd" }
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

    private fun LinearLayout.priceCell(row: ReceiptPrice, lower: Boolean, variants: Boolean) {
        val small=params.width<dp(350)
        val verified=row.quote!=null
        put(column().apply {
            gravity=Gravity.CENTER_VERTICAL
            val side=dp(if (small) 5 else 8)
            setPadding(side,0,side,0)
            put(line().apply {
                put(platformLogo(row.store,if (verified) LogoState.DONE else LogoState.WAITING,true),19,19)
                if (!small || row.amount.length<=7) {
                    put(label(row.store.title,if (small) 11f else 12f,ink,true),-2,gap=4)
                }
                put(label(row.amount,18f,when { lower -> mint; verified -> ink; else -> dim },true).apply {
                    gravity=Gravity.END or Gravity.CENTER_VERTICAL
                    maxLines=1
                    setAutoSizeTextTypeUniformWithConfiguration(10,18,1,android.util.TypedValue.COMPLEX_UNIT_SP)
                },0,30,1f,3)
                if (verified) put(label("›",16f,dim),-2,gap=4)
            })
            if (variants) row.quote?.target?.let { sku ->
                put(label((listOf(sku.item)+sku.specs).joinToString(" "),11f,dim).apply {
                    isSingleLine=true
                    ellipsize=TextUtils.TruncateAt.END
                    gravity=Gravity.CENTER
                },h=18)
            }
            if (verified) {
                contentDescription=row.store.title+"购物车合计 "+row.amount+"，打开购物车"
                setOnClickListener { act(row.command) }
            }
        },0,if (variants) 60 else 48,1f)
    }

    private fun LinearLayout.finished(receipt:CompareReceipt, toggle:()->Unit) {
        val small=params.width<dp(350) || context.resources.configuration.fontScale>1.12f
        val saving=receipt.saving
        val more=receiptExpanded
        val summary=label(receipt.item,12f,dim).apply {
            maxLines=if (more) Int.MAX_VALUE else 1
            ellipsize=TextUtils.TruncateAt.END
        }
        put(line().apply {
            put(foldButton(),35,35)
            put(column().apply {
                put(label(receipt.headline,17f,ink,true).apply {
                    if (saving!=null) {
                        val rich=android.text.SpannableString(receipt.headline)
                        val start=rich.length-saving.amount.length
                        rich.setSpan(android.text.style.ForegroundColorSpan(mint),start,rich.length,0)
                        rich.setSpan(android.text.style.RelativeSizeSpan(1.18f),start,rich.length,0)
                        text=rich
                    }
                    maxLines=1
                    setAutoSizeTextTypeUniformWithConfiguration(11,17,1,android.util.TypedValue.COMPLEX_UNIT_SP)
                },h=25)
                if (!small && receipt.item.isNotBlank()) put(summary,gap=2)
                setOnClickListener { toggle() }
            },0,-2,1f,9)
            val action=if (more) "收起" else "展开"
            if (small || params.width<dp(365)) {
                put(control(R.drawable.ic_compare_down,action+"比价结果",click=toggle).apply {
                    rotation=if (more) 180f else 0f
                },36,36,gap=4)
            } else {
                put(button(action+if (more) " ︿" else " ﹀","",soft,mint,12f).apply {
                    setOnClickListener { toggle() }
                },58,36,gap=5)
            }
        })
        if (small && receipt.item.isNotBlank()) put(summary,gap=5)
        put(line().apply {
            background=bg(faint,14).apply { setStroke(maxOf(1,dp(1)),outline) }
            for ((index,row) in receipt.prices.withIndex()) {
                if (index>0) put(View(context).apply { setBackgroundColor(outline) },1,24)
                priceCell(row,row.store==saving?.store,receipt.showVariants)
            }
        },gap=9)
        if (more) receipt.details.forEachIndexed { i,text ->
            put(line().apply {
                put(glyph(if (i==0) R.drawable.ic_compare_shield else R.drawable.ic_compare_history),16,16)
                put(label(text,12f,dim),0,-2,1f,7)
            },gap=if (i==0) 9 else 5)
        }
        put(line().apply {
            put(button("核价明细","history",soft,mint),0,48,1f)
            val cta=if (saving!=null) button("去"+saving.store.title+"购物车  ↗",
                receipt.prices.first().command,mint,deep) else button("再比一单  ↻","adjust",mint,deep)
            put(cta.apply {
                maxLines=1
                setAutoSizeTextTypeUniformWithConfiguration(11,14,1,android.util.TypedValue.COMPLEX_UNIT_SP)
            },0,48,1.4f,10)
        },gap=10)
    }

    fun show(title: String, actions: List<Pair<String,String>> = emptyList(), badge: String="比价",
             stage: Int=-1, source:Store?=null, target:Store?=null, ribbon:CompareRibbon?=null,
             receipt:CompareReceipt?=null): Boolean {
        val (width,height)=room()
        val allowed=Settings.canDrawOverlays(context)
        val map=actions.toMap()
        val ball=title.isEmpty() && actions.isEmpty()
        val compact="expand" in map
        val progress=!ball && !compact && "stop" in map && ("confirm" in map || "pause" in map || "resume" in map || "assist" in map)
        val result=receipt!=null && "adjust" in map
        if (!progress) more=false
        if (!result) receiptExpanded=false
        val offer="read" in map || "begin" in map
        val layoutKey="$actions/$width/$height/$allowed/$badge/$stage/$more/$source/$target/$ribbon/$receipt/$receiptExpanded"
        val key=if (ball) "orb/$badge/$width/$height/$allowed" else "$title/$layoutKey"
        if (allowed && window?.isAttachedToWindow==true) {
            if (current==key) { afterTouch=null; return true }
            if (touching()) {
                // Preserve the drag handle until release, then paint the newest state.
                afterTouch={ show(title,actions,badge,stage,source,target,ribbon,receipt) }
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
            val side=if (width<dp(355)) 10 else 13
            background=jade(if (compact) 18 else 22)
            val top=when { compact -> 9; result || offer -> 11; else -> 6 }
            setPadding(dp(side),dp(top),dp(side),dp(when { compact -> 9; offer -> 4; else -> 12 }))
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
            } else if (!offer && !result) put(heading(name,"compact" in map))
            if (!compact) {
                val body=column()
                val refresh={ show(title,actions,badge,stage,source,target,ribbon,receipt); Unit }
                when {
                    progress -> body.progress(title,map,stage,refresh)
                    result -> body.finished(requireNotNull(receipt)) {
                        receiptExpanded=!receiptExpanded
                        refresh()
                    }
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
