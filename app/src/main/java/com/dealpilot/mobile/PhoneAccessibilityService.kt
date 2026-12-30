package com.dealpilot.mobile

import android.accessibilityservice.AccessibilityService
import android.accessibilityservice.GestureDescription
import android.app.KeyguardManager
import android.content.Intent
import android.graphics.Bitmap
import android.graphics.Path
import android.graphics.Rect
import android.graphics.Region
import android.graphics.RegionIterator
import android.os.Bundle
import android.os.Handler
import android.os.Looper
import android.os.PowerManager
import android.view.Display
import android.view.WindowManager
import android.view.accessibility.AccessibilityEvent
import android.view.accessibility.AccessibilityNodeInfo
import android.view.accessibility.AccessibilityWindowInfo
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.TimeoutCancellationException
import kotlinx.coroutines.currentCoroutineContext
import kotlinx.coroutines.ensureActive
import kotlinx.coroutines.withContext
import kotlinx.coroutines.delay
import kotlinx.coroutines.suspendCancellableCoroutine
import kotlinx.coroutines.withTimeout
import kotlinx.coroutines.withTimeoutOrNull
import org.json.JSONArray
import org.json.JSONObject
import java.io.File
import java.security.MessageDigest
import java.util.UUID
import kotlin.coroutines.resume
import kotlin.coroutines.resumeWithException

/** Reuse only the root already read for this read-only search snapshot. */
internal fun snapshotWindowPackage(windowId: Int, currentWindowId: Int?, searchObservation: Boolean,
                                   current: () -> String?, fresh: () -> String?): String? =
    if (searchObservation && currentWindowId == windowId) current() else fresh()

class PhoneAccessibilityService : AccessibilityService() {
    companion object {
        /** Keep the progress card hidden this long after the last capture or gesture. */
        const val OVERLAY_RESTORE_DELAY_MS = 1200L
        @Volatile private var reference = java.lang.ref.WeakReference<PhoneAccessibilityService>(null)
        val instance: PhoneAccessibilityService? get() = reference.get()
    }
    private val handler = Handler(Looper.getMainLooper())
    internal var comparison: FloatingCompare? = null
    private var compareFrame = 0L
    private val jdWindows = JdMainWindow()
    internal val compareSafety = ComparePlatformSafety()
    internal fun compareReady() = screenReady() && instance === this
    internal fun compareStore(): Store? {
        if (!compareReady()) return null
        val pkg = applicationRoot()?.packageName?.toString()
        return Store.entries.firstOrNull { it.pkg == pkg }
    }

    internal fun compareForegroundWindow(site:Store,window:Int):Boolean {
        if (window<0 || !compareReady()) return false
        val root=applicationRoot() ?: return false
        return root.windowId==window && root.packageName?.toString()==site.pkg
    }

    internal fun compareLaunching(run:CompareRun,eventPackage:String):Boolean {
        if (run.step!=CompareStep.OPEN || !run.searchState.awaitingForeground || !compareReady()) return false
        return run.searchState.transientLaunch(eventPackage,applicationRoot()?.packageName?.toString(),
            packageName,run.source,run.target)
    }

    // Launch polling only. Observe the current owner without fetching its feed.
    // The normal page and action paths still rebind and validate the full tree.
    internal fun launchForeground(site:Store, probe:LaunchForeground):Boolean {
        fun current():AccessibilityWindowInfo? {
            if (!compareReady()) return null
            val stack=windows
            val selected=ForegroundWindowPolicy.select(stack.map {
                ObservedWindow(it.id,it.type==AccessibilityWindowInfo.TYPE_APPLICATION,it.isFocused,it.isActive,it.layer)
            }) ?: return null
            return stack.singleOrNull { it.id==selected }?.takeIf {
                it.displayId==Display.DEFAULT_DISPLAY && (it.isFocused || it.isActive)
            }
        }
        return probe.sample(site,::current,{ it.id }) { app ->
            val root=if (android.os.Build.VERSION.SDK_INT>=33) app.getRoot(0) else app.root
            root?.let { it.windowId to it.packageName?.toString() }
        }
    }

    // Read-only observations traverse the remote node tree off the overlay thread.
    // Mutable snapshot state and action verification stay on the service thread.
    internal suspend fun observeCompare(site: Store, cartPhase:String?=null,
                                         trace:(String)->Unit={}, superseded:(()->Boolean)?=null): ComparePage {
        val read=if (cartPhase!=null) CartTreeRead(cartPhase,android.os.Build.VERSION.SDK_INT,superseded) else null
        val (root,list)=try {
            withContext(Dispatchers.IO) { compareTree(site,read) }
        } finally {
            if (read!=null) trace(read.summary())
        }
        return compareSnapshot(site,root,list)
    }

    internal fun comparePage(site: Store): CompareLive {
        val (root,list)=compareTree(site)
        val page=compareSnapshot(site,root,list)
        return CompareLive(page,list.associate { it.json.getString("ref") to it.live })
    }

    private fun compareSnapshot(site: Store, root: AccessibilityNodeInfo, list: List<Node>): ComparePage {
        compareSafety.check(site)
        val state=snapshot(shops,root,list)
        CompareForeground.snapshot(site,root.windowId,state)
        if (!compareReady()) throw CompareHold("请解锁手机后继续")
        val fresh=applicationRoot()
        CompareForeground.verify(site,root.windowId,fresh?.windowId,fresh?.packageName?.toString())
        val page=ComparePage(state,++compareFrame,jdWindows.matches(site,root.windowId))
        // A visually verified cart WebView may still expose no native header.
        // Allow a fresh inspection only. CompareTools checks the live pixels again.
        if (comparison?.cartInspection(site,page)==true)
            state.put("cartHeaderCandidate",true).put("cartVisualCandidate",true)
        return page
    }

    private fun compareTree(site: Store, cartRead:CartTreeRead?=null): Pair<AccessibilityNodeInfo,List<Node>> {
        if (!compareReady()) throw CompareHold("请解锁手机后继续")
        compareSafety.check(site)
        if (android.os.Build.VERSION.SDK_INT >= 33) clearCache()
        val windows=windows
        val root=applicationRoot(windows) ?: CompareForeground.switching()
        CompareForeground.verify(site,null,root.windowId,root.packageName?.toString())
        val app=windows.singleOrNull { it.id==root.windowId } ?: CompareForeground.switching()
        if (app.displayId!=Display.DEFAULT_DISPLAY) throw CompareHold("请回到手机主屏")
        for (w in windows) if (w.type==AccessibilityWindowInfo.TYPE_APPLICATION && w.id!=app.id)
            CompareForeground.otherApp(site,w.root?.packageName?.toString())
        if (!root.refresh()) CompareForeground.switching()
        CompareForeground.verify(site,app.id,root.windowId,root.packageName?.toString())
        val list=try {
            nodes(root,deadline=android.os.SystemClock.elapsedRealtime()+CartTreeRead.STANDARD_MS,cartRead=cartRead)
        } catch (e:CompareHold) {
            // A timed-out traversal never supplies nodes or action authority.
            if (site!=Store.JD || cartRead!=null || e.observation!="tree_timeout") throw e
            throw CompareHold(e.hint,e.observation,observedWindow=app.id)
        }
        if (list.any { it.live.isPassword }) throw CompareHold("请先完成登录或验证")
        for (n in list) if (n.live.isEditable) {
            n.json.put("hintShown",n.live.isShowingHintText)
                .put("imeEnter",n.live.isFocused && n.live.actionList.any {
                    it.id==AccessibilityNodeInfo.AccessibilityAction.ACTION_IME_ENTER.id })
        }
        return root to list
    }

    internal fun compareCovered(state: JSONObject, box: Box) = pointCovered(state,box.x,box.y)

    /** Re-query at dispatch. Never let masked pixels make an unsafe tap permissible. */
    internal fun compareMask(site: Store, window: Int): CompareMask {
        compareSafety.check(site)
        if (!compareReady()) throw CompareHold("请解锁手机后继续")
        val stack=windows
        val app=applicationRoot(stack)
        CompareForeground.verify(site,window,app?.windowId,app?.packageName?.toString())
        val pinned=comparison?.pinnedRibbon()
        val active=stack.singleOrNull { it.id==window } ?: CompareForeground.switching()
        if (active.displayId!=Display.DEFAULT_DISPLAY) throw CompareHold("请回到手机主屏")
        val pane=Rect().also { active.getBoundsInScreen(it) }
        if (pane.isEmpty) CompareForeground.switching()
        val layers=mutableListOf<CompareLayer>()
        for (w in stack) {
            if (w.id==window || w.displayId!=active.displayId) continue
            val owner=w.root?.packageName?.toString()
            if (w.type==AccessibilityWindowInfo.TYPE_APPLICATION) CompareForeground.otherApp(site,owner)
            if (w.layer<=active.layer && w.type!=AccessibilityWindowInfo.TYPE_INPUT_METHOD) continue
            val source=when {
                w.type==AccessibilityWindowInfo.TYPE_INPUT_METHOD -> CoverSource.KEYBOARD
                CompareWindow.wasOurs(w.id) || owner==packageName ||
                    owner==null && pinned?.id==w.id -> CoverSource.OWN
                w.type==AccessibilityWindowInfo.TYPE_SYSTEM && (owner==null || owner=="android" ||
                    owner=="com.android.systemui") -> CoverSource.SYSTEM
                else -> CoverSource.OTHER
            }
            // An accessibility menu can own a full-display surface with only a narrow active region.
            val region=Region().also { w.getRegionInScreen(it) }
            val bounds=Rect().also { w.getBoundsInScreen(it) }
            if (region.isEmpty && bounds.isEmpty) throw CompareHold("无法确认上层窗口的范围，请稍后继续")
            val iterator=RegionIterator(region)
            val part=Rect()
            val pieces=mutableListOf<Rect>()
            while (pieces.size<=32 && iterator.next(part)) pieces+=Rect(part)
            val areas=when {
                pieces.isEmpty() -> listOf(bounds)
                pieces.size>32 -> listOf(region.bounds)
                else -> pieces
            }
            for (r in areas) {
                if (!r.intersect(pane)) continue
                layers+=CompareLayer(w.id,w.type,source,Box(r.left,r.top,r.right,r.bottom),
                    sameApp=source==CoverSource.OTHER && owner==site.pkg)
            }
        }
        return CompareMask(Box(pane.left,pane.top,pane.right,pane.bottom),layers)
    }

    internal fun compareWindowReadMask(site: Store, window: Int) =
        compareMask(site,window).excludingRibbon(comparison?.pinnedRibbon())

    internal fun compareTarget(site: Store, window: Int, box: Box, field: String, action:ReadAction?=null) {
        val mask=compareMask(site,window).excludingRibbon(comparison?.pinnedRibbon(),box)
        if (!mask.pane.contains(box)) throw CompareHold("请让${field}完整显示")
        mask.requireIsolated()
        if (site==Store.JD && action==ReadAction.DETAIL) mask.requireJdCard(box,field)
        else if (site==Store.TB && (action==ReadAction.HOME || action==ReadAction.CART &&
                box.top>mask.pane.bottom-mask.pane.height/5 && box.height<=mask.pane.height/8))
            mask.requireTaobaoTab(box,field)
        else mask.requireVisible(box,field)
    }

    // The final cart-control rechecks used a full-display image even when the
    // preceding observation was window-scoped. Keep the same fallback on old devices.
    private suspend fun cartControlShot(site: Store, current: ComparePage, guard: () -> Unit,
                                        beforeDisplay: suspend () -> Unit): CompareShot {
        val pinned = comparison?.pinnedRibbon() != null && android.os.Build.VERSION.SDK_INT >= 34
        return compareImage(site,current.window,guard,page=if (pinned) current else null,
            cartRead=pinned,beforeDisplay=beforeDisplay)
    }

    /** The coordinate comes only from two independent local cart observations. No model coordinates. */
    internal suspend fun openCartSpec(site: Store, prior: ComparePage, current: ComparePage,
                                      row: SkuRow, guard: () -> Unit, onDispatch: () -> Unit,
                                      beforeDisplay: suspend () -> Unit): Boolean {
        if (row.summaryOnly) return false
        val arrow=row.arrow
        fun allowed(p: ComparePage) = p.pkg==site.pkg && p.identity==prior.identity && !p.blocked && !p.protected &&
            (p.cart || p.headedCart || p.state.optBoolean("cartHeaderCandidate")) && !p.sheet &&
            p.state.optBoolean("screenReady") && !compareCovered(p.state,arrow) && row.crop.contains(arrow) &&
            arrow.x in p.width*32/100..p.width*95/100 && arrow.y in p.height/8..p.height*85/100 &&
            p.cells.none { c -> c.rect.overlaps(arrow) && (c.checked!=null ||
                Regex("领券|优惠|明细|结算|支付|下单|删除|移除|全选|加购|购买|增加数量|减少数量|确认|保存|^[+＋−-]$").containsMatchIn(c.label)) }
        if (!allowed(current)) return false
        val shot=cartControlShot(site,current,guard,beforeDisplay)
        val image=shot.bitmap
        try {
            shot.mask.requireVisible(arrow,"灰色规格箭头")
            if (image.width!=prior.width || image.height!=prior.height) return false
            val test=Box(arrow.left-prior.width/30,arrow.top-prior.height/180,arrow.right,arrow.bottom+prior.height/180)
            val check=CartSpecArrow.find(prior.width,prior.height,test,image::getPixel) ?: return false
            if (check!=arrow) return false
        } finally { image.recycle() }
        val last=observeCompare(site,"spec_check")
        guard()
        if (!allowed(last) || current.selected!=last.selected || current.qty!=last.qty) return false
        compareTarget(site,last.window,arrow,"灰色规格箭头")
        return dispatchCompareMark(arrow,guard,onDispatch)
    }

    /** Open only a cart row's title. Verification may read another frame, never send a second tap. */
    internal suspend fun openCartTitle(site: Store, prior: ComparePage, current: ComparePage,
                                       previous: SkuRow, row: SkuRow, guard: () -> Unit,
                                       onDispatch: () -> Unit, beforeDisplay: suspend () -> Unit): Boolean {
        guard()
        val title=CartTitleGuard.target(site,prior,current,previous,row) ?: return false
        compareTarget(site,current.window,title,"购物车商品名称")
        if (compareCovered(current.state,title)) return false
        val shot=cartControlShot(site,current,guard,beforeDisplay)
        val fresh=try {
            shot.mask.requireVisible(title,"购物车商品名称")
            shot.mask.row(row,current.width,current.height)
            withContext(Dispatchers.Default) {
                val bridge=(application as MobileApplication).controller.bridge
                CartTitleGuard.recheck(site,current,shot,bridge::imageText)
            }
        } finally { shot.bitmap.recycle() } ?: return false
        guard()
        val last=observeCompare(site,"title_check")
        guard()
        val bound=CartTitleGuard.target(site,current,last,row,fresh) ?: return false
        if (!bound.contains(Box(title.x,title.y,title.x+1,title.y+1)) || compareCovered(last.state,title)) return false
        val mask=compareMask(site,last.window)
        mask.excludingRibbon(comparison?.pinnedRibbon(),bound).requireIsolated()
        if (!mask.pane.contains(title) || !mask.pane.contains(bound)) return false
        mask.row(fresh,last.width,last.height)
        mask.requireVisible(title,"购物车商品名称")
        mask.requireVisible(bound,"购物车商品名称")
        return dispatchCompareMark(title,guard,onDispatch)
    }

    internal suspend fun checkCompareRow(site: Store, p: ComparePage, mark: CartMark, guard: ()->Unit,
                                         beforeDisplay: suspend () -> Unit, onDispatch: () -> Unit): Boolean {
        val box=mark.box
        val row=mark.row
        fun safe(page: ComparePage) = page.pkg==site.pkg && page.identity==p.identity && !page.sheet &&
            !page.blocked && !page.protected && page.state.optBoolean("screenReady") &&
            (page.cart || page.headedCart || page.state.optBoolean("cartHeaderCandidate")) &&
            !mark.checked && !compareCovered(page.state,box) && box.x in 1..page.width*14/100 &&
            box.y in row.crop.top..row.crop.bottom+page.height/24 && box.y in page.height/8..page.height*82/100 &&
            page.cells.none { it.rect.overlaps(box) && (it.checked==true ||
                Regex("店铺|全选|全店|领券|结算|支付|下单|删除|移除|数量|购买|确认|保存").containsMatchIn(it.label)) }
        if (!safe(p)) return false
        val shot=cartControlShot(site,p,guard,beforeDisplay)
        val image=shot.bitmap
        try {
            shot.mask.requireVisible(box,"商品勾选框")
            shot.mask.requireVisible(row.arrow,"灰色规格箭头")
            if (image.width!=p.width || image.height!=p.height) return false
            val stride=p.width*15/100
            val top=p.height/10
            val pixels=IntArray(stride*(p.height*75/100))
            image.getPixels(pixels,0,stride,0,top,stride,p.height*75/100)
            val rings=CompareCartChecks.detect(p.width,p.height,pixels,stride,top)
            if (rings.any { it.checked==true } || rings.singleOrNull { it.checked==false &&
                    it.x in box.left..box.right && it.y in box.top..box.bottom &&
                    kotlin.math.abs(box.x-it.x)<p.width/80 && kotlin.math.abs(box.y-it.y)<p.width/80 }==null) return false
            if (mark.focus!=null) {
                if (!row.summaryOnly || mark.focus.window!=p.window || mark.focus.site!=site ||
                    row.titleBox==null || mark.visualStamp==null) return false
                shot.mask.row(row,p.width,p.height)
                if (mark.focus.stamp(row,image::getPixel)!=mark.visualStamp) return false
            } else {
                val a=row.arrow
                val region=Box(a.left-p.width/30,a.top-p.height/180,a.right,a.bottom+p.height/180)
                if (CartSpecArrow.find(p.width,p.height,region,image::getPixel)!=a) return false
            }
        } finally { image.recycle() }
        val last=comparePage(site).page
        if (!safe(last) || last.selected!=p.selected) return false
        compareTarget(site,last.window,box,"商品勾选框")
        return dispatchCompareMark(box,guard,onDispatch)
    }

    /** Once Android accepts a search tap, observe the next page even if its callback is cancelled. */
    internal suspend fun tapSearchPoint(point: Box, guard: ()->Unit, onDispatch: ()->Unit): Boolean {
        require(point.width==1 && point.height==1)
        var accepted=false
        dispatchCompareMark(point,guard) {
            accepted=true
            onDispatch()
        }
        return accepted
    }

    internal suspend fun scrollPicker(track:Box,forward:Boolean,guard:()->Unit,onDispatch:()->Unit):Boolean {
        require(track.width==2 && track.height>0)
        guard()
        val path=Path().apply {
            moveTo(track.x.toFloat(),(if (forward) track.bottom else track.top).toFloat())
            lineTo(track.x.toFloat(),(if (forward) track.top else track.bottom).toFloat())
        }
        return withTimeout(2000) { suspendCancellableCoroutine { continuation ->
            val gesture=GestureDescription.Builder().addStroke(GestureDescription.StrokeDescription(path,0,450)).build()
            val sent=dispatchGesture(gesture,object: GestureResultCallback() {
                override fun onCompleted(gestureDescription:GestureDescription?) {
                    if (continuation.isActive) continuation.resume(true)
                }
                override fun onCancelled(gestureDescription:GestureDescription?) {
                    if (continuation.isActive) continuation.resume(false)
                }
            },null)
            if (sent) onDispatch() else if (continuation.isActive) continuation.resume(false)
        } }
    }

    private suspend fun dispatchCompareMark(arrow: Box, guard: ()->Unit, onDispatch: ()->Unit): Boolean {
        guard()
        val path=Path().apply { moveTo(arrow.x.toFloat(),arrow.y.toFloat()) }
        return withTimeout(2000) { suspendCancellableCoroutine { continuation ->
            val gesture=GestureDescription.Builder().addStroke(GestureDescription.StrokeDescription(path,0,82)).build()
            val sent=dispatchGesture(gesture,object : GestureResultCallback() {
                override fun onCompleted(gestureDescription: GestureDescription?) {
                    if (continuation.isActive) continuation.resume(true)
                }
                override fun onCancelled(gestureDescription: GestureDescription?) {
                    if (continuation.isActive) continuation.resume(false)
                }
            },null)
            // Screenshot and tree verification can outlast the expected-click timeout.
            // Register only after Android accepts this gesture on the service thread.
            if (sent) onDispatch() else if (continuation.isActive) continuation.resume(false)
        } }
    }

    // Only for a timed-out JD landing read. No partial tree, no display capture.
    // Require the very same active main window before and after local OCR.
    internal fun jdLandingDisplay(window:Int):Box {
        compareSafety.check(Store.JD)
        if (!compareReady() || !jdWindows.matches(Store.JD,window)) CompareForeground.switching()
        val stack=windows
        val active=stack.singleOrNull { it.id==window && it.displayId==Display.DEFAULT_DISPLAY &&
            it.type==AccessibilityWindowInfo.TYPE_APPLICATION && (it.isFocused || it.isActive) }
            ?: CompareForeground.switching()
        if (stack.any { it.type==AccessibilityWindowInfo.TYPE_INPUT_METHOD ||
                it.type==AccessibilityWindowInfo.TYPE_APPLICATION && it.id!=window }) CompareForeground.switching()
        val root=if (android.os.Build.VERSION.SDK_INT>=33) active.getRoot(0) else active.root
        CompareForeground.verify(Store.JD,window,root?.windowId,root?.packageName?.toString())
        if (root==null || root.isPassword || root.isEditable) CompareForeground.switching()
        val metrics=android.util.DisplayMetrics()
        (getSystemService(DISPLAY_SERVICE) as android.hardware.display.DisplayManager)
            .getDisplay(Display.DEFAULT_DISPLAY).getRealMetrics(metrics)
        return Box(0,0,metrics.widthPixels,metrics.heightPixels)
    }

    /** An unrelated scroll is only eligible while the same JD main window
     * owns focus and the system shortcut is still a separate layer. */
    internal fun jdOverlayMask(main:Int,layer:Int):CompareMask? = runCatching {
        if (!jdWindows.matches(Store.JD,main)) return null
        val stack=windows
        val app=stack.singleOrNull { it.type==AccessibilityWindowInfo.TYPE_APPLICATION } ?: return null
        if (app.id!=main || !app.isFocused || app.displayId!=Display.DEFAULT_DISPLAY ||
            stack.any { it.type==AccessibilityWindowInfo.TYPE_INPUT_METHOD } ||
            stack.none { it.id==layer && it.type==AccessibilityWindowInfo.TYPE_SYSTEM &&
                it.displayId==app.displayId && it.layer>app.layer && !it.isFocused }) return null
        compareMask(Store.JD,main)
    }.getOrNull()

    internal suspend fun compareImage(site: Store, window: Int, guard: () -> Unit,
                                      trace: (String) -> Unit = { android.util.Log.d("DPCompare",it) },
                                      page: ComparePage?=null, mode:ShotMode=ShotMode.AUTO,
                                      marker:CompareProbe.Marker?=null, buffers:WindowBufferPolicy?=null,
                                      cartRead:Boolean=false, jdLanding:Box?=null,
                                      beforeDisplay:suspend ()->Unit={}): CompareShot =
        captureWithRetry(trace) { attempt ->
            val requested=when {
                jdLanding!=null -> {
                    require(site==Store.JD && mode==ShotMode.WINDOW && page==null && !cartRead)
                    ShotMode.WINDOW
                }
                page==null -> ShotMode.DISPLAY
                mode!=ShotMode.AUTO || buffers==null || !buffers.hasMismatch || android.os.Build.VERSION.SDK_INT<34 -> mode
                else -> buffers.mode(site,window,compareMask(site,window).pane,Box(0,0,page.width,page.height))
                    .also { if (it==ShotMode.DISPLAY) trace("shot reuse=display reason=window_size window=$window") }
            }
            chooseCompareShot(requested,
                android.os.Build.VERSION.SDK_INT,trace) { chosen ->
                val byWindow=chosen==ShotMode.WINDOW
                if (!byWindow) beforeDisplay()
                val wait=350-(android.os.SystemClock.elapsedRealtime()-lastScreenshotAt)
                if (wait>0) delay(wait)
                guard()
                if (jdLanding!=null) {
                    if (jdLandingDisplay(window)!=jdLanding) CompareForeground.switching()
                } else if (attempt>1 || chosen==ShotMode.DISPLAY && page!=null && android.os.Build.VERSION.SDK_INT>=34) {
                    val fresh=observeCompare(site,if (cartRead) "shot_retry" else null,trace)
                    guard()
                    if (fresh.blocked) throw CompareExit(site.title+"今天限制访问，已停止")
                    if (fresh.protected) throw CompareHold("请先完成登录或验证")
                    if (fresh.window!=window || page!=null && page.identity!=fresh.identity) CompareForeground.switching()
                }
                fun mask()=if (byWindow && marker==null) compareWindowReadMask(site,window)
                    else compareMask(site,window).let { marker?.mask(it) ?: it }
                val before=mask()
                before.requireIsolated()
                val start=android.os.SystemClock.elapsedRealtime()
                var image=try {
                    screenshotOnce(mutable=true,windowId=if (byWindow) window else null)
                } catch (e:ScreenshotFailure) {
                    throw CompareCaptureFailure(CompareCaptureFault.fromCode(e.code))
                } catch (_:SecurityException) {
                    throw CompareCaptureFailure(CompareCaptureFault.ACCESS)
                } catch (_:TimeoutCancellationException) {
                    currentCoroutineContext().ensureActive()
                    throw CompareCaptureFailure(CompareCaptureFault.TIMEOUT)
                } finally {
                    lastScreenshotAt=android.os.SystemClock.elapsedRealtime()
                }
                try {
                    guard()
                    val after=mask()
                    if (before.pane!=after.pane) CompareForeground.switching()
                    val physical=before.union(after)
                    physical.requireIsolated()
                    if (!before.stableForShot(after,byWindow && site==Store.JD && marker==null))
                        throw CompareHold("上层窗口正在移动，正在重新观察","window_moving")
                    val ms=android.os.SystemClock.elapsedRealtime()-start
                    trace("shot method=$chosen window=$window size="+image.width+"x"+image.height+
                        " layers="+physical.layers.size+" ms=$ms")
                    physical.layers.filter { it.box.top>0 && it.box.bottom<physical.pane.bottom }
                        .take(4).forEach { trace("layer "+it.diagnostic()) }
                    val mask=if (byWindow) {
                        val display=jdLanding ?: requireNotNull(page).let { Box(0,0,it.width,it.height) }
                        if (cartRead && image.width>physical.pane.width) {
                            val rawWidth=image.width
                            val started=android.os.SystemClock.elapsedRealtime()
                            image=CompareImages.trimCartWindow(image,site,physical.pane,display)
                            trace("shot cart_padding="+(rawWidth-image.width)/2+" ms="+
                                (android.os.SystemClock.elapsedRealtime()-started))
                        }
                        buffers?.observed(site,window,physical.pane,display,image.width,image.height)
                        image=CompareImages.placeWindow(image,physical.pane,display)
                        physical.forWindowRead()
                    } else physical
                    if (marker!=null) trace("marker method=$chosen present="+marker.present(image))
                    CompareImages.isolate(image,mask).copy(mode=chosen).also {
                        if (byWindow && !cartRead && marker==null && jdWindows.matches(site,window))
                            comparison?.jdSearchShot(window,physical)
                    }
                } catch (error:Throwable) {
                    image.recycle()
                    throw error
                }
            }
        }

    private val epoch = UUID.randomUUID().toString()
    private var revision = 0L
    private var lastEvent = 0L
    private val taskOverlay by lazy {
        TaskProgressOverlay(this,
            onControl = { task, action ->
                if (action in setOf("pause", "cancel")) {
                    val bridge = (application as MobileApplication).controller.bridge
                    if (bridge.ownerTask == task) bridge.owner = "PAUSED"
                    handler.removeCallbacks(cartChanged)
                }
                MobileService.controlTask(this, task, action)
            },
            onOpen = { taskId -> startActivity(MainActivity.taskIntent(this, taskId)) },
            onChoice = { task, invitation, choice -> MobileService.guided(this,task,invitation,choice) },
            onMessage = { task, requestId, text -> MobileService.message(this, task, requestId, text) },
            onRetry = { task, token -> MobileService.retryCurrentStep(this, task, token) })
    }
    private val screenAwake by lazy { ScreenAwake(this) }

    /**
     * Bring DealPilot's task page forward once a cart's shop-side work is done, as the
     * card's 查看比价 button does. A bound accessibility service may start an activity
     * from the background.
     */
    fun showTask(taskId: String): JSONObject = try {
        require(taskId.isNotBlank())
        if (taskOverlay.inputActive) overlayInputFailure()
        else {
            startActivity(MainActivity.taskIntent(this, taskId))
            JSONObject().put("ok", true)
        }
    } catch (failure: Exception) {
        JSONObject().put("ok", false).put("error", "show_task_failed")
    }
    private var lastScreenshotAt = 0L
    private val dispatched = LinkedHashSet<String>()
    private val shops = setOf("com.taobao.taobao", "com.tmall.wireless", "com.jingdong.app.mall")
    private val cartWindow = CartWindow()
    private val cartTransition = CartTransition()
    private var skuFrame: SkuFrame? = null
    private var visualSkuFrame: VisualSkuFrame? = null
    private var skuClick: SkuClick? = null
    private val skuAddMode = SkuAddMode()
    private var cartWatch: JSONObject? = null
    private var guidedPlatform: String? = null
    private var visibleTaskId: String? = null
    private var lastShopTaskId: String? = null
    /** Only an actual shop -> workbench transition pauses shopping, never an IME,
     * permission dialog or photo picker returning to an already visible workbench. */
    fun consumeShopReturn(): String? = lastShopTaskId.also {
        lastShopTaskId = null
        if (it != null) { cartWatch = null; handler.removeCallbacks(cartChanged) }
    }
    private var lastCartEvent = ""
    private var shopRevision = 0L
    private var lastCartObservationAt = 0L
    private val cartChanged: Runnable = Runnable {
        if (taskOverlay.inputActive || (application as MobileApplication).controller.bridge.owner == "PAUSED") return@Runnable
        val task = cartWatch ?: return@Runnable
        if (!screenReady()) return@Runnable
        val root = applicationRoot() ?: return@Runnable
        if (root.packageName?.toString() !in guidedPackages(task.optString("platform"))) return@Runnable
        val binding = task.optJSONObject("cart_capture_binding")
        val boundCart = binding != null && sameSurface(binding, snapshot())
        if (!boundCart && cartWindow.current(root.packageName?.toString(), root.windowId) == null &&
            root.findAccessibilityNodeInfosByText("全选").none { it.isVisibleToUser }) {
            val screen = Rect().also { root.getBoundsInScreen(it) }
            val hasHeading = root.findAccessibilityNodeInfosByText("购物车").any { n ->
                val box = Rect().also { n.getBoundsInScreen(it) }
                n.isVisibleToUser && !n.isEditable && CartSurface.headingAt(n.text ?: n.contentDescription,
                    box.centerX()-screen.left, box.centerY()-screen.top, screen.width(), screen.height())
            }
            if (!hasHeading) return@Runnable
        }
        val state = guidedState(task.optString("platform")).getJSONObject("state")
        if (!state.has("cartSignature") && !boundCart) return@Runnable
        val token = (task.optJSONObject("manual_request") ?: task.optJSONObject("result_actions"))?.optString("id").orEmpty()
        val signature = if (state.has("cartSignature") && CartSurface.hasReadableContent(state)) state.getString("cartSignature")
            else "opaque:${state.optInt("windowId")}:${state.optLong("shopRevision")}"
        if (token.isEmpty() || (task.optString("stage") in setOf("cart_follow","result") && signature == task.optString("cart_signature"))) return@Runnable
        val key = task.optString("id")+":"+token+":"+signature
        if (key != lastCartEvent) {
            if (task.optBoolean("cart_observing")) {
                val remaining=task.optLong("cart_observe_min_interval_ms",5000).coerceIn(1000,30000)-
                    (android.os.SystemClock.elapsedRealtime()-lastCartObservationAt)
                if (remaining>0) { handler.postDelayed(cartChanged,remaining); return@Runnable }
                lastCartObservationAt=android.os.SystemClock.elapsedRealtime()
            }
            lastCartEvent = key
            MobileService.guided(this,task.getString("id"),token,"read_cart",true)
        }
    }
    override fun onServiceConnected() { super.onServiceConnected(); reference = java.lang.ref.WeakReference(this) }
    private val transientTexts = TransientTextLog()
    /** Scroll events since the last swipe: does a view without exported nodes still report movement? (0.6.0 C2) */
    private val scrollProbe = ScrollProbe()
    override fun onAccessibilityEvent(event: AccessibilityEvent?) {
        if (event?.eventType == AccessibilityEvent.TYPE_VIEW_SCROLLED) scrollProbe.record(event)
        if (event?.eventType == AccessibilityEvent.TYPE_WINDOW_STATE_CHANGED) {
            compareSafety.changed(event.packageName?.toString(),event.className?.toString())?.let {
                comparison?.platformStop(it,event.windowId)
            }
            jdWindows.changed(event.packageName?.toString(),event.windowId,event.className?.toString())
            cartWindow.changed(event.packageName?.toString().orEmpty(), event.windowId, event.className?.toString().orEmpty())
        }
        if (event?.eventType == AccessibilityEvent.TYPE_WINDOWS_CHANGED &&
            event.windowChanges and AccessibilityEvent.WINDOWS_CHANGE_REMOVED != 0) {
            jdWindows.removed(event.windowId)
            cartWindow.removed(event.windowId)
        }
        if (event?.eventType == AccessibilityEvent.TYPE_VIEW_CLICKED && event.packageName?.toString() in shops) {
            val labels = (event.text + listOf(event.contentDescription, event.source?.text, event.source?.contentDescription))
                .filterNotNull().map { it.toString().trim() }
            skuAddMode.clicked(event.packageName.toString(), labels, android.os.SystemClock.elapsedRealtime())
        }
        recordTransient(event)
        if (event != null) comparison?.event(event)
        if (event?.eventType in setOf(AccessibilityEvent.TYPE_WINDOWS_CHANGED, AccessibilityEvent.TYPE_WINDOW_STATE_CHANGED,
                AccessibilityEvent.TYPE_WINDOW_CONTENT_CHANGED, AccessibilityEvent.TYPE_VIEW_SCROLLED, AccessibilityEvent.TYPE_VIEW_TEXT_CHANGED)) {
            revision++; lastEvent = android.os.SystemClock.elapsedRealtime()
            if (event?.packageName?.toString() in shops) {
                shopRevision++
                val bridge = (application as MobileApplication).controller.bridge
                val candidate = bridge.ownerTask ?: visibleTaskId
                // A loading home/feed emits many content events. Rechecking the
                // same already-confirmed task needlessly blocks the main thread
                // on repeated root IPC. consumeShopReturn clears this marker.
                if (candidate != lastShopTaskId &&
                    applicationRoot()?.packageName?.toString() in shops) {
                    lastShopTaskId = candidate
                }
            }
            val watch = cartWatch
            if (watch != null && !taskOverlay.inputActive &&
                (application as MobileApplication).controller.bridge.owner != "PAUSED" &&
                event?.packageName?.toString() in guidedPackages(watch.optString("platform"))) {
                if (!handler.hasCallbacks(cartChanged)) handler.postDelayed(cartChanged,420)
            }
        }
    }
    private fun recordTransient(event: AccessibilityEvent?) {
        event ?: return
        val pkg = event.packageName?.toString().orEmpty()
        val now = android.os.SystemClock.elapsedRealtime()
        when (event.eventType) {
            // Toasts arrive as notification-state events without a Notification payload.
            AccessibilityEvent.TYPE_NOTIFICATION_STATE_CHANGED ->
                if (event.parcelableData !is android.app.Notification && (pkg in shops || pkg == "android" || pkg == "com.android.systemui"))
                    transientTexts.record("toast", pkg, event.text, now)
            // Short result popups in the shop apps announce their text on appearance.
            AccessibilityEvent.TYPE_WINDOW_STATE_CHANGED ->
                if (pkg in shops) transientTexts.record("window", pkg, event.text, now)
        }
        val click = skuClick ?: return
        val bridge = (application as MobileApplication).controller.bridge
        if (bridge.owner != "AGENT" || !click.active(bridge.ownerTask, pkg, now) || event.parcelableData is android.app.Notification) return
        val source = when (event.eventType) {
            AccessibilityEvent.TYPE_NOTIFICATION_STATE_CHANGED -> "toast"
            AccessibilityEvent.TYPE_WINDOW_STATE_CHANGED -> "window"
            AccessibilityEvent.TYPE_WINDOW_CONTENT_CHANGED, AccessibilityEvent.TYPE_VIEW_TEXT_CHANGED -> "view"
            else -> return
        }
        val feedback = (event.text + listOf(event.contentDescription, event.source?.text, event.source?.contentDescription))
            .firstOrNull { it != null && SelectedSkuCart.receipt.matches(it.toString().trim()) }
        if (feedback != null) transientTexts.record(source, pkg, listOf(feedback), now)
    }
    override fun onInterrupt() { comparison?.disconnect(); pauseAfterPermissionLoss() }
    override fun onUnbind(intent: Intent?): Boolean {
        handler.removeCallbacksAndMessages(overlayRestoreToken); reference.clear(); removeOverlay(); pauseAfterPermissionLoss()
        // Losing the service ends phone control; persist the pause in the task itself
        // so the workflow stops instead of meeting a refused input later.
        val controller = (application as MobileApplication).controller
        if (controller.url != null) Thread { runCatching { controller.control("pause") } }.start()
        return super.onUnbind(intent)
    }
    override fun onDestroy() { handler.removeCallbacksAndMessages(overlayRestoreToken); if (instance === this) reference.clear(); removeOverlay(); super.onDestroy() }
    private fun pauseAfterPermissionLoss() { (application as MobileApplication).controller.bridge.owner = "PAUSED" }
    private fun applicationRoot(visible: List<AccessibilityWindowInfo> = windows): AccessibilityNodeInfo? {
        val selected = ForegroundWindowPolicy.select(visible.map {
            ObservedWindow(it.id, it.type == AccessibilityWindowInfo.TYPE_APPLICATION, it.isFocused, it.isActive, it.layer)
        })
        return visible.firstOrNull { it.id == selected }?.root
    }
    private fun overlayAllowed() = screenReady() && applicationRoot()?.packageName?.toString() in (guidedPlatform?.let(::guidedPackages) ?: shops)
    private fun hideControls() = taskOverlay.suppress()
    // Every capture and gesture hides the progress card. Restoring it at once made
    // it flash several times a second during offer browsing; a short grace period
    // keeps it hidden across back-to-back actions. Suppressions stay balanced.
    private val overlayRestoreToken = Any()
    private fun restoreControls() {
        handler.postAtTime({ taskOverlay.restore(overlayAllowed()) }, overlayRestoreToken,
            android.os.SystemClock.uptimeMillis() + OVERLAY_RESTORE_DELAY_MS)
    }
    private fun screenReady() = (getSystemService(POWER_SERVICE) as PowerManager).isInteractive &&
        !(getSystemService(KEYGUARD_SERVICE) as KeyguardManager).isKeyguardLocked
    private data class Node(val json: JSONObject, val live: AccessibilityNodeInfo)
    private var lastGuidedFrame: Pair<String?, String>? = null
    private var lastGuidedPicture: File? = null
    private var lastGuidedReadonly = false
    private val readonlyOfferSession = ReadonlyOfferSession()
    private val maxNodes = 600
    private fun nodes(root: AccessibilityNodeInfo?, diagnostics: JSONObject? = null, deadline: Long? = null,
                      cartRead:CartTreeRead?=null): List<Node> {
        if (root == null) return emptyList()
        val result = mutableListOf<Node>()
        val startedAt=android.os.SystemClock.elapsedRealtime()
        fun checkBudget() {
            if (cartRead!=null) cartRead.check(android.os.SystemClock.elapsedRealtime()-startedAt,result.size)
            else if (deadline!=null && android.os.SystemClock.elapsedRealtime()>=deadline)
                throw CompareHold("页面加载较慢，请等加载好后继续","tree_timeout")
        }
        var visited = 0
        var maxDepthSeen = 0
        var nodeLimitHit = false
        var depthLimitHit = false
        var childReads = 0
        var nullChildReads = 0
        var childReadMs = 0L
        var longestChildReadMs = 0L
        fun visit(node: AccessibilityNodeInfo, depth: Int, parent: String?) {
            checkBudget()
            // Report only the existing limits; diagnostics never change traversal.
            if (depth > 40) {
                if (diagnostics != null) depthLimitHit = true
                return
            }
            if (result.size >= maxNodes) {
                if (diagnostics != null) nodeLimitHit = true
                return
            }
            if (diagnostics != null) {
                visited++
                maxDepthSeen = maxOf(maxDepthSeen, depth)
            }
            val rect = Rect().also { node.getBoundsInScreen(it) }
            val text = listOfNotNull(node.text?.toString(), node.contentDescription?.toString()).distinct().joinToString(" ").take(300)
            var nextParent = parent
            if (node.isVisibleToUser && rect.width() > 0 && rect.height() > 0 &&
                (text.isNotBlank() || node.isClickable || node.isEditable || node.isScrollable || node.viewIdResourceName != null)) {
                val ref = "n${result.size}"
                val actions = if (node.isScrollable) node.actionList else emptyList()
                val json = JSONObject().put("ref", ref).put("text", text).put("resourceId", node.viewIdResourceName)
                    .put("className", node.className?.toString()).put("parentRef", parent)
                    .put("clickable", node.isClickable).put("editable", node.isEditable).put("focused", node.isFocused)
                    .put("scrollable", node.isScrollable)
                    .put("verticalScroll", node.isScrollable && (actions.none {
                        it.id == android.R.id.accessibilityActionScrollLeft || it.id == android.R.id.accessibilityActionScrollRight
                    } || actions.any { it.id == android.R.id.accessibilityActionScrollDown || it.id == android.R.id.accessibilityActionScrollUp }))
                    .put("scrollForward", node.isScrollable && actions.any { it.id == AccessibilityNodeInfo.ACTION_SCROLL_FORWARD || it.id == android.R.id.accessibilityActionScrollDown })
                    .put("scrollBackward", node.isScrollable && actions.any { it.id == AccessibilityNodeInfo.ACTION_SCROLL_BACKWARD || it.id == android.R.id.accessibilityActionScrollUp })
                    .put("selected", node.isSelected).put("checked", if (node.isCheckable) node.isChecked else JSONObject.NULL)
                    .put("value", node.text?.toString()).put("enabled", node.isEnabled)
                    .put("bounds", JSONObject().put("left", rect.left).put("top", rect.top).put("right", rect.right).put("bottom", rect.bottom))
                // In both apps the labelled text can belong to a non-clickable child.
                if (node.isClickable && (text.isBlank() || SkuEntry.isAdd(text) || SelectedSkuCart.isAdd(text))) {
                    if (node.canOpenPopup()) json.put("skuPopup",true)
                    if (node.actionList.any { it.id==AccessibilityNodeInfo.ACTION_EXPAND }) json.put("skuExpand",true)
                    if (node.actionList.any { it.id==AccessibilityNodeInfo.ACTION_CLICK && SkuEntry.opensOptions(it.label) })
                        json.put("skuChoice",true)
                }
                result += Node(json, node); nextParent = ref
            }
            NodeChildTraversal.forEach(node.childCount, { checkBudget(); result.size >= maxNodes },
                { if (diagnostics != null) nodeLimitHit = true }) { index ->
                val started = if (diagnostics != null || cartRead!=null) android.os.SystemClock.elapsedRealtime() else 0L
                val child=if (android.os.Build.VERSION.SDK_INT>=33 && cartRead!=null)
                    node.getChild(index,cartRead.prefetch) else node.getChild(index)
                cartRead?.child(android.os.SystemClock.elapsedRealtime()-started,child==null)
                if (diagnostics != null) {
                    val elapsed = android.os.SystemClock.elapsedRealtime() - started
                    childReads++
                    if (child == null) nullChildReads++
                    childReadMs += elapsed
                    longestChildReadMs = maxOf(longestChildReadMs, elapsed)
                }
                child?.let { visit(it, depth + 1, nextParent) }
            }
        }
        visit(root, 0, null)
        if (cartRead!=null) checkBudget()
        diagnostics?.put("visited_nodes", visited)?.put("emitted_nodes", result.size)
            ?.put("max_depth_seen", maxDepthSeen)
            ?.put("node_limit", maxNodes)?.put("depth_limit", 40)
            ?.put("node_limit_hit", nodeLimitHit)?.put("depth_limit_hit", depthLimitHit)
            ?.put("child_reads", childReads)?.put("null_child_reads", nullChildReads)?.put("child_read_ms", childReadMs)
            ?.put("longest_child_read_ms", longestChildReadMs)
        return result
    }
    private fun guidedPackages(platform: String) = when (platform) {
        "JD" -> setOf("com.jingdong.app.mall")
        "TAOBAO_FAMILY" -> setOf("com.taobao.taobao", "com.tmall.wireless")
        else -> emptySet()
    }
    fun guidedState(platform: String): JSONObject = guidedState(platform, snapshot(shops))
    private fun guidedState(platform: String, state: JSONObject): JSONObject {
        val allowed = guidedPackages(platform)
        if (state.optString("packageName") !in allowed) {
            state.put("protectedShop", GuidedSurface.protectedShop(state))
            state.put("targets", JSONArray())
            state.remove("cartPageEvidence")
            state.remove("cartHeaderCandidate")
            state.remove("cartDestinationCandidate")
            state.remove("cartActivityClass")
            state.remove("selectedSkuAdd")
            state.remove("selectedAddReceipt")
        }
        if (state.optString("packageName") in allowed && state.has("cartPageEvidence")) state.put("cartSignature",GuidedSurface.cartKey(state))
        return JSONObject().put("ok", true).put("consistent", state.optBoolean("screenReady")).put("state", state)
    }
    suspend fun readGuidedState(platform: String, searchObservation: Boolean = false): JSONObject {
        if (taskOverlay.inputActive) return overlayInputFailure()
        val started = android.os.SystemClock.elapsedRealtime()
        val hadAttachedOverlay = !taskOverlay.controlsDetached
        hideControls()
        try {
            // Android invalidates its accessibility cache from window/content events.
            // A read-only search observation can use it; dispatch still clears the
            // cache and rebinds the exact control against a full fresh page below.
            if (!awaitControlsHidden(refreshCache = !searchObservation, initialDelay = hadAttachedOverlay))
                return overlayHiddenFailure()
            if (taskOverlay.inputActive) return overlayInputFailure()
            val hiddenAt = android.os.SystemClock.elapsedRealtime()
            val nativeRead = if (searchObservation) JSONObject() else null
            val result = guidedState(platform, snapshot(shops, diagnostics = nativeRead))
            return result.put("capture_diagnostics", JSONObject()
                .put("native_read", nativeRead)
                .put("overlay_wait_ms", hiddenAt - started)
                .put("search_event_cache", searchObservation)
                .put("native_read_ms", android.os.SystemClock.elapsedRealtime() - hiddenAt))
        }
        finally { restoreControls() }
    }
    private fun snapshot(packages: Set<String>? = null, suppliedRoot: AccessibilityNodeInfo? = null,
                         live: List<Node>? = null, diagnostics: JSONObject? = null): JSONObject {
        fun <T> measure(name: String, read: () -> T): T {
            if (diagnostics == null) return read()
            val started = android.os.SystemClock.elapsedRealtime()
            return read().also { diagnostics.put(name, android.os.SystemClock.elapsedRealtime() - started) }
        }
        val visible = measure("windows_ms") { windows }
        val root = measure("root_ms") { suppliedRoot ?: applicationRoot(visible) }
        val include = packages == null || (screenReady() && root?.packageName?.toString() in packages)
        val targets = measure("nodes_ms") {
            JSONArray(if (include) (live ?: nodes(root, diagnostics)).map { it.json } else emptyList())
        }
        val metrics = measure("display_ms") { android.util.DisplayMetrics().also {
            (getSystemService(DISPLAY_SERVICE) as android.hardware.display.DisplayManager).getDisplay(Display.DEFAULT_DISPLAY).getRealMetrics(it)
        } }
        var reusedRoot = 0
        val allWindows = measure("window_metadata_ms") { JSONArray(visible.map { window ->
            val box = Rect().also { window.getBoundsInScreen(it) }
            JSONObject().put("id", window.id).put("type", window.type).put("layer", window.layer)
                // Only read-only search observations reuse their just-read root.
                // Other windows remain fresh; pre-dispatch verification is unchanged.
                .put("package", snapshotWindowPackage(window.id, root?.windowId,
                    searchObservation = diagnostics != null && suppliedRoot == null,
                    current = { reusedRoot++; root?.packageName?.toString() },
                    fresh = { window.root?.packageName?.toString() }))
                .put("active", window.isActive).put("focused", window.isFocused)
                .put("bounds", JSONObject().put("left", box.left).put("top", box.top).put("right", box.right).put("bottom", box.bottom))
        }) }
        diagnostics?.put("window_count", visible.size)?.put("reused_window_roots", reusedRoot)
        return measure("page_facts_ms") { JSONObject().put("protocol", 1).put("observerEpoch", epoch).put("stateVersion", revision)
            .put("packageName", root?.packageName?.toString().orEmpty()).put("windowId", root?.windowId ?: -1)
            .put("width", metrics.widthPixels).put("height", metrics.heightPixels)
            .put("targets", targets).put("windows", allWindows).put("screenReady", screenReady())
            .put("progressOverlay",taskOverlay.diagnostics())
            .put("nativeTaskOwnsDevice", false).put("truncated", targets.length() >= maxNodes)
            .put("stable", android.os.SystemClock.elapsedRealtime() - lastEvent >= 180)
            .put("shopRevision", shopRevision)
            .put("scrollSinceGesture", scrollProbe.snapshot())
            .put("capturedAtMs", System.currentTimeMillis())
            .put("transientSequence", transientTexts.sequence)
            .put("transientTexts", if (packages == null) transientTexts.snapshot(android.os.SystemClock.elapsedRealtime()) else JSONArray())
            .also { state ->
                val pkg = root?.packageName?.toString()
                val window = root?.windowId ?: -1
                val cart = cartWindow.current(pkg, window)
                if (include && pkg in shops && state.optBoolean("screenReady")) {
                    val header = CartSurface.hasHeading(state) || CartSurface.selectedCartTab(state)
                    if (header) state.put("cartHeaderCandidate",true)
                    val bridge = (application as MobileApplication).controller.bridge
                    if (bridge.owner == "AGENT" && cartTransition.candidate(bridge.ownerTask,pkg,window,android.os.SystemClock.elapsedRealtime()))
                        state.put("cartDestinationCandidate",true)
                    if (cart != null) state.put("cartActivityClass",cart)
                    CartSurface.evidence(state,cart != null,header)?.let { state.put("cartPageEvidence",it) }
                    if (packages != null) {
                        if (skuAddMode.active(pkg, android.os.SystemClock.elapsedRealtime())) state.put("skuOpenedForAdd", true)
                        if (skuAddMode.purchasing(pkg, android.os.SystemClock.elapsedRealtime())) state.put("skuOpenedForPurchase", true)
                        SelectedSkuCart.find(state)?.let { state.put("selectedSkuAdd", it.json()) }
                        val now = android.os.SystemClock.elapsedRealtime()
                        val click = skuClick
                        if (click != null && bridge.owner == "AGENT" && click.active(bridge.ownerTask, pkg, now)) {
                            val word = (0 until targets.length()).map { targets.getJSONObject(it).optString("text").trim() }
                                .firstOrNull(SelectedSkuCart.receipt::matches)
                            if (word != null) transientTexts.record("view", pkg.orEmpty(), listOf(word), now)
                            click.receipt(bridge.ownerTask, pkg, now, transientTexts)?.let { state.put("selectedAddReceipt", it) }
                        }
                    }
                }
            }
        }
    }
    suspend fun state(windowOnly: Boolean = false): JSONObject {
        if (taskOverlay.inputActive) return overlayInputFailure()
        // Pre-dispatch checks need the same unobscured surface as screenshots.
        hideControls()
        try { if (!awaitControlsHidden()) return overlayHiddenFailure()
            if (taskOverlay.inputActive) return overlayInputFailure()
            return JSONObject().put("ok", true)
            .put("state", if (windowOnly) snapshot(live = emptyList()) else snapshot()) }
        finally { restoreControls() }
    }
    fun restoreShop(platform: String): JSONObject {
        if (taskOverlay.inputActive) return overlayInputFailure()
        val candidates = if (platform == "JD") listOf("com.jingdong.app.mall") else listOf("com.taobao.taobao", "com.tmall.wireless")
        val current = applicationRoot()?.packageName?.toString()
        if (current in candidates) return JSONObject().put("ok", true).put("launched", JSONObject.NULL).put("foreground", current)
        // Only leave DealPilot itself; never pull the shop over another app the user opened.
        if (current != packageName) return JSONObject().put("ok", true).put("launched", JSONObject.NULL).put("foreground", current.orEmpty())
        val pkg = candidates.firstOrNull { packageManager.getLaunchIntentForPackage(it) != null } ?: error("本次购物平台尚未安装")
        startActivity(packageManager.getLaunchIntentForPackage(pkg)!!.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK))
        return JSONObject().put("ok", true).put("launched", pkg).put("foreground", current)
    }
    private fun sameSurface(a: JSONObject, b: JSONObject): Boolean =
        a.optString("observerEpoch") == b.optString("observerEpoch") && a.optString("packageName") == b.optString("packageName") &&
            a.optInt("windowId") == b.optInt("windowId") && a.optInt("width") == b.optInt("width") && a.optInt("height") == b.optInt("height")

    private suspend fun awaitQuiet(maxMs: Long) {
        val deadline = android.os.SystemClock.elapsedRealtime() + maxMs
        delay(80)
        while (android.os.SystemClock.elapsedRealtime() - lastEvent < 180 && android.os.SystemClock.elapsedRealtime() < deadline) delay(60)
    }

    /** Window removal and accessibility-cache invalidation are asynchronous on some phones.
     * Wait for our removed window to disappear; never exempt overlays from input guards. */
    private suspend fun awaitControlsHidden(refreshCache: Boolean = true, initialDelay: Boolean = true): Boolean {
        val deadline = android.os.SystemClock.elapsedRealtime() + 900
        var shouldWait = initialDelay
        do {
            if (shouldWait) delay(80)
            shouldWait = true
            if (refreshCache && android.os.Build.VERSION.SDK_INT >= 33) clearCache()
            val pending = windows.any { window ->
                window.type == AccessibilityWindowInfo.TYPE_ACCESSIBILITY_OVERLAY &&
                    (window.id in taskOverlay.removedWindowIds || window.root?.packageName?.toString() == packageName)
            }
            if (!pending && taskOverlay.controlsDetached) return true
        } while (android.os.SystemClock.elapsedRealtime() < deadline)
        return false
    }

    private fun overlayHiddenFailure() = receipt(false, false, "overlay_not_hidden")
        .put("message", "悬浮指引尚未收起，请稍后重试。")
        .put("capture_diagnostics", JSONObject().put("overlay", taskOverlay.diagnostics()))

    private fun overlayInputFailure() = receipt(false, false, "overlay_input_active")
        .put("message", "正在修改需求，购物操作已暂停。")

    /** A coroutine may have yielded for screenshot/OCR since its first permission check. */
    private fun inputLeaseFailure(taskId: String?): JSONObject? {
        if (taskOverlay.inputActive) return overlayInputFailure()
        val bridge = (application as MobileApplication).controller.bridge
        if (bridge.owner != "AGENT" || bridge.ownerTask != taskId) return receipt(false, false, "manual_owner")
        if (!screenReady()) return receipt(false, false, "screen_not_ready")
        return null
    }

    private suspend fun screenshotOnce(mutable: Boolean=false, windowId:Int?=null): Bitmap = withTimeout(5000) { suspendCancellableCoroutine<Bitmap> { continuation ->
        val callback=object : TakeScreenshotCallback {
            override fun onSuccess(result: ScreenshotResult) {
                val buffer = result.hardwareBuffer
                val copy = try {
                    val hardware=Bitmap.wrapHardwareBuffer(buffer,result.colorSpace)
                    try { hardware?.copy(Bitmap.Config.ARGB_8888,mutable) } finally { hardware?.recycle() }
                } catch (_:RuntimeException) { null } finally { buffer.close() }
                if (continuation.isActive) {
                    if (copy != null) continuation.resume(copy) else continuation.resumeWithException(ScreenshotFailure(-1))
                } else copy?.recycle()
            }
            override fun onFailure(errorCode: Int) {
                if (continuation.isActive) continuation.resumeWithException(ScreenshotFailure(errorCode))
            }
        }
        if (windowId!=null && android.os.Build.VERSION.SDK_INT>=34)
            takeScreenshotOfWindow(windowId,mainExecutor,callback)
        else takeScreenshot(Display.DEFAULT_DISPLAY,mainExecutor,callback)
    } }

    private class ScreenshotFailure(val code: Int) : IllegalStateException("系统截图暂不可用（$code）")

    /** Debug evidence after a pause or stop: the whole display, downscaled JPEG. Never sent anywhere. */
    internal suspend fun failureScreen():ByteArray {
        val full=screenshot()
        try {
            val width=minOf(540,full.width)
            val small=Bitmap.createScaledBitmap(full,width,full.height*width/full.width,true)
            try {
                val out=java.io.ByteArrayOutputStream()
                small.compress(Bitmap.CompressFormat.JPEG,70,out)
                return out.toByteArray()
            } finally { if (small!==full) small.recycle() }
        } finally { full.recycle() }
    }

    /** The read region with the shopping app's own covering window still drawn. Every window
     * that is not the shopping app (other apps, keyboard, system, DP) stays blanked. */
    internal suspend fun coverShot(site: Store, window: Int, region: Box, layer: Int): CoverShot? {
        val mask=compareMask(site,window)
        val cover=mask.layers.filter { it.id==layer && it.sameApp }
        if (cover.isEmpty()) return null
        val wait = 350 - (android.os.SystemClock.elapsedRealtime() - lastScreenshotAt)
        if (wait > 0) delay(wait)
        val full=try { screenshotOnce(mutable=true) } finally { lastScreenshotAt=android.os.SystemClock.elapsedRealtime() }
        try {
            CompareImages.isolate(full,mask.copy(layers=mask.layers.filterNot { it.sameApp }))
            val outer=cover.fold(region) { a,l -> Box(minOf(a.left,l.box.left),minOf(a.top,l.box.top),
                maxOf(a.right,l.box.right),maxOf(a.bottom,l.box.bottom)) }
            val crop=Box(maxOf(0,outer.left),maxOf(0,outer.top),minOf(full.width,outer.right),minOf(full.height,outer.bottom))
            if (crop.width<=0 || crop.height<=0) return null
            val part=Bitmap.createBitmap(full,crop.left,crop.top,crop.width,crop.height)
            val width=minOf(720,part.width)
            val small=Bitmap.createScaledBitmap(part,width,maxOf(1,part.height*width/part.width),true)
            try {
                val out=java.io.ByteArrayOutputStream()
                small.compress(Bitmap.CompressFormat.JPEG,75,out)
                val b=cover.first().box
                fun x(v:Int)=((v-crop.left).coerceIn(0,crop.width)*1000L/crop.width).toInt()
                fun y(v:Int)=((v-crop.top).coerceIn(0,crop.height)*1000L/crop.height).toInt()
                return CoverShot(out.toByteArray(),listOf(x(b.left),y(b.top),x(b.right),y(b.bottom)))
            } finally {
                if (small!==part) small.recycle()
                if (part!==full) part.recycle()
            }
        } finally { full.recycle() }
    }

    private val coverCloseLabels=setOf("关闭","关闭直播","关闭小窗","关闭浮窗","关闭视频","×","✕","✖","close","Close")

    /** The covering window's own close control: one enabled, clickable, small node with a close label. */
    internal fun coverClose(site: Store, layer: Int): CoverClose? {
        val w=windows.singleOrNull { it.id==layer } ?: return null
        val root=w.root ?: return null
        if (root.packageName?.toString()!=site.pkg) return null
        val bounds=Rect().also { w.getBoundsInScreen(it) }
        val found=mutableListOf<CoverClose>()
        fun walk(n: AccessibilityNodeInfo, depth: Int) {
            if (depth>30 || found.size>1) return
            val label=listOfNotNull(n.text?.toString(),n.contentDescription?.toString()).firstOrNull { it.trim() in coverCloseLabels }
            if (label!=null && n.isClickable && n.isEnabled && n.isVisibleToUser && !n.isEditable && !n.isCheckable) {
                val r=Rect().also { n.getBoundsInScreen(it) }
                if (bounds.contains(r) && r.width() in 1..200 && r.height() in 1..200)
                    found+=CoverClose(layer,Box(r.left,r.top,r.right,r.bottom),label.trim())
            }
            for (i in 0 until n.childCount) n.getChild(i)?.let { walk(it,depth+1) }
        }
        walk(root,0)
        return found.singleOrNull()
    }

    /** Tap only that same close control again, bound by window, bounds and label. */
    internal fun tapCoverClose(site: Store, layer: Int, close: CoverClose): Boolean {
        val again=coverClose(site,layer) ?: return false
        if (again!=close || close.window!=layer) return false
        val w=windows.singleOrNull { it.id==layer } ?: return false
        var hit:AccessibilityNodeInfo?=null
        fun walk(n: AccessibilityNodeInfo, depth: Int) {
            if (depth>30 || hit!=null) return
            val r=Rect().also { n.getBoundsInScreen(it) }
            val label=listOfNotNull(n.text?.toString(),n.contentDescription?.toString()).firstOrNull { it.trim()==close.label }
            if (label!=null && n.isClickable && Box(r.left,r.top,r.right,r.bottom)==close.box) hit=n
            for (i in 0 until n.childCount) n.getChild(i)?.let { walk(it,depth+1) }
        }
        walk(w.root ?: return false,0)
        return hit?.performAction(AccessibilityNodeInfo.ACTION_CLICK)==true
    }

    // Android rate-limits accessibility screenshots (about one per 333 ms).
    private suspend fun screenshot(): Bitmap {
        val wait = 350 - (android.os.SystemClock.elapsedRealtime() - lastScreenshotAt)
        if (wait > 0) delay(wait)
        return try { screenshotOnce() } finally { lastScreenshotAt = android.os.SystemClock.elapsedRealtime() }
    }

    suspend fun observe(path: String, guidedPlatform: String? = null, guidedTask: String? = null, expected: JSONObject? = null,
                        cartHandoff: Boolean = false, confirmedCart: Boolean = false, selectedSku: Boolean = false,
                        readonlyOfferHandoff: String? = null): JSONObject {
        if (taskOverlay.inputActive) return overlayInputFailure()
        check(Looper.myLooper() == Looper.getMainLooper())
        readonlyOfferSession.invalidate()
        val readonly = readonlyOfferHandoff != null
        if (readonly && (guidedPlatform==null || guidedTask.isNullOrBlank() || expected==null ||
            !Regex("[a-f0-9]{32}").matches(readonlyOfferHandoff.orEmpty()) || cartHandoff || selectedSku))
            return JSONObject().put("ok",false).put("error","readonly_offer_handoff_required")
        if (!screenReady()) return JSONObject().put("ok", false).put("error", "screen_not_ready").put("message", "请亮屏解锁后继续任务")
        val destination = File(path).canonicalFile
        require(destination.path.startsWith(filesDir.canonicalPath + "/mobile-data/"))
        if (selectedSku) { skuFrame = null; visualSkuFrame = null }
        val expectedSku = SelectedSku.from(expected)
        // Where a capture spends its time (0.6.0: one Taobao frame took 10.7 s).
        val stages = JSONObject()
        var mark = android.os.SystemClock.elapsedRealtime()
        fun stage(name: String) {
            val now = android.os.SystemClock.elapsedRealtime()
            stages.put(name, stages.optLong(name) + now - mark)
            mark = now
        }
        hideControls()
        try {
            if (!awaitControlsHidden()) return overlayHiddenFailure()
            stage("hide_overlay")
            // Retry while the page is still scrolling or loading, so the PNG and
            // the native tree describe the same layout. Text-only changes such
            // as countdowns do not count as motion.
            val allowed = guidedPlatform?.let(::guidedPackages)
            val attempts = 3
            for (attempt in 0 until attempts) {
                awaitQuiet(600)
                stage("await_quiet")
                val before = snapshot(allowed)
                stage("read_tree")
                fun permitted(state: JSONObject): Boolean {
                    val bridge = (application as MobileApplication).controller.bridge
                    return !taskOverlay.inputActive && (allowed == null || (bridge.owner == "AGENT" && bridge.ownerTask == guidedTask &&
                        state.optString("packageName") in allowed && GuidedSurface.canCapture(state,cartHandoff,confirmedCart,selectedSku,readonly) && expected != null &&
                        sameSurface(expected,state) && GuidedSurface.sameCaptureContent(expected,state) &&
                        (!selectedSku || expectedSku == SelectedSku.from(state))))
                }
                fun failure(code: String, state: JSONObject): JSONObject {
                    val bridge = (application as MobileApplication).controller.bridge
                    val diagnostics = JSONObject().put("owner", bridge.owner).put("task_matches", bridge.ownerTask == guidedTask)
                        .put("package", state.optString("packageName")).put("window", state.optInt("windowId"))
                        .put("screen_ready", state.optBoolean("screenReady")).put("target_count", state.optJSONArray("targets")?.length() ?: 0)
                        .put("capture_allowed", GuidedSurface.canCapture(state,cartHandoff,confirmedCart,selectedSku,readonly))
                        .put("same_surface", expected != null && sameSurface(expected,state))
                        .put("same_content", expected != null && GuidedSurface.sameCaptureContent(expected,state))
                        .put("content_changes", expected?.let { GuidedSurface.captureChanges(it,state) })
                        .put("capture_attempt",attempt+1)
                        .put("native_add_control", state.has("selectedSkuAdd"))
                        .put("reason", GuidedSurface.captureFailure(state,cartHandoff,confirmedCart,selectedSku,readonly))
                        .put("windows",state.optJSONArray("windows")).put("cart_activity",state.optString("cartActivityClass"))
                        .put("cart_candidate",state.optBoolean("cartDestinationCandidate"))
                        .put("stages_ms",stages)
                    return JSONObject().put("ok", false).put("error", code).put("capture_diagnostics", diagnostics)
                }
                if (!permitted(before)) return failure("guided_page_unavailable", before)
                val bitmap = try { screenshot().also { stage("screenshot") } } catch (error: ScreenshotFailure) {
                    stage("screenshot")
                    if (attempt + 1 < attempts) {
                        delay(400)
                        continue
                    }
                    return JSONObject().put("ok", false).put("error", "screenshot_unavailable")
                        .put("message", error.message).put("capture_attempts", attempt + 1)
                }
                try {
                    if (taskOverlay.inputActive) return overlayInputFailure()
                    val after = snapshot(allowed)
                    stage("read_tree")
                    val sameWindow = sameSurface(before, after) && bitmap.width == after.optInt("width") && bitmap.height == after.optInt("height")
                    val sameLayout = ForegroundWindowPolicy.layoutSettled(before.getJSONArray("targets"), after.getJSONArray("targets"))
                    if (allowed != null && (!permitted(after) || !sameWindow || !GuidedSurface.sameCaptureContent(before, after)))
                        return failure("guided_page_changed", after).apply {
                            getJSONObject("capture_diagnostics").put("capture_changes",GuidedSurface.captureChanges(before,after))
                        }
                    if (allowed != null && !sameLayout) {
                        if(attempt+1<attempts) { delay(120);continue }
                        return failure("guided_page_changed",after).put("layout_stable",false)
                    }
                    if ((sameWindow && sameLayout) || attempt == 2) {
                        if (readonly) {
                            val bridge=(application as MobileApplication).controller.bridge
                            val rows=withContext(Dispatchers.IO) { bridge.imageText(bitmap) }
                            if(GuidedSurface.protectedImageText(rows))
                                return JSONObject().put("ok",false).put("error","protected_surface")
                            val latest=snapshot(allowed)
                            if(!permitted(latest))return failure("guided_page_changed",latest)
                        }
                        if (taskOverlay.inputActive) return overlayInputFailure()
                        destination.parentFile!!.mkdirs()
                        stage("check_image")
                        destination.outputStream().use { check(bitmap.compress(Bitmap.CompressFormat.PNG, 100, it)) }
                        stage("encode_png")
                        if (selectedSku && guidedTask != null && expectedSku == null) {
                            // Persist the user-selected image even when no native text is exposed.
                            val bridge = (application as MobileApplication).controller.bridge
                            val rows = try { withContext(Dispatchers.IO) { bridge.imageText(bitmap) } }
                                catch (_: Exception) { JSONArray() }
                            if (taskOverlay.inputActive) return overlayInputFailure()
                            val latest = snapshot(allowed)
                            if (!permitted(latest)) return failure("guided_page_changed", latest)
                            val button = VisualSkuAdd.find(rows, bitmap.width, bitmap.height, after.optBoolean("skuOpenedForAdd"), after.optBoolean("skuOpenedForPurchase"))
                            if (button != null) {
                                val ref = destination.nameWithoutExtension.removePrefix("screen-")
                                visualSkuFrame = VisualSkuFrame(guidedTask,ref,after.optString("packageName"),after.optInt("windowId"),
                                    button,VisualSkuAdd.contentKey(rows,bitmap.height),VisualSkuAdd.contentTop(rows,bitmap.width,bitmap.height))
                                after.put("selectedSkuAdd", button.json())
                            }
                            after.put("selectionImageText", rows)
                        }
                        if (allowed != null) {
                            lastGuidedFrame = guidedTask to destination.nameWithoutExtension.removePrefix("screen-")
                            lastGuidedPicture = destination
                            lastGuidedReadonly = readonly
                            if(readonly && guidedTask!=null) {
                                val ref=destination.nameWithoutExtension.removePrefix("screen-")
                                if(!readonlyOfferSession.bind(guidedTask,ref,requireNotNull(readonlyOfferHandoff)))
                                    return JSONObject().put("ok",false).put("error","readonly_offer_handoff_required")
                                after.put("readonlyOfferCapture",JSONObject().put("frame_ref",ref)
                                    .put("handoff_id",readonlyOfferHandoff))
                            }
                        }
                        if (selectedSku && guidedTask != null && expectedSku != null) {
                            skuFrame = SkuFrame(guidedTask, destination.nameWithoutExtension.removePrefix("screen-"),
                                after.optString("packageName"), after.optInt("windowId"), expectedSku)
                        }
                        return JSONObject().put("ok", true).put("state", after).put("consistent", sameWindow && sameLayout)
                            .put("window_consistent", sameWindow).put("layout_stable", sameLayout).put("capture_attempts", attempt + 1)
                            .put("capture_diagnostics",JSONObject().put("content_changes",expected?.let { GuidedSurface.captureChanges(it,after) })
                                .put("stages_ms",stages))
                    }
                } finally { bitmap.recycle() }
            }
            error("unreachable")
        } finally { restoreControls() }
    }

    private fun receipt(ok: Boolean, sent: Boolean, error: String? = null) = JSONObject().put("ok", ok).put("sent", sent)
        .put("system_accepted", ok).put("effect_verified", false).apply { if (error != null) put("error", error) }

    suspend fun execute(input: JSONObject, owner: String, taskId: String?, selectedSku: Boolean = false): JSONObject {
        val started = android.os.SystemClock.elapsedRealtime()
        val result = executeChecked(input, owner, taskId, selectedSku)
        val diagnostics = result.optJSONObject("capture_diagnostics") ?: JSONObject()
        diagnostics.put("native_execute_ms", android.os.SystemClock.elapsedRealtime() - started)
        return result.put("capture_diagnostics", diagnostics)
    }

    private suspend fun executeChecked(input: JSONObject, owner: String, taskId: String?, selectedSku: Boolean): JSONObject {
        if (taskOverlay.inputActive) return overlayInputFailure()
        check(Looper.myLooper() == Looper.getMainLooper())
        val id = input.getString("request_id")
        if (owner != "AGENT" || taskId != input.getString("task_id")) return receipt(false, false, "manual_owner")
        if (GuidedSurface.userOwnedCartAction(input.optJSONObject("args")?.optString("native_intent").orEmpty()))
            return receipt(false, false, "cart_selection_user_owned")
        if (id in dispatched) return receipt(false, false, "action_already_sent")
        if (!screenReady()) return receipt(false, false, "screen_not_ready")
        val expected = input.getJSONObject("expected")
        // Surface identity needs current windows, package and dimensions, not a
        // fresh traversal of every product tile. Targets are rebound below.
        if (!sameSurface(expected, snapshot(live = emptyList()))) return receipt(false, false, "page_state_changed")
        val kind = input.getString("action")
        val args = input.getJSONObject("args")
        if(args.has("readonly_offer") && args.optString("native_intent") !in setOf("BROWSE_OFFER_READONLY","SCROLL_OFFER_READONLY"))
            return receipt(false,false,"readonly_offer_request_invalid")
        if (kind !in setOf("tap", "swipe", "type_text", "back", "open_app", "open_link")) return receipt(false, false, "unsupported_action")
        if (kind !in setOf("open_app", "open_link") && expected.optString("packageName") !in shops) return receipt(false, false, "unsupported_foreground")
        if(args.optString("native_intent")=="BROWSE_OFFER_READONLY")
            return browseOfferReadonly(input,expected,requireNotNull(taskId))
        if(args.optString("native_intent")=="SCROLL_OFFER_READONLY")
            return scrollOfferReadonly(input,expected,requireNotNull(taskId))
        if(expected.has("readonlyOfferCapture") || lastGuidedReadonly &&
            (args.has("visual_offer_ref") || args.has("visual_cart_ref") || args.has("selected_sku_frame")))
            return receipt(false,false,"readonly_offer_capture_requires_guard")
        if(args.optString("native_intent")=="CLOSE_CART_RECEIPT")
            return closeCartReceipt(input,expected,requireNotNull(taskId))
        if(args.has("visual_cart_offer_entry"))
            return openCartOffer(input,expected,requireNotNull(taskId))
        if(args.optBoolean("visual_cart_discount_section"))
            return expandCartDiscount(input,expected,requireNotNull(taskId))
        if (selectedSku && args.optBoolean("selected_sku_visual"))
            return visualSkuTap(input, expected, requireNotNull(taskId))
        if (selectedSku || args.optBoolean("bound_cart_only"))
            return boundCartTap(input, expected, requireNotNull(taskId), selectedSku)
        val label = args.optString("target_text")
        if (CommerceControlPolicy.blockedAction(kind, label, args.optString("native_intent")))
            return receipt(false, false, "prohibited_commerce_action")
        val target = input.optJSONObject("target")
        val searchControl = args.optBoolean("search_dispatch") && args.optBoolean("guided") && target != null && when (kind) {
            "tap" -> args.optString("native_intent") in setOf("OPEN_SEARCH", "SUBMIT_SEARCH")
            "type_text" -> args.optString("native_intent") == "TYPE_SEARCH"
            else -> false
        }
        val searchLaunch = args.optBoolean("search_dispatch") && args.optBoolean("guided") && kind == "open_app" && args.optBoolean("search_home")
        // A pre-hide binding immediately becomes stale when the cache is cleared.
        // Search binds once after hiding; the full fresh page is also validated.
        val live = if (searchControl || searchLaunch) emptyList() else nodes(applicationRoot())
        var rebound: Node? = null
        if (target != null && !searchControl) {
            rebound = live.singleOrNull { node -> GuidedSurface.exactTarget(target,node.json) }
            if (rebound == null || !rebound.live.isEnabled) return receipt(false, false, "target_changed")
        }
        if (kind == "type_text" && !searchControl && (rebound == null || !rebound.live.isEditable)) return receipt(false, false, "input_target_changed")
        hideControls()
        try {
            if (!awaitControlsHidden()) return overlayHiddenFailure()
            val bridge = (application as MobileApplication).controller.bridge
            if (bridge.owner != "AGENT" || bridge.ownerTask != taskId || !sameSurface(expected, snapshot(live = emptyList()))) return receipt(false, false, "page_state_changed")
            // Hiding the overlay and waiting can invalidate an AccessibilityNodeInfo.
            // Rebind only the exact current control; a retry never replays a sent tap.
            var searchState: JSONObject? = null
            if(target!=null) {
                val freshRoot = applicationRoot()
                val freshNodes = nodes(freshRoot)
                rebound=freshNodes.singleOrNull { GuidedSurface.exactTarget(target,it.json) }
                if(rebound==null || !rebound.live.isEnabled)return receipt(false,false,"target_changed")
                if (kind == "type_text" && !rebound.live.isEditable) return receipt(false, false, "input_target_changed")
                if (searchControl) {
                    // The tree and the bound control come from this same root.
                    searchState = guidedState(args.getString("platform"), snapshot(shops, freshRoot, freshNodes)).getJSONObject("state")
                }
            }
            if (args.optBoolean("guided")) {
                val current = searchState ?: guidedState(args.getString("platform")).getJSONObject("state")
                if (!GuidedSurface.permits(kind, args.optString("native_intent"), current, expected, packageName,
                        current.optString("packageName") in guidedPackages(args.getString("platform")),
                        otherSupportedShop = current.optString("packageName") in shops,
                        boundNavigationTarget = rebound != null,
                        visualOffer = args.has("visual_offer_ref") && lastGuidedFrame == (taskId to args.optString("visual_offer_ref")),
                        visualCart = args.has("visual_cart_ref") && lastGuidedFrame == (taskId to args.optString("visual_cart_ref")),
                        boundSearchTarget = rebound != null && target?.optJSONObject("bounds")?.optInt("top", Int.MAX_VALUE)
                            ?.let { it < current.optInt("height") * .28 } == true,
                        searchControl = target))
                    return receipt(false, false, "guided_page_changed")
                        .put("capture_diagnostics",JSONObject().put("content_changes",GuidedSurface.captureChanges(expected,current)))
            }
            if (args.has("visual_offer_ref")) {
                val box = args.optJSONArray("offer_bounds") ?: return receipt(false,false,"offer_region_missing")
                if (lastGuidedFrame != (taskId to args.optString("visual_offer_ref")) || box.length()!=4 || target!=null)
                    return receipt(false,false,"offer_region_stale")
                val rect = Rect(box.optInt(0),box.optInt(1),box.optInt(2),box.optInt(3))
                val w=expected.optInt("width"); val h=expected.optInt("height")
                if (rect.left<0 || rect.top<0 || rect.right>w || rect.bottom>h || rect.width()<w/3 || rect.height()<h/6)
                    return receipt(false,false,"offer_region_invalid")
                if (kind=="swipe" && (!rect.contains(args.optInt("x1"),args.optInt("y1")) || !rect.contains(args.optInt("x2"),args.optInt("y2"))))
                    return receipt(false,false,"offer_scroll_outside_viewer")
                if (kind=="tap") {
                    val control=args.optJSONArray("visual_offer_close") ?: args.optJSONArray("visual_offer_control")
                        ?: return receipt(false,false,"offer_control_missing")
                    val c=Rect(control.optInt(0),control.optInt(1),control.optInt(2),control.optInt(3))
                    val tab=args.optBoolean("visual_offer_tab") && !args.has("visual_offer_close") &&
                        args.optString("native_intent")=="OPEN_OFFER_SECTION" && c.width()<=w*.4 &&
                        GuidedSurface.readOnlyOfferTab(args.optString("target_text"),rect.top,rect.bottom,c.top,c.bottom)
                    val close=args.has("visual_offer_close") && !args.optBoolean("visual_offer_tab") && args.optString("native_intent")=="CLOSE_OFFER_VIEW" && c.width()<=w*.2
                    val expand=args.has("visual_offer_control") && args.optString("native_intent")=="OPEN_OFFER_SECTION" &&
                        !args.optBoolean("visual_offer_tab") && c.width()<=w*.55 &&
                        (GuidedSurface.readOnlyOfferExpansion(args.optString("target_text")) ||
                            args.optBoolean("visual_breakdown_row") && GuidedSurface.readOnlyBreakdownRow(args.optString("target_text")))
                    if (!(close || expand || tab) || !rect.contains(c) || c.height()>h*.1 ||
                        !c.contains(args.optInt("x"),args.optInt("y"))) return receipt(false,false,"offer_control_invalid")
                }
            }
            if (kind == "tap" || kind == "swipe") {
                // A swipe starting under another window is delivered to that window.
                val px = args.getInt(if (kind == "tap") "x" else "x1")
                val py = args.getInt(if (kind == "tap") "y" else "y1")
                // Occlusion is a window check. Keep the separate, uncapped
                // text-at-point commerce guard and the full guided page check.
                val current = snapshot(live = emptyList())
                if (pointCovered(current, px, py, target == null))
                    return obscuredReceipt(current, px, py, target == null)
                // The proposal's own label is the model's claim; also gate the
                // controls actually under the point, without the tree node cap.
                if (kind == "tap" && !args.has("visual_offer_ref")) {
                    val area = current.getInt("width").toLong() * current.getInt("height") * 2 / 5
                    if (CommerceControlPolicy.blockedControls(textsAt(applicationRoot(), px, py, area)))
                        return receipt(false, false, "prohibited_commerce_action")
                }
            }
            if (kind == "swipe" && args.optBoolean("guided")) {
                val width = expected.getInt("width")
                val height = expected.getInt("height")
                val y1 = args.getInt("y1")
                val y2 = args.getInt("y2")
                val cartScroll=args.optString("native_intent")=="SCROLL_CART_CONTENT"
                if (args.getInt("x1") != args.getInt("x2") || args.getInt("x1") !in width/8..width*7/8 ||
                    if(cartScroll) { !CartIsolationGuard.scroll(width,height,args.getInt("x1"),y1,y2) }
                    else { y2 < height*.08 || y1 > height*.94 || y1-y2 < height*.07 }) return receipt(false,false,"guided_scroll_bounds")
                val node = rebound?.live
                if (node != null) {
                    if (!node.refresh() || !node.isScrollable) return receipt(false,false,"target_changed")
                    val down = node.actionList.firstOrNull { it.id == AccessibilityNodeInfo.ACTION_SCROLL_FORWARD }
                        ?: node.actionList.firstOrNull { it.id == android.R.id.accessibilityActionScrollDown }
                        ?: return receipt(false,false,"scroll_unavailable")
                    inputLeaseFailure(taskId)?.let { return it }
                    val moved = node.performAction(down.id)
                    if (moved) dispatched += id
                    return receipt(moved,moved,if (moved) null else "scroll_unavailable")
                }
            }
            if (args.has("visual_cart_ref")) {
                val cartScroll=kind=="swipe" && args.optString("native_intent")=="SCROLL_CART_CONTENT"
                val cartTap=kind=="tap" && args.optString("native_intent") in setOf("SELECT_CART_ROW","DESELECT_CART_ROW")
                if (!(cartScroll || cartTap) || target!=null ||
                    lastGuidedFrame != (taskId to args.optString("visual_cart_ref"))) return receipt(false,false,"cart_image_stale")
                fun box(name:String): Rect? {
                    val a=args.optJSONArray(name) ?: return null
                    return if(a.length()==4) Rect(a.optInt(0),a.optInt(1),a.optInt(2),a.optInt(3)) else null
                }
                val row=box(if(cartScroll) "cart_content_bounds" else "cart_row_bounds") ?: return receipt(false,false,"cart_row_missing")
                val w=expected.optInt("width"); val h=expected.optInt("height")
                if (cartScroll) {
                    if(row.left<0 || row.right>w || row.top<h*.17 || row.bottom>h*.86 || row.height()<=0 ||
                        !row.contains(args.optInt("x1"),args.optInt("y1")) || !row.contains(args.optInt("x2"),args.optInt("y2")))
                        return receipt(false,false,"cart_scroll_invalid")
                } else {
                    val check=box("cart_checkbox_bounds") ?: return receipt(false,false,"cart_checkbox_missing")
                    if (row.left<0 || row.right>w || row.top<h*.08 || row.bottom>h*.87 || row.height()>h*.6 ||
                        !row.contains(check) || check.right>w*.15 || check.width()<w*.018 || check.width()>w*.09 ||
                        check.height()<=0 || check.width().toDouble()/check.height() !in .7..1.4 ||
                        !check.contains(args.optInt("x"),args.optInt("y"))) return receipt(false,false,"cart_checkbox_invalid")
                }
                val saved=lastGuidedPicture?.let { android.graphics.BitmapFactory.decodeFile(it.path) }
                    ?: return receipt(false,false,"cart_image_missing")
                val fresh=try { screenshot() } catch (_: Exception) { saved.recycle(); return receipt(false,false,"cart_image_unavailable") }
                val unchanged=try {
                    fun equal(region:Rect):Boolean {
                        var changed=0; var total=0
                        for(y in region.top until region.bottom step maxOf(1,region.height()/48)) {
                            for(x in region.left until region.right step maxOf(1,region.width()/64)) {
                                val a=saved.getPixel(x,y); val b=fresh.getPixel(x,y); total++
                                if(listOf(0,8,16).any { shift -> kotlin.math.abs((a shr shift and 255)-(b shr shift and 255))>16 }) changed++
                            }
                        }
                        return total>0 && changed.toDouble()/total<.02
                    }
                    saved.width==w && saved.height==h && fresh.width==w && fresh.height==h &&
                        equal(row) && equal(Rect(0,(h*.87).toInt(),w,(h*.96).toInt()))
                } finally { saved.recycle(); fresh.recycle() }
                val current=snapshot()
                if (!unchanged || !sameSurface(expected,current) || !GuidedSurface.isCart(current) ||
                    !GuidedSurface.canCapture(current) || pointCovered(current,args.optInt(if(cartScroll) "x1" else "x"),args.optInt(if(cartScroll) "y1" else "y"),true))
                    return receipt(false,false,"cart_image_changed")
                lastGuidedFrame=null
            }
            if (kind == "tap" && args.optBoolean("guided") && !args.has("visual_cart_ref") && args.optString("native_intent") in setOf("SELECT_CART_ROW","DESELECT_CART_ROW")) {
                val node = rebound?.live ?: return receipt(false,false,"cart_checkbox_missing")
                if (!node.refresh() || !node.isEnabled || !node.isVisibleToUser || !node.isClickable || !node.isCheckable ||
                    !CartIsolationGuard.checkbox(args.optString("native_intent"),node.isChecked,target?.opt("checked"),target?.optString("text").orEmpty()))
                    return receipt(false,false,"cart_checkbox_changed")
                inputLeaseFailure(taskId)?.let { return it }
                markDispatched(id)
                val result = node.performAction(AccessibilityNodeInfo.ACTION_CLICK)
                return receipt(result,result,if (result) null else "semantic_click_unavailable")
            }
            inputLeaseFailure(taskId)?.let { return it }
            if (searchControl || searchLaunch) {
                val current = snapshot(live = emptyList())
                if (bridge.owner != "AGENT" || bridge.ownerTask != taskId) return receipt(false, false, "manual_owner")
                if (!current.optBoolean("screenReady")) return receipt(false, false, "screen_not_ready")
                if (!sameSurface(expected, current)) return receipt(false, false, "page_state_changed")
                if (searchControl && !refreshSearchTarget(kind, requireNotNull(target), rebound?.live))
                    return receipt(false, false, "input_target_changed")
            }
            markDispatched(id)
            if (kind == "tap" && args.optBoolean("guided") && !args.has("visual_offer_close") && !args.has("visual_offer_control") && args.optString("native_intent") in setOf("OPEN_DISCOUNT_PANEL","OPEN_CART","OPEN_OFFER_SECTION","CLOSE_OFFER_VIEW","CLOSE_CART_SHEET","CLOSE_POPUP","RETURN_SEARCH_HOME")) {
                val node = rebound?.live ?: return receipt(false,false,"guided_target_unavailable")
                if (!node.refresh() || !node.isEnabled || !node.isVisibleToUser) return receipt(false,false,"guided_target_unavailable")
                if (!args.optBoolean("visual_entry")) {
                    val result = node.performAction(AccessibilityNodeInfo.ACTION_CLICK)
                    if (result && args.optString("native_intent") == "OPEN_CART")
                        cartTransition.sent(taskId, expected.optString("packageName"),expected.optInt("windowId",-1),android.os.SystemClock.elapsedRealtime())
                    return receipt(result,result,if (result) null else "semantic_click_unavailable")
                }
                val bounds = Rect().also { node.getBoundsInScreen(it) }
                val named = GuidedSurface.namedOfferChevron(node.text) || GuidedSurface.namedOfferChevron(node.contentDescription)
                val intent = args.optString("native_intent")
                val namedCart = GuidedSurface.namedCartControl(node.text) || GuidedSurface.namedCartControl(node.contentDescription)
                val w = expected.getInt("width")
                val h = expected.getInt("height")
                val offer = intent == "OPEN_DISCOUNT_PANEL" && named && bounds.left >= w*.7 && bounds.width() <= w*.10 && bounds.height() <= h*.06
                val cart = intent == "OPEN_CART" && namedCart && bounds.width() <= w*.29 && bounds.height() <= h*.10
                if (!(offer || cart) || node.isClickable || !bounds.contains(args.getInt("x"), args.getInt("y")))
                    return receipt(false,false,"guided_target_unavailable")
            }
            return when (kind) {
                "open_app", "open_link" -> {
                    val packages = args.getJSONArray("packages")
                    val pkg = (0 until packages.length()).map { packages.getString(it) }.firstOrNull {
                        it in shops && packageManager.getLaunchIntentForPackage(it) != null
                    } ?: return receipt(false, false, "app_not_installed")
                    val intent = if (kind == "open_link") Intent(Intent.ACTION_VIEW, android.net.Uri.parse(args.getString("url"))).setPackage(pkg)
                        else packageManager.getLaunchIntentForPackage(pkg)!!
                    intent.addFlags(ShopLaunch.flags(args.optBoolean("search_home"),kind))
                    startActivity(intent)
                    receipt(true, true)
                }
                "back" -> { val ok = performGlobalAction(GLOBAL_ACTION_BACK); receipt(ok, ok) }
                "type_text" -> {
                    val ok = rebound!!.live.setEditorText(args.getString("text"))
                    receipt(ok, ok)
                }
                else -> {
                    val path = Path()
                    var sent = false
                    val duration = if (kind == "tap") {
                        path.moveTo(args.getInt("x").toFloat(), args.getInt("y").toFloat()); 120L
                    } else {
                        path.moveTo(args.getInt("x1").toFloat(), args.getInt("y1").toFloat())
                        path.lineTo(args.getInt("x2").toFloat(), args.getInt("y2").toFloat()); args.optLong("duration_ms", 350)
                    }
                    if (kind == "swipe") scrollProbe.reset()
                    // A gesture accepted by the system but not confirmed in time may
                    // still have been delivered: report it as possibly sent.
                    val ok = withTimeoutOrNull(5000) { suspendCancellableCoroutine<Boolean> { continuation ->
                        sent = dispatchGesture(GestureDescription.Builder().addStroke(GestureDescription.StrokeDescription(path, 0, duration)).build(), object : GestureResultCallback() {
                            override fun onCompleted(gestureDescription: GestureDescription?) { if (continuation.isActive) continuation.resume(true) }
                            override fun onCancelled(gestureDescription: GestureDescription?) { if (continuation.isActive) continuation.resume(false) }
                        }, handler)
                        if (!sent && continuation.isActive) continuation.resume(false)
                    } } ?: false
                    if (ok && args.optBoolean("guided") && args.optString("native_intent") == "OPEN_CART")
                        cartTransition.sent(taskId,expected.optString("packageName"),expected.optInt("windowId",-1),android.os.SystemClock.elapsedRealtime())
                    receipt(ok, sent, if (ok) null else "gesture_not_confirmed")
                }
            }
        } finally { restoreControls() }
    }

    /** Refresh only the bound search control after the shared full-page read. */
    private fun refreshSearchTarget(kind: String, expected: JSONObject, node: AccessibilityNodeInfo?): Boolean {
        if (node == null || !node.refresh() || !node.isEnabled || !node.isVisibleToUser ||
            kind == "type_text" && !node.isEditable || node.isClickable != expected.optBoolean("clickable")) return false
        val box = Rect().also { node.getBoundsInScreen(it) }
        val current = JSONObject().put("text", listOfNotNull(node.text?.toString(), node.contentDescription?.toString())
            .distinct().joinToString(" ").take(300)).put("resourceId", node.viewIdResourceName)
            .put("className", node.className?.toString()).put("enabled", node.isEnabled)
            .put("bounds", JSONObject().put("left", box.left).put("top", box.top).put("right", box.right).put("bottom", box.bottom))
        return GuidedSurface.exactTarget(expected, current)
    }

    private fun markDispatched(id: String) {
        dispatched += id
        while (dispatched.size > 8192) dispatched.remove(dispatched.first())
    }

    private fun pointCovered(state: JSONObject, x: Int, y: Int, sameAppPopup: Boolean = false): Boolean {
        return ForegroundWindowPolicy.pointCovered(state.getInt("windowId"), x, y, inputWindows(state), allowSameAppPopups = sameAppPopup)
    }

    private fun inputWindows(state: JSONObject): List<InputWindow> {
        val visible = state.getJSONArray("windows")
        return (0 until visible.length()).map { index ->
            val win = visible.getJSONObject(index)
            val box = win.getJSONObject("bounds")
            InputWindow(win.getInt("id"), win.getInt("layer"), box.getInt("left"), box.getInt("top"),
                box.getInt("right"), box.getInt("bottom"), win.optInt("type"), if (win.isNull("package")) null else win.optString("package"))
        }
    }

    private fun obscuredReceipt(state: JSONObject, x: Int, y: Int, sameAppPopup: Boolean): JSONObject {
        val blockers = ForegroundWindowPolicy.blockingWindows(state.getInt("windowId"), x, y, inputWindows(state), sameAppPopup)
        val diagnostic = JSONObject().put("x", x).put("y", y).put("window_id", state.getInt("windowId"))
            .put("blocking_windows", JSONArray(blockers.map { win -> JSONObject().put("id", win.id).put("layer", win.layer)
                .put("type", win.type).put("package", win.packageName).put("own_overlay", win.packageName == packageName)
                .put("bounds", JSONArray(listOf(win.left, win.top, win.right, win.bottom))) }))
        return receipt(false, false, "input_point_obscured")
            .put("message", "目标位置被悬浮控件遮挡，请移开遮挡后重试。")
            .put("capture_diagnostics", JSONObject().put("input_occlusion", diagnostic).put("overlay", taskOverlay.diagnostics()))
    }

    private fun sameButton(a: JSONObject, b: JSONObject): Boolean =
        BoundButton.same(a, b)

    /** A generic read-only intent still needs independent local action semantics. */
    private suspend fun browseOfferReadonly(input:JSONObject,expected:JSONObject,task:String):JSONObject {
        val args=input.getJSONObject("args");val id=input.optString("request_id")
        if(input.optString("action")!="tap" || !args.optBoolean("guided") || input.optJSONObject("target")!=null ||
            args.has("visual_offer_ref") || args.has("visual_cart_ref") || args.has("visual_cart_offer_entry") ||
            expected.optString("packageName") !in guidedPackages(args.optString("platform")))
            return receipt(false,false,"readonly_offer_request_invalid")
        val proposal=ReadonlyOfferGuard.parse(args,expected.optInt("width"),expected.optInt("height"))
            ?:return receipt(false,false,"readonly_offer_proposal_invalid")
        val marker=expected.optJSONObject("readonlyOfferCapture")
        if(marker?.optString("frame_ref")!=proposal.frameRef || marker?.optString("handoff_id")!=proposal.handoffId ||
            lastGuidedFrame!=(task to proposal.frameRef) ||
            !readonlyOfferSession.permits(task,proposal.frameRef,proposal.handoffId,id))
            return receipt(false,false,"readonly_offer_capture_required")
        val saved=lastGuidedPicture?.takeIf { it.nameWithoutExtension=="screen-${proposal.frameRef}" }
            ?.let { android.graphics.BitmapFactory.decodeFile(it.path) }
            ?:return receipt(false,false,"readonly_offer_image_missing")
        hideControls()
        try {
            if (!awaitControlsHidden()) return overlayHiddenFailure()
            val bridge=(application as MobileApplication).controller.bridge
            fun permitted(state:JSONObject)=!taskOverlay.inputActive && bridge.owner=="AGENT" && bridge.ownerTask==task &&
                state.optString("packageName") in guidedPackages(args.optString("platform")) &&
                sameSurface(expected,state) && GuidedSurface.sameCaptureContent(expected,state) &&
                GuidedSurface.captureFailure(state,readonlyOfferHandoff=true)==null
            if(!permitted(snapshot()) || saved.width!=expected.optInt("width") || saved.height!=expected.optInt("height"))
                return receipt(false,false,"page_state_changed")
            val originalRows=withContext(Dispatchers.IO) { bridge.imageText(saved) }
            val original=ReadonlyOfferGuard.find(expected,originalRows,proposal)
                ?:return receipt(false,false,"readonly_offer_target_unproven")
            val fresh=screenshot()
            val freshRows:JSONArray;val stable:Boolean
            try {
                freshRows=withContext(Dispatchers.IO) { bridge.imageText(fresh) }
                fun matches(box:List<Int>):Boolean {
                    val left=box[0];val top=box[1];val w=box[2]-left;val h=box[3]-top
                    return SkuImageGuard.compare(w,h,0,h,
                        { x,y -> saved.getPixel(left+x,top+y) },{ x,y -> fresh.getPixel(left+x,top+y) }).stable
                }
                stable=saved.width==fresh.width && saved.height==fresh.height &&
                    matches(proposal.contextBounds) && matches(proposal.bounds)
            } finally { fresh.recycle() }
            val current=snapshot();val x=(proposal.bounds[0]+proposal.bounds[2])/2;val y=(proposal.bounds[1]+proposal.bounds[3])/2
            val proof=ReadonlyOfferGuard.find(current,freshRows,proposal)
            if(!permitted(current) || !stable || proof!=original || lastGuidedFrame!=(task to proposal.frameRef) ||
                !readonlyOfferSession.permits(task,proposal.frameRef,proposal.handoffId,id) || id in dispatched || pointCovered(current,x,y,true))
                return receipt(false,false,"readonly_offer_image_changed")
            // Recheck the live tree without the snapshot node cap before input.
            if(CommerceControlPolicy.blockedControls(textsAt(applicationRoot(),x,y,saved.width.toLong()*saved.height)))
                return receipt(false,false,"prohibited_commerce_action")
            val target=original.targetRef?.let { ref -> nodes(applicationRoot()).singleOrNull { it.json.optString("ref")==ref } }
            if(original.targetRef!=null) {
                val bound=current.getJSONArray("targets").let { rows ->
                    (0 until rows.length()).map(rows::getJSONObject).singleOrNull { it.optString("ref")==original.targetRef }
                }
                if(bound==null || target==null || !target.live.isEnabled || !GuidedSurface.exactTarget(bound,target.json))
                    return receipt(false,false,"target_changed")
            }
            inputLeaseFailure(task)?.let { return it }
            if(!readonlyOfferSession.consume(task,proposal.frameRef,proposal.handoffId,id))
                return receipt(false,false,"readonly_offer_budget_exhausted")
            markDispatched(id);lastGuidedFrame=null
            if(target?.live?.isClickable==true) {
                val accepted=target.live.performAction(AccessibilityNodeInfo.ACTION_CLICK)
                return receipt(accepted,accepted,if(accepted)null else "readonly_offer_click_unconfirmed")
            }
            var sent=false
            val path=Path().apply { moveTo(x.toFloat(),y.toFloat()) }
            val accepted=withTimeoutOrNull(5000) { suspendCancellableCoroutine<Boolean> { continuation ->
                sent=dispatchGesture(GestureDescription.Builder().addStroke(GestureDescription.StrokeDescription(path,0,100)).build(),
                    object:GestureResultCallback(){
                        override fun onCompleted(gestureDescription:GestureDescription?){if(continuation.isActive)continuation.resume(true)}
                        override fun onCancelled(gestureDescription:GestureDescription?){if(continuation.isActive)continuation.resume(false)}
                    },handler)
                if(!sent&&continuation.isActive)continuation.resume(false)
            } }?:false
            return receipt(accepted,sent,if(accepted)null else "readonly_offer_effect_unconfirmed")
        } finally { saved.recycle();restoreControls() }
    }

    /**
     * One vertical swipe inside an offer popup that exposes no native nodes (0.6.1 JD:
     * "可再享优惠" was never scrolled). Bound to the latest read-only capture like a
     * read-only tap; the swipe starts and ends inside the captured offer region,
     * never on a commerce control, and has its own small budget.
     */
    private suspend fun scrollOfferReadonly(input:JSONObject,expected:JSONObject,task:String):JSONObject {
        val args=input.getJSONObject("args");val id=input.optString("request_id")
        val spec=args.optJSONObject("readonly_offer")?:return receipt(false,false,"readonly_offer_proposal_invalid")
        val ref=spec.optString("frame_ref");val handoff=spec.optString("handoff_id")
        val box=spec.optJSONArray("bounds")?.let { a -> (0 until a.length()).map { a.optInt(it) } }.orEmpty()
        val w=expected.optInt("width");val h=expected.optInt("height")
        val x1=args.optInt("x1");val y1=args.optInt("y1");val x2=args.optInt("x2");val y2=args.optInt("y2")
        if(input.optString("action")!="swipe" || !args.optBoolean("guided") || input.optJSONObject("target")!=null ||
            !Regex("[a-f0-9]{32}").matches(ref) || !Regex("[a-f0-9]{32}").matches(handoff) || box.size!=4 ||
            box[0]<0 || box[1]<h*.12 || box[2]>w || box[3]>h || box[2]-box[0]<w*.3 || box[3]-box[1]<h*.15 ||
            x1!=x2 || x1 !in box[0]..box[2] || y1 !in box[1]..box[3] || y2 !in box[1]..box[3] || y1-y2<h*.1 ||
            expected.optString("packageName") !in guidedPackages(args.optString("platform")))
            return receipt(false,false,"readonly_offer_request_invalid")
        val marker=expected.optJSONObject("readonlyOfferCapture")
        if(marker?.optString("frame_ref")!=ref || marker.optString("handoff_id")!=handoff ||
            lastGuidedFrame!=(task to ref) || !readonlyOfferSession.permitsScroll(task,ref,handoff,id) || id in dispatched)
            return receipt(false,false,"readonly_offer_capture_required")
        hideControls()
        try {
            if (!awaitControlsHidden()) return overlayHiddenFailure()
            val bridge=(application as MobileApplication).controller.bridge
            val current=snapshot()
            if(taskOverlay.inputActive || bridge.owner!="AGENT" || bridge.ownerTask!=task ||
                current.optString("packageName") !in guidedPackages(args.optString("platform")) ||
                !sameSurface(expected,current) || !GuidedSurface.sameCaptureContent(expected,current) ||
                GuidedSurface.captureFailure(current,readonlyOfferHandoff=true)!=null)
                return receipt(false,false,"page_state_changed")
            if(CommerceControlPolicy.blockedControls(textsAt(applicationRoot(),x1,y1,w.toLong()*h)) ||
                pointCovered(current,x1,y1,true))
                return receipt(false,false,"prohibited_commerce_action")
            inputLeaseFailure(task)?.let { return it }
            if(!readonlyOfferSession.consumeScroll(task,ref,handoff,id))
                return receipt(false,false,"readonly_offer_budget_exhausted")
            markDispatched(id);lastGuidedFrame=null;scrollProbe.reset()
            var sent=false
            val path=Path().apply { moveTo(x1.toFloat(),y1.toFloat());lineTo(x2.toFloat(),y2.toFloat()) }
            val accepted=withTimeoutOrNull(5000) { suspendCancellableCoroutine<Boolean> { continuation ->
                sent=dispatchGesture(GestureDescription.Builder().addStroke(GestureDescription.StrokeDescription(path,0,
                    args.optLong("duration_ms",410).coerceIn(250,800))).build(),
                    object:GestureResultCallback(){
                        override fun onCompleted(gestureDescription:GestureDescription?){if(continuation.isActive)continuation.resume(true)}
                        override fun onCancelled(gestureDescription:GestureDescription?){if(continuation.isActive)continuation.resume(false)}
                    },handler)
                if(!sent&&continuation.isActive)continuation.resume(false)
            } }?:false
            return receipt(accepted,sent,if(accepted)null else "gesture_not_confirmed")
        } finally { restoreControls() }
    }

    /** A cart amount-sheet row is readable only while both saved and fresh pixels prove it. */
    private suspend fun expandCartDiscount(input:JSONObject,expected:JSONObject,task:String):JSONObject {
        val args=input.getJSONObject("args");val ref=args.optString("visual_offer_ref");val id=input.optString("request_id")
        if(input.optString("action")!="tap" || !args.optBoolean("guided") || input.optJSONObject("target")!=null ||
            expected.optString("packageName")!="com.taobao.taobao" || lastGuidedFrame!=(task to ref))
            return receipt(false,false,"cart_discount_image_mismatch")
        val bounds=args.optJSONArray("offer_bounds")?:return receipt(false,false,"offer_region_missing")
        if(bounds.length()!=4||(0..3).any { bounds.opt(it) !is Int })return receipt(false,false,"offer_region_invalid")
        val viewer=(0..3).map(bounds::getInt)
        val saved=lastGuidedPicture?.let { android.graphics.BitmapFactory.decodeFile(it.path) }
            ?:return receipt(false,false,"cart_discount_image_missing")
        hideControls()
        try {
            if (!awaitControlsHidden()) return overlayHiddenFailure()
            val bridge=(application as MobileApplication).controller.bridge
            fun permitted(state:JSONObject)=!taskOverlay.inputActive&&bridge.owner=="AGENT"&&bridge.ownerTask==task&&
                state.optString("packageName")=="com.taobao.taobao"&&sameSurface(expected,state)&&
                GuidedSurface.captureFailure(state,cartHandoff=true,confirmedCart=true)==null
            if(!permitted(snapshot()))return receipt(false,false,"page_state_changed")
            val original=CartAmountSection.find(withContext(Dispatchers.IO){bridge.imageText(saved)},saved.width,saved.height,viewer)
                ?:return receipt(false,false,"cart_discount_section_unavailable")
            if(!CartAmountSection.matches(original,args))return receipt(false,false,"cart_discount_image_mismatch")
            val fresh=screenshot()
            val proof:CartAmountSection.Proof?;val unchanged:Boolean
            try {
                proof=CartAmountSection.find(withContext(Dispatchers.IO){bridge.imageText(fresh)},fresh.width,fresh.height,viewer)
                unchanged=saved.width==fresh.width&&saved.height==fresh.height&&
                    SkuImageGuard.compare(saved.width,saved.height,viewer[1],viewer[3],saved::getPixel,fresh::getPixel).stable
            } finally { fresh.recycle() }
            val current=snapshot();val button=original.button
            if(!permitted(current)||!unchanged||lastGuidedFrame!=(task to ref)||id in dispatched||proof!=original||
                pointCovered(current,button.x,button.y,true))return receipt(false,false,"cart_discount_image_changed")
            if(CommerceControlPolicy.blockedControls(textsAt(applicationRoot(),button.x,button.y,saved.width.toLong()*saved.height*2/5)))
                return receipt(false,false,"prohibited_commerce_action")
            inputLeaseFailure(task)?.let { return it }
            markDispatched(id);lastGuidedFrame=null
            var sent=false
            val path=Path().apply { moveTo(button.x.toFloat(),button.y.toFloat()) }
            val accepted=withTimeoutOrNull(5000) { suspendCancellableCoroutine<Boolean> { continuation ->
                sent=dispatchGesture(GestureDescription.Builder().addStroke(GestureDescription.StrokeDescription(path,0,100)).build(),
                    object:GestureResultCallback(){
                        override fun onCompleted(gestureDescription:GestureDescription?){if(continuation.isActive)continuation.resume(true)}
                        override fun onCancelled(gestureDescription:GestureDescription?){if(continuation.isActive)continuation.resume(false)}
                    },handler)
                if(!sent&&continuation.isActive)continuation.resume(false)
            } }?:false
            return receipt(accepted,sent,if(accepted)null else "cart_discount_not_confirmed")
        } finally { saved.recycle();restoreControls() }
    }

    /** Reprove a cart details link independently of the opaque accessibility tree. */
    private suspend fun openCartOffer(input: JSONObject, expected: JSONObject, task: String): JSONObject {
        val args=input.getJSONObject("args");val ref=args.optString("visual_offer_ref");val id=input.optString("request_id")
        val diagnostic=JSONObject()
        fun recorded(ok:Boolean,sent:Boolean,error:String?=null,reason:String?=error):JSONObject {
            diagnostic.put("reason",reason ?: "accepted")
            return receipt(ok,sent,error).put("capture_diagnostics",JSONObject().put("cart_offer",diagnostic))
        }
        if(input.optString("action")!="tap" || !args.optBoolean("guided") || input.optJSONObject("target")!=null ||
            args.optString("native_intent")!="OPEN_DISCOUNT_PANEL" || lastGuidedFrame!=(task to ref))
            return recorded(false,false,"cart_offer_image_mismatch","request_contract")
        val saved=lastGuidedPicture?.let { android.graphics.BitmapFactory.decodeFile(it.path) }
            ?: return recorded(false,false,"cart_offer_image_missing")
        hideControls()
        try {
            if (!awaitControlsHidden()) return overlayHiddenFailure()
            val bridge=(application as MobileApplication).controller.bridge
            fun permission(state:JSONObject):JSONObject {
                val failure=GuidedSurface.captureFailure(state,cartHandoff=true,confirmedCart=true)
                val checks=JSONObject().put("owner_match",bridge.owner=="AGENT").put("task_match",bridge.ownerTask==task)
                    .put("package_allowed",state.optString("packageName") in guidedPackages(args.optString("platform")))
                    .put("surface_match",sameSurface(expected,state)).put("capture_failure",failure ?: JSONObject.NULL)
                checks.put("input_inactive", !taskOverlay.inputActive)
                checks.put("permitted",checks.getBoolean("input_inactive") && checks.getBoolean("owner_match") && checks.getBoolean("task_match") &&
                    checks.getBoolean("package_allowed") && checks.getBoolean("surface_match") && failure==null)
                if(!checks.getBoolean("surface_match")) checks.put("surface_changed",JSONArray(
                    listOf("observerEpoch","packageName","windowId","width","height").filter { expected.opt(it)!=state.opt(it) }))
                return checks
            }
            val initial=permission(snapshot(guidedPackages(args.optString("platform"))))
            diagnostic.put("initial_permission",initial)
            if(!initial.getBoolean("permitted"))return recorded(false,false,"page_state_changed","initial_permission")
            val originalRead=withContext(Dispatchers.IO){bridge.cartOfferText(saved,expected.optString("packageName"))}
            diagnostic.put("saved_footer_ocr",originalRead.optJSONObject("footer_ocr"))
            val originalFinding=CartOfferEntry.inspect(originalRead.getJSONArray("records"),saved.width,saved.height,expected.optString("packageName"))
            diagnostic.put("saved_proof_reason",originalFinding.reason)
            val original=originalFinding.proof ?: return recorded(false,false,"cart_offer_entry_unavailable",originalFinding.reason)
            val button=original.button
            fun proof(value:CartOfferEntry.Proof?):Any = value?.let { JSONObject()
                .put("label",it.button.label).put("operation",it.button.operation)
                .put("bounds",JSONArray(listOf(it.button.left,it.button.top,it.button.right,it.button.bottom)))
                .put("checkout",JSONArray(it.checkout)) } ?: JSONObject.NULL
            diagnostic.put("saved_proof",proof(original))
            if(args.optString("target_text")!=button.label ||
                args.optJSONArray("visual_cart_offer_entry")?.toString()!=JSONArray(listOf(button.left,button.top,button.right,button.bottom)).toString() ||
                args.optJSONArray("cart_checkout_bounds")?.toString()!=JSONArray(original.checkout).toString() ||
                args.optInt("x",-1)!=button.x || args.optInt("y",-1)!=button.y)
                return recorded(false,false,"cart_offer_image_mismatch","proposal_mismatch")
            val fresh=screenshot()
            val verified:CartOfferEntry.Proof?
            val comparison:SkuImageGuard.Result
            val sameSize:Boolean
            val top=(saved.height*.85).toInt();val bottom=(saved.height*.985).toInt()
            try {
                val freshRead=withContext(Dispatchers.IO){bridge.cartOfferText(fresh,expected.optString("packageName"))}
                diagnostic.put("fresh_footer_ocr",freshRead.optJSONObject("footer_ocr"))
                val finding=CartOfferEntry.inspect(freshRead.getJSONArray("records"),fresh.width,fresh.height,expected.optString("packageName"))
                verified=finding.proof
                diagnostic.put("fresh_proof_reason",finding.reason).put("fresh_proof",proof(verified))
                sameSize=saved.width==fresh.width && saved.height==fresh.height
                comparison=if(sameSize) SkuImageGuard.compare(saved.width,saved.height,top,bottom,saved::getPixel,fresh::getPixel)
                    else SkuImageGuard.Result(false,0,0,0,0)
                diagnostic.put("saved_size",JSONArray(listOf(saved.width,saved.height)))
                    .put("fresh_size",JSONArray(listOf(fresh.width,fresh.height)))
            } finally { fresh.recycle() }
            val current=snapshot(guidedPackages(args.optString("platform")))
            val permission=permission(current)
            val unchanged=sameSize && comparison.stable
            val frameMatch=lastGuidedFrame==(task to ref)
            val duplicate=id in dispatched
            val buttonSupported=SkuImageGuard.sameButton(button,verified?.button,saved.width,saved.height)
            val checkoutEqual=SkuImageGuard.sameBox(original.checkout,verified?.checkout,saved.width,saved.height)
            val covered=pointCovered(current,button.x,button.y,true)
            diagnostic.put("permission",permission).put("permitted",permission.getBoolean("permitted"))
                .put("size_match",sameSize).put("pixels_stable",comparison.stable).put("unchanged",unchanged)
                .put("pixels",JSONObject().put("bounds",JSONArray(listOf(0,top,saved.width,bottom)))
                    .put("samples",comparison.samples).put("changed",comparison.changed)
                    .put("accent_changed",comparison.accentChanged).put("max_tile_changes",comparison.maxTileChanges))
                .put("frame_match",frameMatch).put("duplicate_request",duplicate).put("button_supported",buttonSupported)
                .put("checkout_equal",checkoutEqual).put("point_covered",covered).put("point",JSONArray(listOf(button.x,button.y)))
            if(covered) {
                val windows=current.optJSONArray("windows") ?: JSONArray()
                diagnostic.put("window_id",current.optInt("windowId")).put("point_windows",JSONArray(
                    (0 until windows.length()).map { windows.getJSONObject(it) }.filter { window ->
                        val b=window.optJSONObject("bounds")
                        b!=null && button.x>=b.optInt("left") && button.x<b.optInt("right") &&
                            button.y>=b.optInt("top") && button.y<b.optInt("bottom")
                    }.take(8).map { window -> JSONObject().put("id",window.optInt("id")).put("layer",window.optInt("layer"))
                        .put("type",window.optInt("type")).put("package",window.opt("package"))
                        .put("bounds",window.optJSONObject("bounds")) }))
            }
            val rejected=when {
                !permission.getBoolean("permitted") -> "permission_changed"
                !unchanged -> if(!sameSize) "image_size_changed" else "footer_pixels_changed"
                !frameMatch -> "frame_changed"
                duplicate -> "request_already_sent"
                !buttonSupported -> "button_changed"
                !checkoutEqual -> "checkout_changed"
                covered -> "point_obscured"
                else -> null
            }
            if(rejected!=null)return recorded(false,false,"cart_offer_image_changed",rejected)
            if(CommerceControlPolicy.blockedControls(textsAt(applicationRoot(),button.x,button.y,saved.width.toLong()*saved.height*2/5)))
                return recorded(false,false,"prohibited_commerce_action")
            inputLeaseFailure(task)?.let { return it }
            markDispatched(id)
            lastGuidedFrame=null
            var sent=false
            val path=Path().apply { moveTo(button.x.toFloat(),button.y.toFloat()) }
            val accepted=withTimeoutOrNull(5000) { suspendCancellableCoroutine<Boolean> { continuation ->
                sent=dispatchGesture(GestureDescription.Builder().addStroke(GestureDescription.StrokeDescription(path,0,100)).build(),
                    object:GestureResultCallback(){
                        override fun onCompleted(gestureDescription:GestureDescription?){if(continuation.isActive)continuation.resume(true)}
                        override fun onCancelled(gestureDescription:GestureDescription?){if(continuation.isActive)continuation.resume(false)}
                    },handler)
                if(!sent && continuation.isActive)continuation.resume(false)
            } } ?: false
            return recorded(accepted,sent,if(accepted)null else "gesture_not_confirmed")
        } finally { saved.recycle();restoreControls() }
    }

    /** Dismiss a freshly verified success sheet without following its checkout-labelled CTA. */
    private suspend fun closeCartReceipt(input: JSONObject, expected: JSONObject, task: String): JSONObject {
        val args=input.getJSONObject("args");val ref=args.optString("visual_receipt_ref");val id=input.optString("request_id")
        if(input.optString("action")!="tap" || !args.optBoolean("guided") || expected.optString("packageName")!="com.jingdong.app.mall" ||
            lastGuidedFrame!=(task to ref))return receipt(false,false,"receipt_image_mismatch")
        val saved=lastGuidedPicture?.let { android.graphics.BitmapFactory.decodeFile(it.path) }
            ?: return receipt(false,false,"receipt_image_missing")
        hideControls()
        try {
            if (!awaitControlsHidden()) return overlayHiddenFailure()
            val bridge=(application as MobileApplication).controller.bridge
            val before=snapshot(guidedPackages(args.optString("platform")))
            if(bridge.owner!="AGENT" || bridge.ownerTask!=task || !sameSurface(expected,before) ||
                GuidedSurface.captureFailure(before,selectedHandoff=true)!=null)return receipt(false,false,"page_state_changed")
            val original=CartReceiptClose.find(withContext(Dispatchers.IO){bridge.imageText(saved)},saved.width,saved.height)
                ?: return receipt(false,false,"receipt_close_unavailable")
            val box=args.optJSONArray("receipt_close_bounds")
            if(box==null || box.toString()!=JSONArray(listOf(original.left,original.top,original.right,original.bottom)).toString() ||
                args.optInt("x")!=original.x || args.optInt("y")!=original.y)return receipt(false,false,"receipt_image_mismatch")
            val fresh=screenshot()
            val verified=try { CartReceiptClose.find(withContext(Dispatchers.IO){bridge.imageText(fresh)},fresh.width,fresh.height) }
                finally { fresh.recycle() }
            val current=snapshot(guidedPackages(args.optString("platform")))
            if(bridge.owner!="AGENT" || bridge.ownerTask!=task || lastGuidedFrame!=(task to ref) || id in dispatched ||
                !sameSurface(expected,current) || GuidedSurface.captureFailure(current,selectedHandoff=true)!=null ||
                !SkuImageGuard.sameButton(original,verified,saved.width,saved.height) || pointCovered(current,original.x,original.y,true))
                return receipt(false,false,"receipt_image_changed")
            if(CommerceControlPolicy.blockedControls(textsAt(applicationRoot(),original.x,original.y,saved.width.toLong()*saved.height*2/5)))
                return receipt(false,false,"prohibited_commerce_action")
            inputLeaseFailure(task)?.let { return it }
            markDispatched(id)
            var sent=false
            val path=Path().apply { moveTo(original.x.toFloat(),original.y.toFloat()) }
            val accepted=withTimeoutOrNull(5000) { suspendCancellableCoroutine<Boolean> { continuation ->
                sent=dispatchGesture(GestureDescription.Builder().addStroke(GestureDescription.StrokeDescription(path,0,100)).build(),
                    object:GestureResultCallback(){
                        override fun onCompleted(gestureDescription:GestureDescription?){if(continuation.isActive)continuation.resume(true)}
                        override fun onCancelled(gestureDescription:GestureDescription?){if(continuation.isActive)continuation.resume(false)}
                    },handler)
                if(!sent && continuation.isActive)continuation.resume(false)
            } } ?: false
            return receipt(accepted,sent,if(accepted)null else "gesture_not_confirmed")
        } finally { saved.recycle();restoreControls() }
    }

    suspend fun bindSelectedSku(input: JSONObject, owner: String, ownerTask: String?): JSONObject {
        if (taskOverlay.inputActive) return overlayInputFailure()
        check(Looper.myLooper() == Looper.getMainLooper())
        val task=input.optString("task_id");val ref=input.optString("frame_ref");val handoff=input.optString("handoff")
        if (owner!="AGENT" || ownerTask!=task) return receipt(false,false,"manual_owner")
        if (!Regex("[a-f0-9]{32}").matches(handoff) || lastGuidedFrame != (task to ref))
            return receipt(false,false,"selection_image_mismatch")
        val expected=input.optJSONObject("expected") ?: return receipt(false,false,"selection_image_mismatch")
        val current=snapshot(guidedPackages(input.optString("platform")))
        if (!sameSurface(expected,current) || current.optString("packageName") !in guidedPackages(input.optString("platform")) ||
            GuidedSurface.captureFailure(current,selectedHandoff=true)!=null)
            return receipt(false,false,"selection_window_changed")
        val file=lastGuidedPicture?.takeIf { it.nameWithoutExtension=="screen-$ref" }
            ?: return receipt(false,false,"selection_image_missing")
        val bitmap=android.graphics.BitmapFactory.decodeFile(file.path) ?: return receipt(false,false,"selection_image_missing")
        try {
            val bridge=(application as MobileApplication).controller.bridge
            val rows=withContext(Dispatchers.IO) { bridge.imageText(bitmap) }
            inputLeaseFailure(task)?.let { return it }
            if (bridge.owner!="AGENT" || bridge.ownerTask!=task || lastGuidedFrame != (task to ref))
                return receipt(false,false,"selection_image_mismatch")
            val button=ModelSkuAction.bind(input.optJSONObject("candidate") ?: JSONObject(),ref,bitmap.width,bitmap.height,rows,
                current.optBoolean("skuOpenedForPurchase")) ?: return receipt(false,false,"selection_model_action_unsafe")
            visualSkuFrame=VisualSkuFrame(task,ref,current.optString("packageName"),current.optInt("windowId"),button,
                VisualSkuAdd.contentKey(rows,bitmap.height),VisualSkuAdd.contentTop(rows,bitmap.width,bitmap.height),handoff)
            return JSONObject().put("ok",true).put("selectedSkuAdd",button.json())
        } finally { bitmap.recycle() }
    }

    /** Both deterministic and model-located controls require an unchanged saved selection image. */
    private suspend fun visualSkuTap(input: JSONObject, expected: JSONObject, taskId: String): JSONObject {
        val args = input.getJSONObject("args")
        val proof = visualSkuFrame ?: return receipt(false,false,"selection_image_missing")
        val id = input.optString("request_id")
        if (input.optString("action") != "tap" || args.optString("native_intent") != SelectedSkuCart.intent ||
            !args.optBoolean("guided") || !proof.matches(taskId,input,expected) ||
            lastGuidedFrame != (taskId to proof.ref)) return receipt(false,false,"selection_image_mismatch")
        hideControls()
        try {
            if (!awaitControlsHidden()) return overlayHiddenFailure()
            awaitQuiet(600)
            val bridge = (application as MobileApplication).controller.bridge
            val allowed = guidedPackages(args.optString("platform"))
            var current = snapshot(allowed)
            fun refused(state: JSONObject): JSONObject? {
                val reason = when {
                    taskOverlay.inputActive -> "overlay_input_active"
                    bridge.owner != "AGENT" || bridge.ownerTask != taskId -> "manual_owner"
                    id in dispatched -> "action_already_sent"
                    state.optString("packageName") !in allowed -> "unsupported_foreground"
                    !sameSurface(expected,state) -> "selection_window_changed"
                    GuidedSurface.captureFailure(state,selectedHandoff=true) != null -> GuidedSurface.captureFailure(state,selectedHandoff=true)
                    pointCovered(state,proof.button.x,proof.button.y,true) -> "selection_point_obscured"
                    else -> null
                }
                return reason?.let { receipt(false,false,it).put("detail",JSONObject()
                    .put("window",state.optInt("windowId")).put("expected_window",expected.optInt("windowId"))
                    .put("windows",state.optJSONArray("windows")).put("package",state.optString("packageName"))
                    .put("progressOverlay",state.optJSONObject("progressOverlay"))) }
            }
            refused(current)?.let { return it }
            val bitmap = screenshot()
            val saved=lastGuidedPicture?.let { android.graphics.BitmapFactory.decodeFile(it.path) }
            val comparison = try {
                val rows=withContext(Dispatchers.IO) { bridge.imageText(bitmap) }
                val button=VisualSkuAdd.find(rows,current.optInt("width"),current.optInt("height"),current.optBoolean("skuOpenedForAdd"),current.optBoolean("skuOpenedForPurchase"))
                val sameButton=if(proof.button.modelLocated)
                    ModelSkuAction.stillSafe(proof.button,rows,current.optBoolean("skuOpenedForPurchase"),bitmap.height)
                    else SkuImageGuard.sameButton(proof.button,button,bitmap.width,bitmap.height)
                val pixels=if(saved!=null && saved.width==bitmap.width && saved.height==bitmap.height)
                    SkuImageGuard.compare(bitmap.width,bitmap.height,proof.contentTop,
                        minOf(bitmap.height,(proof.button.bottom+bitmap.height*.02).toInt()),saved::getPixel,bitmap::getPixel)
                    else SkuImageGuard.Result(false,0,0,0,0)
                JSONObject().put("button_supported",sameButton).put("content_top",proof.contentTop)
                    .put("samples",pixels.samples).put("changed",pixels.changed).put("accent_changed",pixels.accentChanged)
                    .put("max_tile_changes",pixels.maxTileChanges).put("pixels_stable",pixels.stable)
            } finally { saved?.recycle();bitmap.recycle() }
            if (!comparison.getBoolean("button_supported") || !comparison.getBoolean("pixels_stable"))
                return receipt(false,false,"selection_image_changed").put("detail",comparison)
            current = snapshot(allowed)
            refused(current)?.let { return it }
            val nativeLabels = textsAt(applicationRoot(),proof.button.x,proof.button.y,
                current.getInt("width").toLong()*current.getInt("height")*2/5)
            if (nativeLabels.any { !SelectedSkuCart.isAdd(it) && CommerceControlPolicy.blockedControls(listOf(it)) })
                return receipt(false,false,"prohibited_commerce_action")
            val sequence = transientTexts.sequence
            inputLeaseFailure(taskId)?.let { return it }
            markDispatched(id)
            visualSkuFrame = null; skuFrame = null; skuAddMode.clear()
            var sent = false
            val path = Path().apply { moveTo(proof.button.x.toFloat(),proof.button.y.toFloat()) }
            val ok = withTimeoutOrNull(5000) { suspendCancellableCoroutine<Boolean> { continuation ->
                sent = dispatchGesture(GestureDescription.Builder().addStroke(GestureDescription.StrokeDescription(path,0,120)).build(),
                    object : GestureResultCallback() {
                        override fun onCompleted(gestureDescription: GestureDescription?) { if (continuation.isActive) continuation.resume(true) }
                        override fun onCancelled(gestureDescription: GestureDescription?) { if (continuation.isActive) continuation.resume(false) }
                    },handler)
                if (sent) {
                    skuClick = SkuClick(taskId,args.getString("selected_sku_handoff"),proof.pkg,sequence,android.os.SystemClock.elapsedRealtime())
                    if (proof.button.operation == "entry") skuAddMode.clicked(proof.pkg,listOf("加入购物车"),android.os.SystemClock.elapsedRealtime())
                }
                if (!sent && continuation.isActive) continuation.resume(false)
            } } ?: false
            return receipt(ok,sent,if (ok) null else "gesture_not_confirmed")
        } finally { restoreControls() }
    }

    /** A direct ACTION_CLICK on a verified node. No gesture can be issued by this path. */
    private suspend fun boundCartTap(input: JSONObject, expected: JSONObject, taskId: String, adding: Boolean): JSONObject {
        val args = input.getJSONObject("args")
        val intent = if (adding) SelectedSkuCart.intent else "OPEN_CART"
        if (input.optString("action") != "tap" || args.optString("native_intent") != intent ||
            !args.optBoolean("guided") || args.optBoolean("visual_entry")) return receipt(false, false, "guided_target_unavailable")
        val target = input.optJSONObject("target") ?: return receipt(false, false, "guided_target_unavailable")
        val ref = target.optString("ref")
        val allowed = guidedPackages(args.optString("platform"))
        if (ref.isBlank() || args.optString("target_id") != ref || expected.optString("packageName") !in allowed)
            return receipt(false, false, "guided_target_unavailable")
        val id = input.getString("request_id")
        hideControls()
        try {
            if (!awaitControlsHidden()) return overlayHiddenFailure()
            val bridge = (application as MobileApplication).controller.bridge
            if (bridge.owner != "AGENT" || bridge.ownerTask != taskId) return receipt(false, false, "manual_owner")
            if (id in dispatched) return receipt(false, false, "action_already_sent")
            val root = applicationRoot() ?: return receipt(false, false, "page_state_changed")
            val pkg = root.packageName?.toString().orEmpty()
            if (!screenReady() || pkg !in allowed) return receipt(false, false, "page_state_changed")
            val live = nodes(root)
            val state = snapshot(allowed, root, live)
            if (!sameSurface(expected, state) || GuidedSurface.protectedShop(state)) return receipt(false, false, "page_state_changed")
            val node = live.singleOrNull { sameButton(it.json, target) }?.live ?: return receipt(false, false, "target_changed")
            if (!node.refresh() || !node.isClickable || !node.isEnabled || !node.isVisibleToUser || node.isEditable ||
                node.windowId != root.windowId || node.packageName?.toString() != pkg) return receipt(false, false, "target_changed")
            val actual = listOfNotNull(node.text?.toString(), node.contentDescription?.toString()).distinct().joinToString(" ").take(300)
            if (actual != target.optString("text")) return receipt(false, false, "target_changed")
            if (adding) {
                val choice = SelectedSku.from(state)
                if (choice == null || choice != SelectedSku.from(expected) || choice.targetRef != ref ||
                    skuFrame?.matches(taskId, input, choice, state) != true ||
                    lastGuidedFrame != (taskId to args.optString("selected_sku_frame")))
                    return receipt(false, false, "selected_sku_changed")
            } else if (!GuidedSurface.namedCartControl(actual) || !GuidedSurface.permits("tap", intent, state, expected, packageName,
                           shop = true, boundNavigationTarget = true)) return receipt(false, false, "guided_target_unavailable")
            val box = Rect().also { node.getBoundsInScreen(it) }
            val x = box.centerX()
            val y = box.centerY()
            if (x != args.optInt("x", -1) || y != args.optInt("y", -1) || pointCovered(state, x, y))
                return receipt(false, false, "input_point_obscured")
            if (blockedBoundControl(root, node, x, y, adding)) return receipt(false, false, "prohibited_commerce_action")

            val now = android.os.SystemClock.elapsedRealtime()
            val before = transientTexts.sequence
            inputLeaseFailure(taskId)?.let { return it }
            markDispatched(id)
            if (adding) { skuFrame = null; skuAddMode.clear() }
            val accepted = node.performAction(AccessibilityNodeInfo.ACTION_CLICK)
            if (accepted) {
                if (adding) {
                    skuClick = SkuClick(taskId, args.getString("selected_sku_handoff"), pkg, before, now)
                    if (SelectedSku.from(expected)?.operation == "entry") skuAddMode.clicked(pkg,listOf("加入购物车"),now)
                }
                else cartTransition.sent(taskId, pkg, root.windowId, now)
            }
            return receipt(accepted, accepted, if (accepted) null else "semantic_click_unavailable")
        } finally { restoreControls() }
    }

    private fun blockedBoundControl(root: AccessibilityNodeInfo, button: AccessibilityNodeInfo, x: Int, y: Int, adding: Boolean): Boolean {
        val ancestors = generateSequence(button.parent) { it.parent }.take(60).toSet()
        fun blocked(n: AccessibilityNodeInfo, depth: Int, within: Boolean): Boolean {
            if (depth > 60 || !n.isVisibleToUser) return false
            val box = Rect().also { n.getBoundsInScreen(it) }
            // Check the bound button's whole subtree as well as any other control covering its center.
            if (!within && !box.contains(x, y)) return false
            val inside = within || n == button
            val inertParent = n in ancestors && n.childCount > 1 && !n.isClickable && !n.isEditable && !n.isCheckable
            val ownLabel = adding && (n == button || within && !n.isClickable)
            if (listOfNotNull(n.text, n.contentDescription).any { CommerceControlPolicy.blocksBoundClick(it.toString(), inertParent, ownLabel, readOnlyCart = !adding) })
                return true
            return (0 until n.childCount).any { i -> n.getChild(i)?.let { blocked(it, depth + 1, inside) } == true }
        }
        return blocked(root, 0, false)
    }

    fun showStatus(status: JSONObject) {
        comparison?.taskChanged(status)
        val showBall = comparison?.ownsOverlay == true
        val candidate = status.optJSONObject("task").takeUnless { showBall }
        visibleTaskId = candidate?.optString("id")?.takeIf { it.isNotBlank() }
        guidedPlatform = candidate?.takeIf { it.optBoolean("guided") }?.optString("platform")?.takeIf { it in setOf("JD","TAOBAO_FAMILY") }
        cartWatch = candidate?.takeIf { it.optBoolean("guided") && it.optBoolean("overlay_active", true) &&
            it.optString("status")=="HUMAN_WAIT" && it.optString("cart_selection_owner")!="user" &&
                it.optString("stage") in setOf("add","cart_wait","cart_follow") }
        if (cartWatch == null) handler.removeCallbacks(cartChanged)
        taskOverlay.update(if (showBall) JSONObject() else status, !showBall && overlayAllowed())
        screenAwake.hold(!showBall && screenReady() && OverlayProgress.keepsScreenOn(status))
    }
    fun choiceFailed(taskId: String? = null) = taskOverlay.choiceFailed(taskId)
    fun retrySucceeded(taskId: String, token: String, status: JSONObject) {
        if (taskOverlay.acceptsRetryReply(taskId, token)) showStatus(status)
    }
    fun retryFailed(taskId: String, token: String) = taskOverlay.retryFailed(taskId, token)
    fun messageAccepted(taskId: String, requestId: String) = taskOverlay.messageAccepted(taskId, requestId)
    fun messageFailed(taskId: String, requestId: String, message: String) = taskOverlay.messageFailed(taskId, requestId, message)

    /** Texts of visible nodes containing the point, at most [maxArea] px each. */
    private fun textsAt(root: AccessibilityNodeInfo?, x: Int, y: Int, maxArea: Long): List<String> {
        val result = mutableListOf<String>()
        fun visit(node: AccessibilityNodeInfo, depth: Int) {
            if (depth > 60) return
            val rect = Rect().also { node.getBoundsInScreen(it) }
            if (!rect.contains(x, y)) return
            if (node.isVisibleToUser && rect.width().toLong() * rect.height() <= maxArea) {
                listOfNotNull(node.text?.toString(), node.contentDescription?.toString())
                    .filter { it.isNotBlank() }.forEach { result += it.take(300) }
            }
            for (index in 0 until node.childCount) node.getChild(index)?.let { visit(it, depth + 1) }
        }
        root?.let { visit(it, 0) }
        return result
    }
    fun showProgress() = taskOverlay.show()
    private fun removeOverlay() { comparison?.disconnect(); taskOverlay.close(); screenAwake.release() }
}
