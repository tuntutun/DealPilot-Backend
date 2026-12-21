package com.dealpilot.mobile

import android.content.Context
import android.os.SystemClock
import android.graphics.Bitmap
import android.graphics.Color
import android.graphics.PixelFormat
import android.view.Gravity
import android.view.View
import android.view.WindowManager
import kotlinx.coroutines.delay
import java.io.File
import java.util.UUID
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext

/** Local, explicitly tapped A/B measurement. No navigation, remote requests,
 * cart operations or saved image/text. Never part of an ordinary comparison. */
internal object CompareProbe {
    // A temporary flag in the debug build's private cache exposes the button
    // for 10 minutes. The flag alone can never take a screenshot.
    fun enabled(context:Context) = BuildConfig.DEBUG && android.os.Build.VERSION.SDK_INT>=34 &&
        System.currentTimeMillis()-File(context.cacheDir,"compare-probe").lastModified() in 0L..600_000L

    // Allow bounded retries for transient tree and screenshot errors.
    fun timeout(context:Context):Long =
        if (File(context.cacheDir,"compare-probe").readText().trim()=="cart") 40_000L else 18_000L

    private data class Sample(val lines:Set<String>,val elapsed:Long,val engine:String,
                              val panel:Boolean,val inCover:Int,val anchors:Int,val matches:Int,
                              val landing:JdLanding?)

    /** Optional controlled obstruction when the manufacturer's shortcut isn't
     * present. It never receives input. Only these two test reads know its bounds. */
    class Marker(private val view:View) {
        val layer:CompareLayer get() {
            val xy=IntArray(2)
            view.getLocationOnScreen(xy)
            val b=Box(xy[0],xy[1],xy[0]+view.width,xy[1]+view.height)
            if (!view.isAttachedToWindow || b.width<30 || b.height<30) throw CompareHold("测试浮层还未稳定")
            return CompareLayer(view.createAccessibilityNodeInfo()?.windowId ?: -1,4,CoverSource.OTHER,b)
        }
        fun mask(base:CompareMask):CompareMask {
            val mark=layer
            return base.copy(layers=base.layers.filterNot {
                it.id==mark.id && it.type==mark.type && it.source==CoverSource.OWN && it.box==mark.box
            }+mark)
        }
        fun present(bitmap:Bitmap):Boolean {
            val b=layer.box
            if (!Box(0,0,bitmap.width,bitmap.height).contains(b)) throw CompareHold("测试浮层位置已变")
            val pixel=bitmap.getPixel(b.x,b.y)
            return Color.red(pixel)>220 && Color.green(pixel)<35 && Color.blue(pixel)>220
        }
    }

    suspend fun run(phone:PhoneAccessibilityService, site:Store, check:()->Unit):String {
        check()
        if (!enabled(phone)) throw CompareHold("请重新打开对比工具")
        val mode=File(phone.cacheDir,"compare-probe").readText().trim()
        if (mode=="cart") return cart(phone,site,check)
        if (mode!="marker") return pair(phone,site,check,null)
        val p=phone.observeCompare(site)
        check()
        if (p.protected || p.blocked) throw CompareHold("请回到购物页面")
        val wm=phone.getSystemService(WindowManager::class.java)
        val v=View(phone).apply {
            setBackgroundColor(Color.MAGENTA)
            importantForAccessibility=View.IMPORTANT_FOR_ACCESSIBILITY_NO
        }
        val params=WindowManager.LayoutParams(p.width*157/1280,p.height*294/2772,
            WindowManager.LayoutParams.TYPE_ACCESSIBILITY_OVERLAY,
            WindowManager.LayoutParams.FLAG_NOT_FOCUSABLE or WindowManager.LayoutParams.FLAG_NOT_TOUCHABLE,
            PixelFormat.OPAQUE).apply {
                gravity=Gravity.START or Gravity.CENTER_VERTICAL
            }
        wm.addView(v,params)
        try {
            delay(200)
            return pair(phone,site,check,Marker(v))
        } finally { wm.removeViewImmediate(v) }
    }

    /** Run the production read through both row observations, stopping before any
     * navigation. No cart image, OCR text, title, quantity or price goes in this log. */
    private suspend fun cart(phone:PhoneAccessibilityService,site:Store,check:()->Unit):String {
        if (site!=Store.JD && site!=Store.TB) throw CompareHold("请先打开京东或淘宝购物车")
        val id=UUID.randomUUID().toString().replace("-","")
        val file=File(phone.filesDir,"compare-probes/$id.log")
        file.parentFile?.mkdirs()
        fun log(message:String) { file.appendText(System.currentTimeMillis().toString()+" "+message+"\n") }
        val allowed=setOf("cart_tree","cart_wait","cart_timeout","cart_ready","shot","ocr","capture","cart_capture")
        val trace:(String)->Unit={ line -> if (line.substringBefore(' ') in allowed) log(line) }
        val ui=CompareTools(phone,check,{}, { error("read only") }, {},trace)
        log("start task=$id site="+site.code+" version="+BuildConfig.VERSION_NAME+" mode=cart")
        try {
            val entry=ui.readCartEntry(site,trace)
            if (!entry.isCartSurface() || entry.sheet) throw CompareHold("请先打开"+site.title+"购物车","not_cart")
            log("cart_entry window="+entry.window)
            val frame=ui.stableRow(site,null,entry)
            check()
            if (frame.page.identity!=entry.identity || !frame.row.stable(frame.prior))
                throw CompareHold("购物车页面发生变化","row_changed")
            log("complete cart=true stable=true")
            return id.take(10)
        } catch (e:Exception) {
            val code=(e as? CompareHold)?.observation?.substringBefore(' ').orEmpty()
            log("aborted reason="+e.javaClass.simpleName+" code="+code)
            throw e
        } finally { log("end") }
    }

    private suspend fun pair(phone:PhoneAccessibilityService,site:Store,check:()->Unit,marker:Marker?):String {
        val id=UUID.randomUUID().toString().replace("-","")
        val output=File(phone.filesDir,"compare-probes/$id.log")
        output.parentFile?.mkdirs()
        fun log(line:String) { output.appendText(System.currentTimeMillis().toString()+" "+line+"\n") }
        val bridge=(phone.application as MobileApplication).controller.bridge
        val start=phone.observeCompare(site)
        fun mask()=phone.compareMask(site,start.window).let { marker?.mask(it) ?: it }
        val baseline=mask()
        baseline.requireIsolated()
        val interior=Box(0,start.height/12,start.width,start.height*93/100)
        val layers=baseline.layers.filter { it.box.overlaps(interior) }
        log("start task=$id site="+site.code+" version="+BuildConfig.VERSION_NAME+" window="+start.window+" controlled="+(marker!=null))
        layers.forEach { log("cover "+it.diagnostic()) }
        suspend fun stable():ComparePage {
            check()
            val p=phone.observeCompare(site)
            check()
            if (p.blocked || p.protected || start.blocked || start.protected || p.identity!=start.identity ||
                p.selected!=start.selected || p.qty!=start.qty || p.detail!=start.detail ||
                p.sheet!=start.sheet || p.isCartSurface()!=start.isCartSurface() ||
                p.resultsHeader!=start.resultsHeader || mask()!=baseline)
                throw CompareHold("页面变化，未采用这组截图")
            return p
        }
        suspend fun sample(mode:ShotMode):Sample {
            stable()
            val shot=phone.compareImage(site,start.window,check,::log,start,mode,marker)
            try {
                stable()
                val result=withContext(Dispatchers.Default) {
                    val t=SystemClock.elapsedRealtime()
                    val lines=shot.mask.visible(CompareImages.ocr(bridge.imageText(shot.bitmap)))
                    val ms=SystemClock.elapsedRealtime()-t
                    if (lines.any { ComparePage.gate.containsMatchIn(it.text) || ComparePage.limits.containsMatchIn(it.text) })
                        throw CompareHold("当前页面不适合做截图对比")
                    val anchors=start.cells.filter { it.text.length in 3..40 && ComparePage.safeText(it.text) &&
                        interior.contains(it.rect) && it.rect.height in 1..start.height/15 }
                    val matches=anchors.count { a -> lines.any { b ->
                        b.rect.overlaps(a.rect) && b.text.keyText()==a.text.keyText() } }
                    Sample(lines.map { it.text.keyText() }.toSet(),ms,bridge.lastOcrEngine,
                        CartSku.panel(lines+shot.mask.visible(start.cells),start.width,start.height)!=null,
                        lines.count { c -> layers.any { it.box.overlaps(c.rect) } },anchors.size,matches,
                        if (site==Store.JD) JdSearchLanding.classify(start,lines) else null)
                }
                val fresh=stable()
                if (site==Store.JD) {
                    val home=if (result.landing==JdLanding.MAIN && start.find(ReadAction.SEARCH)==null)
                        JdHomeSearch.afterMain(start,start.window) else start
                    val current=if (home.confirmedHome) JdHomeSearch.afterMain(fresh,home.window) else fresh
                    val entry=JdHomeSearch.entry(home) { log("jd_entry blocked=$it") }
                    val bound=entry?.takeIf { home.confirmedHome==current.confirmedHome }
                        ?.let { current.rebind(home,it,ReadAction.SEARCH,"") }
                    val point=bound?.let { JdHomeSearch.point(current,it,baseline.layers.map { l -> l.box }) }
                    log("jd_landing method=$mode decision="+result.landing+" main="+start.jdMainFrame+
                        " navigation="+JdHomeSearch.hasNavigation(start,start.cells)+
                        " truncated="+start.state.optBoolean("truncated")+" entry="+(entry!=null)+
                        " rebound="+(bound!=null)+" safePoint="+(point!=null)+" recovery="+home.confirmedHome)
                }
                log("read method=$mode ms="+result.elapsed+" engine="+result.engine+" distinct="+result.lines.size+
                    " inCover="+result.inCover+" panel="+result.panel+" anchorMatches="+result.matches+"/"+result.anchors)
                return result
            } finally { shot.bitmap.recycle() }
        }
        try {
            val window=sample(ShotMode.WINDOW)
            val display=sample(ShotMode.DISPLAY)
            log("complete common="+window.lines.intersect(display.lines).size+" windowOnly="+
                (window.lines-display.lines).size+" displayOnly="+(display.lines-window.lines).size)
            return id.take(10)
        } catch (error:Exception) {
            log("aborted reason="+error.javaClass.simpleName+" code="+(error as? CompareHold)?.observation.orEmpty())
            throw error
        } finally { log("end") }
    }
}
