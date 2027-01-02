package com.dealpilot.mobile

import android.graphics.Bitmap
import android.os.SystemClock
import android.view.accessibility.AccessibilityEvent
import android.view.accessibility.AccessibilityNodeInfo
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.delay
import kotlinx.coroutines.async
import kotlinx.coroutines.coroutineScope
import kotlinx.coroutines.withContext
import org.json.JSONObject

internal data class CompareLive(val page: ComparePage, val views: Map<String, AccessibilityNodeInfo>)
internal data class ProductRead(val crop: ByteArray, val words: List<String>,
                                val localEvidence:List<Cell> = emptyList(), val toolbar:ByteArray?=null,
                                val prompt:SkuEntry.Prompt?=null,val addLabel:Cell?=null)
internal data class CartEvidence(val row: SkuRow, val rowPhoto: ByteArray, val sheetPhoto: ByteArray,
                                val selected: List<String>, val visible: List<String>,
                                val titles: List<String> = emptyList(), val detailPhoto: ByteArray? = null,
                                val detailTitles: List<String> = emptyList(),
                                val panelPhotos:List<ByteArray> = emptyList(),
                                val selection: JSONObject? = null)
internal data class Candidate(val listing: Listing, val photo: ByteArray, val placeholder:Boolean=false,
                              val screen:Int=0, val resultWindow:Int=-1)
internal data class ExpectedEvent(val site: Store, val type: Int, val until: Long,
                                  val box: Box? = null, val value: String? = null, val window: Int? = null,
                                  val tap: Box? = null, val scroll:CompareScroll? = null,
                                  val cart:CartArrival?=null,val home:Boolean=false,
                                  val taobaoResults:Boolean=false) {
    fun accepts(pkg: String, kind: Int, at: Long, region: Box?, text: String, windowId: Int? = null,
                eventAt:Long=0, received:Long=0, dx:Int=0, dy:Int=0,touching:Boolean=false): Boolean =
        pkg == site.pkg && type == kind && (!taobaoResults || !touching) &&
            (scroll!=null || at <= until) && (window==null || windowId==window) &&
            (box == null || region == box ||
                taobaoResults && site==Store.TB && window!=null && scroll!=null &&
                    at<=until && TaobaoResults.sameList(box,region,dy) ||
                tap!=null && region!=null && box.contains(region) && region.contains(tap) ||
                !touching && kind==AccessibilityEvent.TYPE_VIEW_CLICKED &&
                    cart?.callback(site,windowId,box,region,eventAt,received)==true) &&
            (value == null || value == text) &&
            (scroll==null || scroll.accept(eventAt,received,dx,dy,touching,
                resizedHeight=box?.height?.takeIf { taobaoResults && region!=box }))
}

internal data class JdSearchRead(val page:ComparePage,val main:Boolean,val visual:SearchVisual?=null,
                                 val capturedAt:Long=0)

internal interface ComparePort : ReplayPort {
    suspend fun tapDetailAdd(site:Store,old:ComparePage,label:Cell,accepted:()->Unit):Boolean=false
    suspend fun readPicker(site:Store,p:ComparePage):PickerFrame?=null
    suspend fun movePicker(site:Store,move:PickerMove):Boolean=false
    fun page(store: Store): ComparePage
    suspend fun cartEntry(site:Store):ComparePage=page(site)
    suspend fun openCart(site:Store,page:ComparePage,entry:JSONObject,accepted:()->Unit):Boolean =
        act(site,page,ReadAction.CART,entry).also { if (it) accepted() }
    suspend fun awaitCart(site:Store) {
        waitPage(site) { it.pkg==site.pkg && it.isCartSurface() && !it.sheet }
    }
    suspend fun cartSheetVisible(site:Store,page:ComparePage):Boolean=false
    suspend fun next(store: Store): ComparePage = page(store)
    suspend fun searchFrame(store:Store, immediate:Boolean):ComparePage = next(store)
    suspend fun jdLandingFrame(immediate:Boolean)=searchFrame(Store.JD,immediate)
    suspend fun readJdSearch(page:ComparePage?,window:Int):JdSearchRead?=null
    suspend fun waitPage(store: Store, ready: (ComparePage) -> Boolean): ComparePage
    suspend fun launch(store: Store)
    suspend fun launchSearchHome(store: Store) = launch(store)
    /** Open a search-results link in the store. False when the store cannot open it. */
    suspend fun launchSearchLink(store: Store, url: String): Boolean = false
    suspend fun back(site: Store)
    suspend fun closeCartSheet(site:Store,old:ComparePage) {
        if (!page(site).sameCartSheet(old)) throw CompareHold("规格面板已变化，未执行返回","cart_sheet_changed")
        back(site)
    }
    suspend fun searchHeader(site:Store,p:ComparePage,results:Boolean,q:String):ByteArray?=null
    suspend fun inspectSearch(site:Store,p:ComparePage):SearchVisual?=null
    suspend fun openVisual(site:Store,p:ComparePage,visual:SearchVisual,accepted:()->Unit):Boolean=false
    suspend fun searchEvidence(site:Store,p:ComparePage,bar:JSONObject):Boolean=false
    suspend fun navigate(site:Store,p:ComparePage,op:ReadAction,node:JSONObject,accepted:()->Unit):Boolean=false
    suspend fun inspectJdLanding(p:ComparePage):JdLanding = JdLanding.UNKNOWN
    suspend fun leaveJdDetail(old:ComparePage, returning:JdSearchReturn) {
        throw CompareHold("请回到京东首页后继续")
    }
    suspend fun act(site: Store, old: ComparePage, op: ReadAction, n: JSONObject? = old.find(op), q: String = ""): Boolean
    suspend fun submitSearch(site:Store,page:ComparePage,op:ReadAction,q:String,accepted:()->Unit):Boolean =
        act(site,page,op,q=q).also { if (it) accepted() }
    suspend fun openSearch(site:Store,page:ComparePage,entry:JSONObject,q:String,accepted:()->Unit):Boolean =
        act(site,page,ReadAction.SEARCH,entry,q).also { if (it) accepted() }
    suspend fun dispatchVisit(site:Store, old:ComparePage, op:ReadAction, node:JSONObject, accepted:()->Unit):Boolean =
        act(site,old,op,node).also { if (it) accepted() }
    suspend fun product(site: Store, p: ComparePage): ProductRead
    suspend fun recoveryProduct(site:Store,p:ComparePage):ProductRead = product(site,p)
    suspend fun entryProduct(site:Store,p:ComparePage):ProductRead = recoveryProduct(site,p)
    suspend fun cards(site: Store, p: ComparePage, cards: List<Listing>): List<Candidate>
    suspend fun readCart(site: Store, p: ComparePage, target: CartTarget): Observation
    suspend fun cartEvidence(site: Store, progress: (String)->Unit, entry:ComparePage?=null): CartEvidence =
        error("Cart evidence unavailable")
    suspend fun cartScene(site:Store,entry:ComparePage):CartScene = error("Cart scene unavailable")
    fun pendingCartRead(site:Store):Boolean=false
    suspend fun cartTotal(site: Store, row: SkuRow): Long? = error("Cart observation unavailable")
    fun encode(bytes: ByteArray): String = CompareImages.encoded(bytes)
    fun pair(images: List<ByteArray>, first: Int): String = CompareImages.numbered(images,first)
}

/** Final SKU confirmation and single-row checks use dedicated replay methods.
 * An authorized ordinary picker tap may itself add and must be reconciled. */
internal class CompareTools(
    private val service: PhoneAccessibilityService,
    private val check: () -> Unit,
    hide: (Boolean) -> Unit,
    private val expect: (ExpectedEvent) -> Unit,
    private val block: (Store) -> Unit,
    private val trace: (String) -> Unit,
    private val changes: ObservationPulse = ObservationPulse(),
    private val observedSearch: Boolean = false,
    private val awaitRelease: suspend () -> Unit = {},
    private val waiting: (String) -> Unit = {},
    private val cartFlow:CartReadFlow=CartReadFlow(),
    private val awaitLaunchWindow:suspend ()->Unit={},
    private val launchSent:(SearchLaunch)->Unit={},
    private val query:()->String={ "" },
    private val homeRefresh:TaobaoHomeRefresh?=null,
    private val cartArrival:CartArrival?=null,
    private val activePicker:()->Int?={ null },
    private val overlay:CompareWindow?=null
) : ComparePort, CartReadPort {
    private val bridge get() = (service.application as MobileApplication).controller.bridge
    private val buffers=WindowBufferPolicy()
    private val ribbon=RibbonVisibility({ target ->
        val pinned=overlay?.positionFor(target)==true
        if (overlay!=null && !pinned) trace("overlay fallback=unavailable_or_obstructed")
        pinned
    }, { overlay?.restorePosition() }, hide)
    private suspend fun clearDisplay() {
        if (ribbon.hideForDisplay()) {
            trace("overlay fallback=display")
            delay(150)
            check()
        }
    }
    private val coverWait=CoverWait(SystemClock::elapsedRealtime, {
        changes.awaitChange()
        check()
    },waiting,trace)
    /** The last capture's tree and text, for the debug replay recording only. */
    @Volatile var lastSeen:ReplaySeen?=null
    /** Set by the run when the server offers coverPlan: one model step for a covered product read. */
    var coverJudge:(suspend (CoverQuestion)->String?)?=null
    // (page window, layer id) the model allowed to be read around. Never used for a tap.
    private val readAround=mutableSetOf<Pair<Int,Int>>()
    private fun around(window:Int)=readAround.filter { it.first==window }.map { it.second }.toSet()

    private suspend fun judgeCover(site:Store,p:ComparePage,cover:CompareObstruction,attempt:Int):CoverStep? {
        val ask=coverJudge ?: return null
        val close=service.coverClose(site,cover.layer.id)
        clearDisplay()
        val shot=try { service.coverShot(site,p.window,cover.target,cover.layer.id) } finally { ribbon.finish() }
            ?: return null
        val choices=buildList { add("READ_AROUND"); if (close!=null) add("CLOSE"); if (attempt==1) add("WAIT"); add("ASK_USER") }
        val action=ask(CoverQuestion(cover.field,shot.overlay,close!=null,choices,attempt,shot.photo)) ?: return null
        trace("cover_action field=${cover.field} action=$action closable=${close!=null} layer=${cover.layer.id}")
        return when (action) {
            "READ_AROUND" -> { readAround+=p.window to cover.layer.id; CoverStep.READ_AROUND }
            "CLOSE" -> {
                close ?: return null
                beforeInteraction()
                ribbon.prepare(close.box)
                val sent=try {
                    service.tapCoverClose(site,p.window,cover.layer.id,close,check) { point ->
                        expect(ExpectedEvent(site,AccessibilityEvent.TYPE_VIEW_CLICKED,SystemClock.elapsedRealtime()+800,
                            close.box,window=close.window,tap=point))
                    }
                } finally { ribbon.finish() }
                if (sent) { delay(700); CoverStep.CLOSE } else null
            }
            "WAIT" -> { delay(900); CoverStep.WAIT }
            else -> CoverStep.ASK_USER
        }
    }

    private suspend fun beforeInteraction() {
        awaitRelease()
        check()
    }

    private suspend fun <T> visible(site: Store, p: ComparePage, results:Boolean=false, judged:Boolean=false, visionSheet:Boolean=false,
                                    work: suspend ()->T): T {
        var first=true
        fun unchanged(fresh:ComparePage):Boolean {
            if (visionSheet) return p.identity==fresh.identity && PickerTouch.readable(fresh)
            if (results) return p.sameResultPage(fresh,query())
            return p.identity==fresh.identity && p.selected==fresh.selected && p.qty==fresh.qty &&
                p.cart==fresh.cart && p.sheet==fresh.sheet
        }
        val judge:(suspend (CompareObstruction,Int)->CoverStep?)?=if (judged && coverJudge!=null)
            { cover,attempt -> judgeCover(site,p,cover,attempt) } else null
        return coverWait.read({ service.compareMask(site,p.window) },judge) {
            beforeInteraction()
            if (!first) {
                val fresh=next(site)
                if (!unchanged(fresh))
                    throw CompareHold("页面或所选商品已变化，请核对后继续")
            }
            first=false
            try {
                work()
            } catch (e: CompareHold) {
                if (e.observation!="window_moving") throw e
                trace("cover frame_discarded")
                val next=next(site)
                if (!unchanged(next)) throw CompareHold("页面或商品已变化，请重新核对")
                beforeInteraction()
                work()
            }
        }
    }

    private fun live(store: Store): CompareLive {
        check()
        val snapshot = service.comparePage(store)
        validate(store,snapshot.page)
        return snapshot
    }
    private fun validate(store: Store, p: ComparePage) {
        if (p.blocked) { block(store); throw CompareExit(store.title+"今天限制访问，已停止") }
        if (p.protected) throw CompareHold("请在"+store.title+"完成登录或验证")
    }
    override suspend fun next(store: Store) = searchFrame(store,false)

    override suspend fun searchFrame(store:Store, immediate:Boolean)=readFrame(store,immediate,false)
    override suspend fun jdLandingFrame(immediate:Boolean)=readFrame(Store.JD,immediate,true)

    private suspend fun readFrame(store:Store,immediate:Boolean,landing:Boolean):ComparePage {
        repeat(3) { attempt ->
            if (!immediate || attempt>0) changes.awaitChange()
            check()
            val start=SystemClock.elapsedRealtime()
            try {
                val p=service.observeCompare(store)
                check()
                validate(store,p)
                return p
            } catch (e: CompareHold) {
                if (landing && e.observation=="tree_timeout" && android.os.Build.VERSION.SDK_INT>=34) throw e
                if (attempt==2 || !(e.observation=="tree_timeout" ||
                        observedSearch && e.observation=="window_switch")) throw e
                trace("${e.observation} attempt=${attempt+1}")
            } finally {
                val ms=SystemClock.elapsedRealtime()-start
                if (ms>800) trace("observation ms=$ms")
            }
        }
        throw CompareHold("页面加载较慢，请稍后继续")
    }
    override fun page(store: Store) = live(store).page

    private suspend fun cartObservation(site:Store,phase:String):ComparePage {
        check()
        val p=service.observeCompare(site,phase,trace)
        check()
        validate(site,p)
        return p
    }
    override suspend fun cartSheetVisible(site:Store,page:ComparePage):Boolean =
        capture(site,page,true,CartReadSequence(site)) { _,lines,mask ->
            CartSku.panel(mask.visible(page.cells)+lines,page.width,page.height)!=null
        }

    override suspend fun cartEntry(site:Store) =
        cartObservation(site,"entry")

    override suspend fun awaitCart(site:Store) {
        val hint="已点"+site.title+"购物车，请露出购物车标题和底部结算栏后继续，不会重复点击"
        waitForCart("arrival",hint) {
            val layouts=cartArrival?.layouts
            val p=cartObservation(site,"arrival")
            if (layouts!=cartArrival?.layouts) return@waitForCart null
            if (p.isCartSurface() && !p.sheet) {
                trace("cart_arrival window="+p.window+" evidence="+p.state.optString("cartPageEvidence","header"))
                return@waitForCart true
            }
            val arrival=cartArrival ?: return@waitForCart null
            if (!arrival.candidate(site,p)) return@waitForCart null
            val seen=capture(site,p,true,CartReadSequence(site)) { _,lines,mask ->
                CartSurface.visual(lines+mask.visible(p.cells),p.width,p.height)
            }
            trace("cart_arrival window="+p.window+" nodes="+p.nodes.size+" visual="+seen)
            if (layouts==arrival.layouts && arrival.inspected(site,p,seen)) true else null
        }
    }

    override suspend fun waitPage(store: Store, ready: (ComparePage) -> Boolean): ComparePage {
        val start=SystemClock.elapsedRealtime()
        repeat(14) {
            check()
            if (withContext(Dispatchers.IO) { service.compareStore() } != store) {
                changes.awaitChange()
            } else {
                val p=next(store)
                if (ready(p)) {
                    trace("wait ready frame=${p.frame} ms="+(SystemClock.elapsedRealtime()-start))
                    return p
                }
            }
        }
        trace("wait timeout ms="+(SystemClock.elapsedRealtime()-start))
        throw CompareHold("请打开"+store.title+"的对应页面再继续","wait_timeout")
    }

    override suspend fun launch(store: Store) = launch(store,searchHome=false)
    override suspend fun launchSearchHome(store: Store) = launch(store,searchHome=true)
    override suspend fun launchSearchLink(store: Store, url: String): Boolean {
        val link=android.content.Intent(android.content.Intent.ACTION_VIEW,android.net.Uri.parse(url)).setPackage(store.pkg)
        if (link.resolveActivity(service.packageManager)==null) {
            trace("search_link unresolved "+store.code)
            return false
        }
        launch(store,searchHome=true,link=link)
        return true
    }

    private suspend fun launch(store: Store, searchHome:Boolean, link:android.content.Intent?=null) {
        beforeInteraction()
        if (!ShopLaunch.needsLaunch(searchHome) { withContext(Dispatchers.IO) { service.compareStore() } == store }) return
        check()
        if (searchHome) {
            val waitingSince=SystemClock.elapsedRealtime()
            awaitLaunchWindow()
            beforeInteraction()
            service.compareSafety.check(store)
            trace("launch window ready ms="+(SystemClock.elapsedRealtime()-waitingSince))
        }
        val i = link ?: service.packageManager.getLaunchIntentForPackage(store.pkg)
            ?: throw CompareExit("未检测到"+store.title)
        val start=SystemClock.elapsedRealtime()
        fun dispatchFrom(owner:android.content.Context) {
            check()
            if (searchHome) service.compareSafety.check(store)
            expect(ExpectedEvent(store, AccessibilityEvent.TYPE_WINDOW_STATE_CHANGED, SystemClock.elapsedRealtime()+800))
            trace(if (link!=null) "open_search_link_"+store.code else if (searchHome) "open_search_home_"+store.code else "open_"+store.code)
            val sentAt=SystemClock.elapsedRealtime()
            runCatching { owner.startActivity(i.addFlags(if (link!=null) android.content.Intent.FLAG_ACTIVITY_NEW_TASK else ShopLaunch.flags(searchHome))) }
                .getOrElse { throw CompareHold("请打开"+store.title+"后继续") }
            if (searchHome) launchSent(if (link!=null) SearchLaunch.LINK else SearchLaunch.HOME)
            trace("launch dispatched ms="+(SystemClock.elapsedRealtime()-sentAt))
        }
        if (searchHome && SearchHandoffActivity.needed(store,android.os.Build.MANUFACTURER)) {
            trace("handoff activity requested")
            SearchHandoffActivity.fromForeground(service) { owner ->
                trace("handoff activity visible ms="+(SystemClock.elapsedRealtime()-start))
                dispatchFrom(owner)
            }
        } else dispatchFrom(service)
        val probe=LaunchForeground(SystemClock::elapsedRealtime)
        val ready=probe.await(changes,check,resultLink=link!=null) {
            withContext(Dispatchers.IO) { service.launchForeground(store,probe) }
        }
        trace("foreground "+store.code+" ms="+(SystemClock.elapsedRealtime()-start)+" ready=$ready "+probe.summary())
        if (!ready) throw CompareHold("请打开"+store.title+"后继续")
    }

    /** A failed tree provides a window ID only. OCR and a completely new tree
     * must agree before any result can be used, even for a planning request. */
    override suspend fun readJdSearch(page:ComparePage?,window:Int):JdSearchRead? {
        if (android.os.Build.VERSION.SDK_INT<34 || window<0 ||
            page!=null && (page.window!=window || !JdSearchEvidence.canRead(page))) return null
        val site=Store.JD
        val display=if (page==null) service.jdLandingDisplay(window) else null
        return coverWait.read({ service.compareMask(site,window) }) {
            beforeInteraction()
            ribbon.prepare()
            val shot=try {
                delay(120)
                val raw=service.compareImage(site,window,check,trace,page,mode=ShotMode.WINDOW,jdLanding=display)
                try {
                    raw.copy(mask=raw.mask.union(service.compareWindowReadMask(site,window)))
                } catch (e:Throwable) {
                    raw.bitmap.recycle()
                    throw e
                }
            } finally { ribbon.finish() }
            val taken=SystemClock.elapsedRealtime()
            try {
                val (fresh,lines)=coroutineScope {
                    val words=async(Dispatchers.Default) {
                        val text=bridge.imageText(shot.bitmap)
                        trace("jd_ocr window=$window engine="+bridge.lastOcrEngine+" lines="+text.length()+
                            " ms="+(SystemClock.elapsedRealtime()-taken))
                        CompareImages.ocr(text)
                    }
                    service.observeCompare(site) to words.await()
                }
                check()
                validate(site,fresh)
                if (lines.any { ComparePage.limits.containsMatchIn(it.text) }) {
                    block(site)
                    throw CompareExit("平台今天限制访问，已停止")
                }
                if (lines.any { ComparePage.gate.containsMatchIn(it.text) }) throw CompareHold("请先完成登录或验证")
                if (fresh.window!=window || fresh.width!=shot.bitmap.width || fresh.height!=shot.bitmap.height ||
                    page!=null && fresh.identity!=page.identity ||
                    display!=null && (!fresh.jdMainFrame || service.jdLandingDisplay(window)!=display))
                    CompareForeground.switching()
                // A late tree can disprove the home hypothesis. Never expose
                // image data for a detail, payment screen or protected window.
                if (!JdSearchEvidence.canRead(fresh)) return@read JdSearchRead(fresh,false)
                val mask=shot.mask.union(service.compareWindowReadMask(site,window))
                val visible=mask.visible(lines)
                val main=JdHomeSearch.hasNavigation(fresh,visible)
                var rejected="none"
                val binding=JdSearchEvidence.locate(fresh,visible,mask) { rejected=it }
                    ?: SearchVision.locate(site,fresh,visible,mask,shot.bitmap::getPixel)
                if (binding==null) trace("jd_window_unbound reason=$rejected window=$window")
                val visual=binding?.let { SearchVisual(SearchVision.crop(shot.bitmap,it),it.canOpen,it) }
                trace("jd_window_evidence window=$window nav=$main bound="+(visual?.canOpen==true)+
                    " elapsedMs="+(SystemClock.elapsedRealtime()-taken))
                JdSearchRead(fresh,main,visual,taken)
            } finally { shot.bitmap.recycle() }
        }
    }

    override suspend fun tapDetailAdd(site:Store,old:ComparePage,label:Cell,accepted:()->Unit):Boolean {
        val now=page(site)
        fun bound(p:ComparePage)=CandidateBinding.sameEntryProduct(old,p) && old.sheet==p.sheet &&
            old.inlineSpecs==p.inlineSpecs && old.selected==p.selected && old.qty==p.qty && SkuEntry.imageEntry(p)
        if (!bound(now)) return false
        val fresh=entryProduct(site,now).addLabel ?: return false
        if (fresh.label!=label.label || !fresh.rect.overlaps(label.rect) ||
            kotlin.math.abs(fresh.x-label.x)>old.width/50 || kotlin.math.abs(fresh.y-label.y)>old.height/80) return false
        beforeInteraction()
        ribbon.prepare(fresh.rect)
        try {
            delay(80)
            val current=live(site).page
            if (!CandidateBinding.sameEntryProduct(now,current) || !bound(current) ||
                service.compareStore()!=site || service.compareCovered(current.state,fresh.rect) ||
                !SkuEntry.safeImageTarget(current,fresh)) return false
            service.compareTarget(site,current.window,fresh.rect,"详情页加入购物车")
            var sent=false
            service.tapComparePoint(Box(fresh.x,fresh.y,fresh.x+1,fresh.y+1),check) {
                sent=true
                accepted()
                expect(ExpectedEvent(site,AccessibilityEvent.TYPE_VIEW_CLICKED,
                    SystemClock.elapsedRealtime()+1000,window=current.window))
            }
            return sent
        } finally { ribbon.finish() }
    }

    override suspend fun readPicker(site:Store,p:ComparePage):PickerFrame? {
        if (p.pkg!=site.pkg || !VisualPicker.readable(p)) return null
        return capture(site,p,true,visionSheet=cartFlow.visionPicker) { bitmap,lines,mask ->
            val area=VisualPicker.area(p)
            val all=mask.visible(p.cells)+lines
            val crop=CompareImages.crop(bitmap,area,all,1200,picker=true)
            val native=if (cartFlow.scanPanels) mask.visible(p.cells).filter { cell ->
                cell.rect.height in 1..p.height/10 && cell.label.isNotEmpty() &&
                    lines.none { it.label==cell.label && it.rect.overlaps(cell.rect) }
            } else emptyList()
            if (cartFlow.visionPicker) VisualPicker.visionFrame(p,lines+native,crop,bitmap::getPixel)
            else VisualPicker.frame(p,lines+native,crop,activePicker()==p.window,bitmap::getPixel)
        }
    }

    private suspend fun movePanel(site:Store,view:PanelView,action:PanelMotion,vision:Boolean=false,onDispatch:()->Unit={}):Boolean {
        val p=view.page
        val fold=action.expand?.let { view.rebindFold(it) ?: return false }
        val box=fold?.rect ?: view.track(action.alternate)
        beforeInteraction()
        ribbon.prepare(box)
        try {
            delay(80)
            val current=live(site).page
            if (current.identity!=p.identity || current.protected || current.blocked ||
                (if (vision) !PickerTouch.readable(current) else
                    current.selected!=p.selected || current.qty!=p.qty || current.sheet!=p.sheet) ||
                service.compareStore()!=site || !current.state.optBoolean("screenReady")) return false
            service.compareTarget(site,p.window,box,"规格面板")
            if (fold!=null) {
                if (current.cells.any { it.rect.overlaps(box) &&
                    (ComparePage.unsafe.containsMatchIn(it.label) || it.checked!=null) }) return false
                return service.tapComparePoint(Box(box.x,box.y,box.x+1,box.y+1),check) {
                    onDispatch()
                    expect(ExpectedEvent(site,AccessibilityEvent.TYPE_VIEW_CLICKED,
                        SystemClock.elapsedRealtime()+1000,window=p.window))
                }
            }
            return swipePanel(site,p,box,action.forward,onDispatch)
        } finally { ribbon.finish() }
    }

    private suspend fun swipePanel(site:Store,p:ComparePage,track:Box,forward:Boolean,onDispatch:()->Unit={}):Boolean {
        val motion=CompareScroll(SystemClock.uptimeMillis(),forward,track.height,
            jdPicker=site==Store.JD && activePicker()==p.window)
        val sent=service.scrollPicker(track,forward,check) {
            onDispatch()
            expect(ExpectedEvent(site,AccessibilityEvent.TYPE_VIEW_SCROLLED,SystemClock.elapsedRealtime()+1100,
                window=p.window,scroll=motion))
        }
        if (!sent) motion.failedDispatch()
        return sent
    }

    override suspend fun movePicker(site:Store,move:PickerMove)=pickerGesture(site,move)

    // Read twice across model latency. Only addOne can request the footer.
    private suspend fun pickerGesture(site:Store,move:PickerMove,submitQty:Int?=null):Boolean {
        move.dispatched=false
        val old=move.before
        val p=page(site)
        fun refused(reason:String):Boolean {
            if (move.motion!=null) trace("panel_motion rejected=$reason sent="+move.dispatched)
            else if (submitQty==null && (move.label!=null || move.touch!=null)) trace("sku_option sent=false reason=$reason")
            return false
        }
        if (old.page.identity!=p.identity) return refused("window")
        if (move.touch!=null && (move.label!=null || submitQty!=null || move.motion!=null || move.visualMotion) ||
            move.visualMotion && (move.motion==null || move.motion.expand!=null || submitQty!=null))
            return refused("mixed_action")
        val fresh=readPicker(site,p) ?: return refused("unreadable")
        val verified=SystemClock.elapsedRealtime()
        if (submitQty==null && move.motion!=null) {
            if (move.label!=null) return refused("options")
            if (move.visualMotion) {
                if (!old.sameVisionSheet(fresh) || old.stamp?.sameOrigin(fresh.stamp)!=true)
                    return refused("vision_sheet")
            } else if (move.motion.expand==null) {
                old.scrollRejection(fresh)?.let { return refused(it) }
            } else if (!old.sameChoice(fresh) || !old.viewport.samePlace(fresh.viewport)) {
                return refused("expand_position")
            }
            val sent=movePanel(site,fresh.viewport,move.motion,move.visualMotion) { move.dispatched=true }
            return sent || refused(if (move.dispatched==true) "callback" else "dispatch")
        }
        val button=submitQty?.let { old.boundSubmit(fresh,it) ?: return refused("submit_binding") }
        val target=when {
            button!=null -> button.rect
            move.touch!=null -> move.touch.point(old,fresh) ?: return refused("vision_region")
            move.label!=null -> VisualPicker.rebound(old,fresh,move.label)?.rect ?: return refused(when {
                !old.sameProductAndCount(fresh) -> "product_or_count"
                !old.sameChoice(fresh) -> "selection"
                fresh.options.count { it.label==move.label }!=1 -> "ambiguous_or_missing"
                else -> "position"
            })
            else -> {
                if (!old.sameView(fresh)) return false
                val x=p.width*(if (move.alternate) 58 else 78)/100
                Box(x-1,p.height*34/100,x+1,p.height*81/100)
            }
        }
        beforeInteraction()
        ribbon.prepare(target)
        try {
            delay(80)
            val current=live(site).page
            if (p.identity!=current.identity || !VisualPicker.readable(current) ||
                service.compareStore()!=site || service.compareCovered(current.state,target) ||
                SystemClock.elapsedRealtime()-verified>1800) return refused("live_guard")
            val submit=submitQty!=null
            val swipe=!submit && move.label==null && move.touch==null
            val visionSubmit=button!=null && old.visionSelection.isNotEmpty()
            if (move.touch?.safeNow(fresh,current)==false) return refused("vision_target")
            if (visionSubmit && !current.permitsFooter(requireNotNull(button))) return refused("vision_footer")
            if (move.touch==null && !visionSubmit && (p.selected.sorted()!=current.selected.sorted() ||
                    p.qty!=current.qty || p.sheet!=current.sheet) ||
                submitQty!=null && PickerEvidence.quantities(current,emptyList()).any { it!=submitQty }) return refused("live_selection")
            if (!swipe && move.touch==null && current.cells.any { it.rect.overlaps(target) &&
                    ComparePage.unsafe.containsMatchIn(it.label) && !(submit && (SkuEntry.isAdd(it.label) ||
                        visionSubmit && it.label==button?.label)) }) return refused("unsafe_target")
            service.compareTarget(site,p.window,target,if (submit) "加入购物车" else "选择规格")
            val now=SystemClock.elapsedRealtime()
            if (swipe) {
                return swipePanel(site,p,target,true)
            }
            val point=Box(target.x,target.y,target.x+1,target.y+1)
            fun accepted() {
                move.dispatched=true
                expect(ExpectedEvent(site,AccessibilityEvent.TYPE_VIEW_CLICKED,now+800,window=p.window))
            }
            if (move.touch!=null) return service.tapPickerOption(point,check,::accepted)
            return service.tapComparePoint(point,check,::accepted) || refused("dispatch")
        } finally { ribbon.finish() }
    }

    override suspend fun searchHeader(site:Store,p:ComparePage,results:Boolean,q:String):ByteArray? {
        if (q!=query() || !SearchHeader.available(p,results)) return null
        return capture(site,p,true,recoveryHeader=results) { bitmap,words,mask ->
            val areas=SearchHeader.areas(p,results,words,mask)
            if (areas.isEmpty()) return@capture null
            val region=Box(0,areas.minOf { it.top },p.width,areas.maxOf { it.bottom })
            SearchVision.maskedHeader(bitmap,region,areas)
        }
    }

    override suspend fun inspectSearch(site:Store,p:ComparePage):SearchVisual? {
        if (android.os.Build.VERSION.SDK_INT<34 || !SearchVision.available(site,p)) return null
        return capture(site,p,true,searchWindow=true) { bitmap,lines,mask ->
            val bound=SearchVision.locate(site,p,lines,mask,bitmap::getPixel) ?: return@capture null
            SearchVisual(SearchVision.crop(bitmap,bound),bound.canOpen,bound)
        }
    }

    override suspend fun openVisual(site:Store,p:ComparePage,visual:SearchVisual,accepted:()->Unit):Boolean {
        val bound=visual.claim() ?: return false
        if (site!=bound.site || !SearchVision.matches(p,bound)) return false
        // A fresh, independent window read is mandatory after model latency. The
        // gesture itself is outside all screenshot and obstruction retry loops.
        val started=SystemClock.elapsedRealtime()
        val jd=if (bound.jd!=null) readJdSearch(p,p.window) ?: return false else null
        val current=if (jd!=null) jd.visual?.claim() else
            capture(site,p,true,searchWindow=true) { bitmap,lines,mask ->
                SearchVision.locate(site,p,lines,mask,bitmap::getPixel)
            }
        if (!JdSearchEvidence.same(bound,current)) {
            trace("visual_search blocked=changed")
            return false
        }
        val verified=SystemClock.elapsedRealtime()
        beforeInteraction()
        ribbon.prepare(bound.region)
        try {
            delay(80)
            val fresh=live(site).page
            if (site==Store.TB && homeRefresh?.pending==true &&
                !homeRefresh.visualReady(p,fresh,bound,SystemClock.uptimeMillis())) return false
            if (!SearchVision.matches(fresh,bound) || service.compareStore()!=site ||
                service.compareCovered(fresh.state,bound.point)) return false
            service.compareTarget(site,fresh.window,bound.region,"全站搜索栏")
            // A blocked accessibility read or a held overlay can outlive the
            // proof even when the surrounding nodes have not changed.
            val now=SystemClock.elapsedRealtime()
            if (now-verified>2500L || now-(jd?.capturedAt ?: started)>(if (jd==null) 2500L else 4500L)) {
                trace("visual_search blocked=expired")
                return false
            }
            return service.tapComparePoint(bound.point,check) {
                accepted()
                expect(ExpectedEvent(site,AccessibilityEvent.TYPE_VIEW_CLICKED,SystemClock.elapsedRealtime()+800,
                    box=bound.region,window=fresh.window,tap=bound.point))
                trace("visual_search dispatched window="+fresh.window)
            }
        } finally { ribbon.finish() }
    }

    override suspend fun searchEvidence(site:Store,p:ComparePage,bar:JSONObject):Boolean {
        if (p.pkg!=site.pkg || SearchBinding.bar(p)!==bar) return false
        return capture(site,p,true) { _,lines,mask ->
            !mask.covers(bar.box()) && SearchBinding.agrees(bar,lines)
        }
    }

    override suspend fun navigate(site:Store,p:ComparePage,op:ReadAction,node:JSONObject,accepted:()->Unit):Boolean {
        if (p.pkg!=site.pkg || SearchBinding.node(p,op)!==node) return false
        return visible(site,p) { dispatch(site,p,op,node,"",accepted) }
    }

    override suspend fun inspectJdLanding(p:ComparePage):JdLanding {
        if (!JdSearchLanding.canInspect(p)) return JdLanding.UNKNOWN
        return capture(Store.JD,p,true) { _,lines,_ -> JdSearchLanding.classify(p,lines) }
    }

    override suspend fun leaveJdDetail(old:ComparePage, returning:JdSearchReturn) {
        beforeInteraction()
        ribbon.prepare()
        try {
            delay(150)
            check()
            val fresh=service.observeCompare(Store.JD)
            check()
            if (!JdSearchLanding.stillDetail(old,fresh))
                throw CompareHold("京东页面已变化，请确认后继续","jd_detail_changed")
            val physical=service.compareWindowReadMask(Store.JD,fresh.window)
            physical.requireIsolated()
            if (physical.layers.any { it.box.overlaps(Box(0,fresh.height/10,fresh.width,fresh.height*93/100)) })
                throw CompareHold("请处理京东页面上方的浮窗后继续","jd_detail_covered")
            check()
            returning.begin(fresh.window,SystemClock.uptimeMillis())
            expect(ExpectedEvent(Store.JD,AccessibilityEvent.TYPE_WINDOW_STATE_CHANGED,SystemClock.elapsedRealtime()+800))
            if (!service.performGlobalAction(android.accessibilityservice.AccessibilityService.GLOBAL_ACTION_BACK)) {
                returning.cancel()
                throw CompareHold("请手动返回京东首页","jd_back_failed")
            }
            trace("jd_back from="+fresh.window)
        } finally { ribbon.finish() }
        delay(530)
    }

    override suspend fun back(site: Store) {
        beforeInteraction()
        val p = page(site)
        if (p.state.optBoolean("cartVisualCandidate")) {
            capture(site,p,true,CartReadSequence(site)) { _,lines,mask ->
                requireCartPixels(p,lines+mask.visible(p.cells))
            }
        } else if (p.nodes.isEmpty()) throw CompareHold("请手动返回上一页")
        sendBack(site)
    }

    override suspend fun addLanding(site:Store):AddLanding? {
        val p=cartObservation(site,"after_add")
        if (!p.state.optBoolean("screenReady") || p.state.optBoolean("truncated")) return null
        if (p.addFailed() || p.isCartSurface() && !p.sheet) return AddLanding(p,p.cells,emptyList())
        return capture(site,p,true,CartReadSequence(site)) { image,lines,mask ->
            val words=lines+mask.visible(p.cells)
            val photos=listOf(5 to 30, 78 to 96).map { (from,to) ->
                CompareImages.crop(image,Box(0,p.height*from/100,p.width,p.height*to/100),lines+p.cells)
            }
            AddLanding(p,words,photos)
        }
    }

    override suspend fun dismissAddSuccess(site:Store,old:AddLanding,guard:()->Unit):Boolean {
        if (!old.success) return false
        val seen=addLanding(site) ?: return false
        if (!seen.success || !seen.same(old)) return false
        beforeInteraction()
        val now=live(site).page
        if (now.identity!=seen.page.identity || now.frame<=seen.page.frame || now.isCartSurface() ||
            now.sheet!=seen.page.sheet || now.detail!=seen.page.detail || now.resultsHeader ||
            !now.state.optBoolean("screenReady") || now.addFailed()) return false
        guard()
        sendBack(site)
        return true
    }

    override suspend fun closeCartSheet(site:Store,old:ComparePage) {
        beforeInteraction()
        val fresh=live(site).page
        if (!fresh.sameCartSheet(old)) throw CompareHold("规格面板已变化，未执行返回","cart_sheet_changed")
        sendBack(site)
    }

    private suspend fun sendBack(site:Store) {
        expect(ExpectedEvent(site, AccessibilityEvent.TYPE_WINDOW_STATE_CHANGED, SystemClock.elapsedRealtime()+800))
        check()
        if (!service.performGlobalAction(android.accessibilityservice.AccessibilityService.GLOBAL_ACTION_BACK))
            throw CompareHold("请手动返回上一页")
        trace("back")
        delay(530)
    }

    override suspend fun submitSearch(site:Store,page:ComparePage,op:ReadAction,q:String,accepted:()->Unit):Boolean {
        require(op==ReadAction.SUBMIT || op==ReadAction.IME)
        return actBound(site,page,op,page.find(op),q,accepted)
    }

    override suspend fun openSearch(site:Store,page:ComparePage,entry:JSONObject,q:String,accepted:()->Unit) =
        actBound(site,page,ReadAction.SEARCH,entry,q,accepted)

    override suspend fun openCart(site:Store,page:ComparePage,entry:JSONObject,accepted:()->Unit) =
        actBound(site,page,ReadAction.CART,entry,"",accepted)

    override suspend fun act(site: Store, old: ComparePage, op: ReadAction, n: JSONObject?, q: String) =
        actBound(site,old,op,n,q) {}

    private suspend fun actBound(site:Store,old:ComparePage,op:ReadAction,n:JSONObject?,q:String,
                                 accepted:()->Unit):Boolean {
        n ?: return false
        if (old.pkg != site.pkg || op in setOf(ReadAction.RECOVER_SEARCH,ReadAction.RETURN_RESULTS)) return false
        return try {
            visible(site,old,results=op in setOf(ReadAction.FORWARD,ReadAction.BACKWARD) && q.isNotEmpty()) {
                dispatch(site,old,op,n,q,accepted)
            }
        } catch (hold:CompareHold) {
            // compareMask/rebind reported a switch before any action was sent.
            if (!observedSearch || hold.observation!="window_switch" ||
                op !in setOf(ReadAction.SEARCH,ReadAction.HOME,ReadAction.FOCUS,ReadAction.TYPE)) throw hold
            trace("search reobserve op=$op reason=window_switch sent=false")
            false
        }
    }

    override suspend fun dispatchVisit(site:Store,old:ComparePage,op:ReadAction,node:JSONObject,accepted:()->Unit):Boolean {
        require(op==ReadAction.DETAIL || op==ReadAction.PANEL)
        if (old.pkg!=site.pkg) return false
        return visible(site,old,results=op==ReadAction.DETAIL) { dispatch(site,old,op,node,"",accepted) }
    }

    private suspend fun dispatch(site: Store, old: ComparePage, op: ReadAction, n: JSONObject, q: String,
                                 accepted:()->Unit={}): Boolean {
        // A visual-only requirement must still be present in a second masked
        // capture immediately before binding the real native action.
        val verified=if (op==ReadAction.PANEL && old.skuPrompt!=null && SkuEntry.addControl(old,n)) {
            val current=page(site)
            if (current.identity!=old.identity || current.selected!=old.selected || current.qty!=old.qty ||
                !CandidateBinding.sameEntryProduct(current,old)) return false
            val proof=entryProduct(site,current).prompt
            if (proof!=old.skuPrompt) {
                trace("sku_picker blocked=prompt_changed")
                return false
            }
            proof
        } else null
        ribbon.prepare(old.actionHit(op,n)?.area ?: n.box())
        var motion:CompareScroll?=null
        val success = try {
            delay(80)
            var tree:CompareLive
            var settling:ComparePage?=null
            if (site==Store.TB && op==ReadAction.SEARCH && homeRefresh!=null) {
                // Each accepted refresh invalidates both reads. The burst is
                // bounded by TaobaoHomeRefresh and no tap has been sent here.
                while (true) {
                    val events=homeRefresh.events
                    delay(homeRefresh.quietMs(SystemClock.uptimeMillis()))
                    if (events!=homeRefresh.events) continue
                    tree=live(site)
                    if (events!=homeRefresh.events) continue
                    settling=null
                    if ((!homeRefresh.pending && tree.page.rebind(old,n,op,q)!=null) ||
                        !homeRefresh.canReobserve(old,n,tree.page)) break
                    settling=tree.page
                    trace("tb_search recheck frame="+tree.page.frame+" events="+events)
                    delay(200)
                    tree=live(site)
                    if (events==homeRefresh.events) break
                }
            } else {
                tree=live(site)
                if (verified!=null) tree=tree.copy(page=tree.page.withPrompt(verified))
            }
            if (homeRefresh?.pending==true) {
                homeRefresh.beforeDispatch(op,tree.page,SystemClock.uptimeMillis(),settling)
                trace("tb_home_scroll verified window="+tree.page.window)
            }
            val current=if (op==ReadAction.SEARCH && old.confirmedHome) {
                val verified=JdHomeSearch.afterMain(tree.page,old.window)
                if (!verified.confirmedHome) {
                    trace("SEARCH blocked=home_changed")
                    return false
                }
                CompareLive(verified,tree.views)
            } else tree
            val recovery=op==ReadAction.RECOVER_SEARCH || op==ReadAction.RETURN_RESULTS
            if (site==Store.TB && op==ReadAction.BACKWARD && q.isNotEmpty() && q!=query())
                throw CompareHold("搜索词已变化，未翻动列表","query_unbound")
            if (op==ReadAction.DETAIL && query().isNotBlank() &&
                !old.sameResultPage(current.page,query()))
                throw CompareHold("未确认本次搜索页，未打开商品","query_unbound")
            var refusal="node_or_role"
            val fresh = (if (recovery) SearchBinding.rebind(old,n,current.page,op)
                else if (settling!=null) homeRefresh?.settled(old,n,settling,current.page)
                else current.page.rebind(old,n,op,q) { refusal=it }) ?: run {
                trace("$op blocked=rebind frame=${current.page.frame} cause=$refusal")
                if (op==ReadAction.PANEL) trace("sku_picker blocked=rebind before="+
                    SkuEntry.probe(old).reason+" current="+SkuEntry.probe(current.page).reason)
                if (site==Store.TB && op==ReadAction.SEARCH) {
                    val entry=current.page.find(op)
                    val cause=when {
                        old.identity!=current.page.identity -> "window"
                        entry==null -> "entry_missing"
                        entry.box()!=n.box() -> "bounds"
                        !BoundButton.same(entry,n) -> "attributes"
                        settling!=null && current.page.rebind(old,n,op,q)!=null -> "unstable"
                        else -> current.page.searchRefusal(old,n,entry)
                    }
                    trace("tb_search rejected cause=$cause reread="+(settling!=null))
                }
                if (op==ReadAction.DETAIL)
                    throw CompareHold("商品卡正在刷新，未点击","detail_rebind")
                return false
            }
            val target=fresh.box()
            val hit=current.page.actionHit(op,fresh) ?: run {
                trace("$op blocked=no_safe_point frame=${current.page.frame}")
                return false
            }
            var area=hit.area
            if (op==ReadAction.SEARCH && site==Store.JD && hit.gesture) {
                val liveMask=service.compareMask(site,old.window)
                if (liveMask.covers(area)) {
                    val alternative=JdHomeSearch.point(current.page,fresh,liveMask.layers.map { it.box })
                    if (alternative!=null) {
                        val (x,y)=alternative
                        area=Box(x,y,x+1,y+1)
                        trace("search alternate_point=$x,$y")
                    }
                }
            }
            val field=when (op) {
                ReadAction.DISMISS_AD -> "广告关闭按钮"
                ReadAction.CLAIM_COUPON -> "优惠券领取按钮"
                ReadAction.TYPE,ReadAction.FOCUS,ReadAction.IME,ReadAction.SEARCH -> "搜索框"
                ReadAction.SUBMIT -> "搜索按钮"
                ReadAction.HOME -> "${site.title}首页按钮"
                ReadAction.RECOVER_SEARCH -> "全站搜索框"
                ReadAction.RETURN_RESULTS -> "搜索页返回按钮"
                ReadAction.OPTION,ReadAction.PANEL -> "规格选项"
                ReadAction.CART -> "购物车入口"
                ReadAction.DETAIL -> "候选商品卡"
                ReadAction.MORE,ReadAction.LESS -> "件数按钮"
                else -> "当前操作位置"
            }
            if (op in setOf(ReadAction.HOME,ReadAction.SEARCH,ReadAction.SUBMIT))
                trace("$op check frame=${current.page.frame} window=${old.window} point=${area.x},${area.y} gesture=${hit.gesture}")
            service.compareTarget(site,old.window,area,field,op)
            if (service.compareCovered(current.page.state,area)) return false
            val view = current.views[fresh.getString("ref")] ?: return false
            if (!view.refresh() || !view.isVisibleToUser || view.isPassword || view.packageName?.toString() != site.pkg ||
                view.windowId != old.window || !view.isEnabled || view.isCheckable ||
                hit.gesture && (fresh.optBoolean("clickable") && !view.isClickable ||
                    view.isEditable!=fresh.optBoolean("editable"))) return false
            val b = android.graphics.Rect().also { view.getBoundsInScreen(it) }
            val text = listOfNotNull(view.text?.toString(),view.contentDescription?.toString()).distinct().joinToString(" ").take(300)
            val hint=op==ReadAction.TYPE && fresh.optBoolean("hintShown")
            if (fresh.box() != Box(b.left,b.top,b.right,b.bottom) ||
                (if (hint) !view.isShowingHintText else fresh.optString("text")!=text) ||
                service.compareStore() != site) return false
            if (op==ReadAction.SUBMIT && site==Store.JD) {
                val editor=current.page.searchField ?: return false
                val input=current.views[editor.getString("ref")] ?: return false
                if (!input.refresh() || input.windowId!=old.window || input.packageName?.toString()!=site.pkg ||
                    input.isPassword || !input.isVisibleToUser || !input.isEnabled || !input.isEditable ||
                    input.isShowingHintText || input.text?.toString()!=q) return false
            }
            if (op==ReadAction.PANEL) {
                if (!view.isClickable || view.isEditable || !current.captionStillBound(fresh)) return false
                if (fresh.optBoolean("skuPopup") && !view.canOpenPopup()) return false
                if (fresh.optBoolean("skuChoice") && view.actionList.none {
                        it.id==AccessibilityNodeInfo.ACTION_CLICK && SkuEntry.opensOptions(it.label) }) return false
                if (fresh.optBoolean("skuExpand") && view.actionList.none {
                        it.id==AccessibilityNodeInfo.ACTION_EXPAND }) return false
            }
            val point=if (hit.gesture) current.page.tapPoint(fresh,op,area) ?: run {
                trace("$op blocked=no_safe_tap frame="+current.page.frame)
                return false
            } else null
            val action = when (op) {
                ReadAction.IME -> {
                    val enter=AccessibilityNodeInfo.AccessibilityAction.ACTION_IME_ENTER.id
                    if (!view.isFocused || !view.isEditable || view.isShowingHintText ||
                        view.text?.toString()!=q || view.actionList.none { it.id==enter }) return false
                    enter
                }
                ReadAction.TYPE -> null
                ReadAction.FORWARD -> AccessibilityNodeInfo.ACTION_SCROLL_FORWARD
                ReadAction.BACKWARD -> AccessibilityNodeInfo.ACTION_SCROLL_BACKWARD
                else -> null // tap, never performAction on a bound button
            }
            val event = when (op) {
                ReadAction.TYPE -> AccessibilityEvent.TYPE_VIEW_TEXT_CHANGED
                ReadAction.FORWARD,ReadAction.BACKWARD -> AccessibilityEvent.TYPE_VIEW_SCROLLED
                else -> AccessibilityEvent.TYPE_VIEW_CLICKED
            }
            check()
            if (op==ReadAction.TYPE && (!view.isEditable || !view.isShowingHintText &&
                    view.text?.isNotBlank()==true && view.text?.toString()!=fresh.optString("value"))) return false
            service.compareTarget(site,old.window,area,field,op)
            if (event==AccessibilityEvent.TYPE_VIEW_SCROLLED)
                motion=CompareScroll(SystemClock.uptimeMillis(),op==ReadAction.FORWARD)
            fun recordDispatch() {
                expect(ExpectedEvent(site,event,SystemClock.elapsedRealtime()+800,target,q.takeIf { op==ReadAction.TYPE },
                    old.window,tap=point,scroll=motion,cart=cartArrival.takeIf { op==ReadAction.CART },
                    home=site==Store.TB && op==ReadAction.HOME,
                    taobaoResults=site==Store.TB && motion!=null && q.isNotEmpty() && q==query() && old.resultsHeader))
                if (op==ReadAction.HOME && site==Store.TB) homeRefresh?.begin(SystemClock.uptimeMillis())
                accepted()
            }
            val dispatched=if (point!=null) {
                service.compareTarget(site,old.window,point,field)
                if (service.compareCovered(current.page.state,point)) return false
                service.tapComparePoint(point,check,::recordDispatch)
            } else {
                val sent=if (op==ReadAction.TYPE) view.setEditorText(q) else view.performAction(requireNotNull(action))
                if (sent) recordDispatch() else motion?.failedDispatch()
                sent
            }
            trace("$op frame=${current.page.frame} window=${old.window} sent=$dispatched gesture=${point!=null}")
            dispatched
        } finally { ribbon.finish() }
        // ObservedSearch waits for the next frame itself. Preserve the detail flow's timing.
        if (success && motion!=null && op==ReadAction.FORWARD && old.resultsHeader) {
            val since=SystemClock.uptimeMillis()
            while (true) {
                val now=SystemClock.uptimeMillis()
                val left=620-(now-since)
                if (left<=0) break
                if (motion.quiet(now)) {
                    trace("results scroll_quiet ms="+(now-since))
                    break
                }
                delay(minOf(60L,left))
                check()
            }
        } else if (!observedSearch || op !in setOf(ReadAction.HOME,ReadAction.FOCUS,ReadAction.TYPE,ReadAction.SUBMIT,ReadAction.IME,ReadAction.SEARCH))
            delay(if (op==ReadAction.FOCUS || op==ReadAction.TYPE) 360 else 620)
        return success
    }

    private suspend fun <T> capture(store: Store, p: ComparePage, ocr: Boolean, frames:CartReadSequence?=null,
                                    resultFrame:((ComparePage)->Unit)?=null, searchWindow:Boolean=false, cartRow:Boolean=false,
                                    recoveryHeader:Boolean?=null, judged:Boolean=false, visionSheet:Boolean=false,
                                    process: (Bitmap,List<Cell>,CompareMask) -> T): T = visible(store,p,resultFrame!=null,judged,visionSheet) {
        val cartRead=frames!=null
        fun verify(now:ComparePage) {
            if (visionSheet) {
                if (p.identity!=now.identity || !PickerTouch.readable(now))
                    throw CompareHold("规格窗口已变化，请核对当前页面","picker_changed")
                return
            }
            if (recoveryHeader!=null) {
                if (!SearchHeader.same(p,now,recoveryHeader,query()))
                    throw CompareHold("搜索栏已变化，正在重新核对","search_header_changed")
                return
            }
            if (searchWindow && !SearchVision.available(store,now))
                throw CompareHold("搜索入口已变化，请核对首页","navigation_changed")
            if (resultFrame!=null) {
                if (!p.sameResultPage(now,query())) {
                    trace("results context window="+now.window+" header="+now.resultsHeader+
                        " query="+now.resultQueryMatches(query())+" sheet="+now.sheet+" global="+now.globalSearch)
                    throw CompareHold("未确认本次搜索页，请核对后继续","result_context")
                }
            } else if (p.identity!=now.identity || p.selected!=now.selected || p.qty!=now.qty ||
                p.sheet!=now.sheet || p.isCartSurface()!=now.isCartSurface())
                throw CompareHold("画面或所选商品变了，请确认后继续")
        }
        ribbon.prepare()
        val shot=try {
            delay(150)
            val image=service.compareImage(store,p.window,check,trace,p,buffers=buffers,cartRead=cartRead,
                mode=if (searchWindow) ShotMode.WINDOW else ShotMode.AUTO,beforeDisplay=::clearDisplay)
            // A window screenshot can see through another overlay. Do not
            // advertise a covered visual control as a possible action.
            if (!searchWindow) image else try {
                image.copy(mask=image.mask.union(service.compareWindowReadMask(store,p.window)))
            } catch (e:Throwable) {
                image.bitmap.recycle()
                throw e
            }
        } finally { ribbon.finish() }
        val bitmap=shot.bitmap
        val mask=shot.mask
        try {
            if (cartRead) trace("cart_capture frame=${p.frame} window=${p.window} masks=${mask.layers.size}")
            // An uninterrupted cart sample already starts with a validated tree.
            // compareImage checks foreground, window and cover before and after
            // capture. Keep OCR local until the independent trailing tree passes.
            if (frames==null) {
                val before=service.observeCompare(store)
                check()
                validate(store,before)
                verify(before)
                resultFrame?.invoke(before)
            } else {
                check()
                validate(store,p)
            }
            if (bitmap.width!=p.width || bitmap.height!=p.height) CompareForeground.switching()
            val start=SystemClock.elapsedRealtime()
            suspend fun decode():T=withContext(Dispatchers.Default) {
                val lines=if (ocr) {
                    val text=try { bridge.imageText(bitmap) }
                    catch (e:java.util.concurrent.TimeoutException) {
                        if (!cartRead) throw e
                        throw CompareHold("截图已取得，读取文字超时，请稍后继续","ocr_timeout")
                    } catch (e:java.util.concurrent.ExecutionException) {
                        if (!cartRead) throw e
                        throw CompareHold("截图已取得，暂时无法识别文字","ocr_error")
                    }
                    trace("ocr frame="+p.frame+" method="+shot.mode+" engine="+bridge.lastOcrEngine+" lines="+text.length()+
                        " ms="+(SystemClock.elapsedRealtime()-start))
                    mask.visible(CompareImages.ocr(text))
                } else emptyList()
                if (lines.any { ComparePage.gate.containsMatchIn(it.text) }) throw CompareHold("请先完成登录或验证")
                if (lines.any { ComparePage.limits.containsMatchIn(it.text) }) {
                    block(store)
                    throw CompareExit("平台今天限制访问，已停止")
                }
                lastSeen=ReplaySeen(p.frame,p.state,lines)
                process(bitmap,lines,mask)
            }.also {
                trace("capture frame=${p.frame} masks=${mask.layers.size} ocr=$ocr ms="+(SystemClock.elapsedRealtime()-start))
            }
            suspend fun trailing(superseded:(()->Boolean)?):ComparePage {
                check()
                val phase=if (!cartRead) null else if (superseded!=null) "row_overlap" else "after_ocr"
                val latest=service.observeCompare(store,phase,trace,superseded)
                check()
                validate(store,latest)
                return latest
            }
            if (cartRow && store==Store.JD && frames!=null)
                return@visible frames.decodeRow(p,changes,::decode,::trailing)
            val result=decode()
            // Result crops were bound to the tree immediately after capture.
            // A later animation cannot change the pixels already read.
            if (resultFrame!=null) {
                check()
                return@visible result
            }
            val latest=trailing(null)
            if (frames!=null) frames.complete(p,latest) else verify(latest)
            result
        } finally { bitmap.recycle() }
    }

    override suspend fun product(site:Store,p:ComparePage) = readProduct(site,p,false)
    override suspend fun recoveryProduct(site:Store,p:ComparePage) = readProduct(site,p,true)

    override suspend fun entryProduct(site:Store,p:ComparePage) = readProduct(site,p,true,entry=true)

    private suspend fun readProduct(site:Store,p:ComparePage,recovery:Boolean,entry:Boolean=false):ProductRead {
        if (!p.detail || p.cart || p.headedCart) throw CompareHold("请先打开商品详情或规格面板")
        return capture(site,p,recovery || p.selected.isEmpty() || p.qty == 0 || p.cells.size < 12,judged=true) { picture, lines, mask ->
            val all = mask.visible(p.cells) + lines
            val review=entry && cartFlow.scanPanels && SkuEntry.reviewSheet(p)
            val label=if (entry && cartFlow.scanPanels) SkuEntry.toolbarAdd(p,lines,review) else null
            val reviewed=label?.takeIf { review }
            val box = CompareImages.productBox(p, all,reviewed!=null)
            mask.readRegion(box,if (p.sheet) "规格面板" else "商品主图",p.cells,all,p.sheet,readAround=around(p.window))
            p.cells.filter { it.selected || it.checked==true || it.label.startsWith("已选") }
                .forEach { mask.requireVisible(it.rect,"已选规格") }
            val stop=CandidateBinding.productEnd(all,p.height)
            val facts = all.filter { it.y < stop && it.y > p.height*.04 && ComparePage.safeText(it.text) &&
                (it.rect.overlaps(box) || it.selected || it.checked == true || ComparePage.shopName.matches(it.label) ||
                    it.label.startsWith("已选") || it.label.startsWith("数量") ||
                    !p.sheet && it.text.length in 8..80 && it.y < minOf(box.bottom + p.height*.23,p.height*.72)) }
                .map { it.text }.distinct().take(32)
            if (!recovery && facts.isEmpty() && p.selected.isEmpty()) throw CompareHold("请回到商品主图或展开已选规格")
            // Keep coordinates locally. A recommendation below the title is never identity proof.
            val evidence=if (!recovery) emptyList() else lines.filter {
                it.y<stop && it.y>p.height*.04 && ComparePage.safeText(it.text) &&
                    (it.rect.overlaps(box) || ComparePage.shopName.matches(it.label) ||
                        it.text.length in 5..120 && it.y < minOf(box.bottom+p.height*.23,p.height*.72))
            }
            val toolbar=if (entry) CompareImages.toolbarBox(p,all,mask,reviewed)?.let {
                CompareImages.crop(picture,it,all,toolbar=true)
            } else null
            val prompt=if (toolbar!=null) SkuEntry.visualPrompt(p,lines) else null
            ProductRead(CompareImages.crop(picture,box,all),facts,evidence,toolbar,prompt,
                if (toolbar!=null) label else null)
        }
    }

    override suspend fun cards(site: Store, p: ComparePage, cards: List<Listing>): List<Candidate> {
        var frame=p
        val needTitle=site==Store.TB && cards.any { it.visualAnchor!=null }
        return capture(site,p,needTitle,resultFrame={ frame=it }) { image, lines, mask ->
            val regions=frame.resultRegions(cards)
            trace("results frame="+frame.frame+" visible="+regions.size+" requested="+cards.size)
            val words=p.cells+frame.cells
            regions.mapNotNull { (listing,box) ->
                mask.requireResultCard(site,box,"候选商品")
                val row=if (listing.visualAnchor==null) listing else {
                    val title=TaobaoResults.imageTitle(box,lines,listing.shop) ?: return@mapNotNull null
                    listing.copy(title=title)
                }
                Candidate(row,CompareImages.crop(image,box,words),PickerEvidence.placeholder(box,image::getPixel))
            }
        }
    }

    // A visually identified WebView is only a hint for this fresh read.
    // Separate title and SKU visits legitimately cover the cart behind them.
    private fun requireCartPixels(p:ComparePage,words:List<Cell>) {
        if (p.state.optBoolean("cartVisualCandidate") && !CartSurface.visual(words,p.width,p.height))
            throw CompareHold("请露出购物车标题和底部结算栏","cart_visual_changed")
    }

    private suspend fun slice(site: Store, p: ComparePage, frames:CartReadSequence?=null,
                              hint:JdCartHint?=null): CartSlice {
        if (!p.cart && !p.headedCart && !p.state.optBoolean("cartHeaderCandidate") || p.sheet)
            throw CompareHold("请回到"+site.title+"购物车")
        return capture(site,p,true,frames) { image,lines,mask ->
            val native=mask.visible(p.cells)
            if (CartSku.panel(lines+native,p.width,p.height)!=null) throw CompareHold("请先收起规格面板")
            requireCartPixels(p,lines+native)
            mask.selectedRow(p.cells+lines,p.width,p.height)
            mask.footer(p.cells+lines,p.width,p.height,false)
            val cells=CompareImages.cart(image,lines,p,mask,bridge::imageText)
            val labels=native.filter { it.y<p.height*.23 && it.label.contains("购物车") }
            val found=CartSku.inventory(site,p.width,p.height,cells+labels) {
                CartSpecArrow.find(p.width,p.height,it.rect,image::getPixel)
            }
            for (mark in found.rows) {
                mask.requireVisible(mark.box,"商品勾选框")
                mask.row(mark.row,p.width,p.height)
            }
            if (hint!=null && !found.empty && hint.visible(found,cells,p.width,p.height))
                found.copy(itemHint=true) else found
        }
    }

    override suspend fun inventory(site: Store, target: CartTarget): Inventory {
        val hint=JdCartHint(target)
        val scan=CartScan(target,store=site)
        for (i in 0..11) {
            val frames=CartReadSequence(site)
            suspend fun sample():Pair<ComparePage,CartSlice> {
                val page=cartObservation(site,"inventory")
                return page to slice(site,page,frames,hint)
            }
            val (p,snapshot)=if (i!=0 || cartArrival?.sent!=true) sample() else {
                var possible=false
                waitForCart("inventory","购物车仍在加载，请稍后继续") {
                    val layouts=cartArrival.layouts
                    val (page,first)=sample()
                    if (layouts!=cartArrival.layouts) {
                        possible=possible || first.itemHint || first.rows.any { target.owns(it.row) }
                        trace("cart_arrival discard_shifted window="+page.window)
                        return@waitForCart null
                    }
                    cartArrival.settled()
                    if (possible && (first.empty || !first.itemHint && first.rows.none { target.owns(it.row) }))
                        throw CompareHold("购物车布局变化，请露出刚才的商品后继续","cart_row_shifted")
                    page to first
                }
            }
            val result=scan.inspect(snapshot,i+1,trace) {
                val next=frames.take() ?: cartObservation(site,"inventory")
                if (next.identity!=p.identity)
                    throw CompareHold("购物车正在变化，请等加载完成后继续")
                slice(site,next,frames,hint)
            }
            if (result!=null) return result
            if (i==11 || p.scrollNode(true)==null || !act(site,p,ReadAction.FORWARD)) break
        }
        return Inventory(null,null)
    }

    /** A blank clickable parent must still own exactly the same visible label at dispatch. */
    private fun CompareLive.captionStillBound(button:JSONObject):Boolean {
        if (page.label(button).isNotBlank()) return true
        val caption=SkuEntry.caption(page,button)
        if (caption.isBlank()) return false
        val child=page.nodes.singleOrNull { it!==button && page.label(it)==caption && page.descendant(it,button) }
            ?: return false
        val live=views[child.getString("ref")] ?: return false
        if (!live.refresh() || !live.isVisibleToUser || live.isPassword || live.isClickable || live.isEditable ||
            live.isCheckable || live.windowId!=page.window || live.packageName?.toString()!=page.pkg) return false
        val raw=listOfNotNull(live.text?.toString(),live.contentDescription?.toString()).distinct().joinToString(" ")
        val rect=android.graphics.Rect().also { live.getBoundsInScreen(it) }
        return child.optString("text")==raw && child.box()==Box(rect.left,rect.top,rect.right,rect.bottom)
    }

    override suspend fun addOne(site: Store, target: CartTarget, sheet: ReplaySheet): Boolean {
        sheet.visual?.let {
            if (sheet.item!=target.item || sheet.shop!=target.shop || sheet.qty!=target.qty ||
                sheet.window!=it.page.window || sheet.add!=it.footer?.rect) return false
            val sent=pickerGesture(site,PickerMove(it,null),sheet.qty)
            if (sent) delay(850)
            return sent
        }
        beforeInteraction()
        ribbon.prepare(sheet.add)
        val sent=try {
            delay(90)
            val snapshot=live(site)
            val p=snapshot.page
            if (p.binding(target,sheet.options,sheet.proof,sheet.fromPicker)!=sheet) return false
            val button=p.addButton(sheet.fromPicker) ?: return false
            val box=button.box()
            if (service.compareCovered(p.state,box) || !snapshot.captionStillBound(button)) return false
            val view=snapshot.views[button.getString("ref")] ?: return false
            if (!view.refresh() || !view.isVisibleToUser || view.isPassword || !view.isEnabled ||
                !view.isClickable || view.isCheckable || view.isEditable || view.windowId!=sheet.window ||
                view.packageName?.toString()!=site.pkg || view.canOpenPopup() ||
                view.actionList.any { it.id==AccessibilityNodeInfo.ACTION_EXPAND ||
                    it.id==AccessibilityNodeInfo.ACTION_CLICK && SkuEntry.opensOptions(it.label) }) return false
            val rect=android.graphics.Rect().also { view.getBoundsInScreen(it) }
            val text=listOfNotNull(view.text?.toString(),view.contentDescription?.toString()).distinct().joinToString(" ")
            if (Box(rect.left,rect.top,rect.right,rect.bottom)!=box || text!=button.optString("text") ||
                service.compareStore()!=site) return false
            check()
            service.compareTarget(site,p.window,box,"加入购物车按钮")
            val point=p.tapPoint(button,ReadAction.PANEL,box) ?: return false
            service.compareTarget(site,p.window,point,"加入购物车按钮")
            service.tapComparePoint(point,check) {
                expect(ExpectedEvent(site,AccessibilityEvent.TYPE_VIEW_CLICKED,SystemClock.elapsedRealtime()+800,
                    box,window=p.window,tap=point))
                trace("add gesture sent=true")
            }
        } catch (cover: CompareObstruction) {
            trace("add blocked "+cover.diagnostic())
            return false
        } finally { ribbon.finish() }
        delay(850)
        return sent
    }

    override suspend fun checkOne(site: Store, target: CartTarget, mark: CartMark): Boolean {
        val p=page(site)
        if (mark.checked || !target.owns(mark.row) ||
            !target.matches(listOf(mark.row.title,mark.row.sku))) return false
        val read=if (mark.focus!=null) bindTarget(site,target,mark.focus) ?: return false
            else CartScan(target).accept(slice(site,p)) ?: return false
        if (read.selected!=0 || read.mark!=mark) return false
        beforeInteraction()
        ribbon.prepare(mark.box)
        val sent=try {
            delay(100)
            val fresh=live(site).page
            if (p.identity!=fresh.identity || p.selected!=fresh.selected) return false
            service.checkCompareRow(site,fresh,mark,check,::clearDisplay) {
                expect(ExpectedEvent(site,AccessibilityEvent.TYPE_VIEW_CLICKED,SystemClock.elapsedRealtime()+900,mark.box,window=p.window))
            }
        } catch (cover: CompareObstruction) {
            trace("check blocked "+cover.diagnostic())
            return false
        } finally { ribbon.finish() }
        delay(800)
        return sent
    }

    private data class RowFrame(val info: SkuRow, val crop: ByteArray,
                                val titles: List<String>)
    private fun focusedTotal(site: Store, p: ComparePage, image: Bitmap, words: List<Cell>): Long? {
        val bottom=words.singleOrNull { it.y>p.height*.74 && it.x>p.width*.6 && it.text.contains("结算") } ?: return null
        val top=bottom.y-p.height/18
        val height=minOf(p.height-top,p.height/9)
        val width=bottom.rect.left
        if (width !in p.width/2..p.width || height<=0) return null
        val part=Bitmap.createBitmap(image,0,top,width,height)
        try {
            val big=Bitmap.createScaledBitmap(part,width*2,height*2,true)
            try {
                val lines=CompareImages.ocr(bridge.imageText(big)).map { word ->
                    val b=word.rect
                    word.copy(rect=Box(b.left/2,top+b.top/2,b.right/2,top+b.bottom/2))
                }
                return CartSku.fallbackTotal(site,words,p.width,p.height,lines)
            } finally { big.recycle() }
        } finally { part.recycle() }
    }

    override suspend fun cartScene(site:Store,entry:ComparePage)=scene(site,entry,false)
    override suspend fun targetScene(site:Store)=scene(site,cartObservation(site,"inventory"),true)

    private suspend fun scene(site:Store,entry:ComparePage,inventory:Boolean):CartScene {
        if (!entry.isCartSurface() || entry.protected || entry.blocked || ComparePopup.blocking(entry))
            throw CompareHold("请在购物车露出勾选商品","cart_scene_unavailable")
        return capture(site,entry,true,CartReadSequence(site),cartRow=true) { image,lines,mask ->
            val words=lines+entry.cells
            if (CartSku.panel(lines+mask.visible(entry.cells),entry.width,entry.height)!=null)
                throw CompareHold("请先收起购物车的规格弹层")
            requireCartPixels(entry,lines+mask.visible(entry.cells))
            val cells=CompareImages.cart(image,lines,entry,mask)
            CartScene.prepare(site,entry.window,entry.width,entry.height,cells,inventory,
                { CartSpecArrow.find(entry.width,entry.height,it.rect,image::getPixel) },
                { area -> CompareImages.crop(image,area,words,limit=1152) })
        }
    }

    override suspend fun bindTarget(site:Store,target:CartTarget,focus:CartRowFocus):Inventory? {
        val p=cartObservation(site,"inventory")
        if (focus.site!=site || p.window!=focus.window || !p.isCartSurface() || p.sheet || p.protected ||
            p.blocked || ComparePopup.blocking(p)) return null
        return capture(site,p,true,CartReadSequence(site),cartRow=true) { image,lines,mask ->
            val words=lines+mask.visible(p.cells)
            requireCartPixels(p,words)
            if (CartSku.panel(words,p.width,p.height)!=null) return@capture null
            val cells=CompareImages.cart(image,lines,p,mask,bridge::imageText)
            val read=focus.bind(p.width,p.height,cells,target) ?: return@capture null
            val mark=read.mark ?: return@capture null
            mask.footer(cells,p.width,p.height,false)
            mask.requireVisible(mark.box,"商品勾选框")
            mask.row(mark.row,p.width,p.height)
            read.copy(mark=mark.copy(visualStamp=focus.stamp(mark.row,image::getPixel)))
        }
    }

    private suspend fun row(site: Store, p: ComparePage, photo: Boolean, frames:CartReadSequence,
                            quote: Boolean=false, afterReturn:Boolean=false): RowFrame {
        if (!p.cart && !p.headedCart && !p.state.optBoolean("cartHeaderCandidate"))
            throw CompareHold("请打开"+site.title+"购物车，单独勾选要比的商品")
        return capture(site,p,true,frames,cartRow=true) { image, lines, mask ->
            val native=mask.visible(p.cells)
            if (CartSku.panel(lines+native,p.width,p.height)!=null)
                throw CompareHold("请先收起规格面板，露出已勾选的商品",if (afterReturn) "sheet_loading" else "")
            requireCartPixels(p,lines+native)
            mask.selectedRow(p.cells+lines,p.width,p.height)
            mask.footer(p.cells+lines,p.width,p.height,quote)
            val cells=CompareImages.cart(image,lines,p,mask,bridge::imageText)
            val arrow={ spec:Cell -> CartSpecArrow.find(p.width,p.height,spec.rect,image::getPixel) }
            val item=try {
                val focus=cartFlow.focused(site)
                if (focus!=null) {
                    if ((focus.returnCheck || !quote && !afterReturn) && focus.window!=p.window)
                        throw CompareHold("重新核对当前购物车","focus_window")
                    focus.bind(p.width,p.height,cells,arrow)
                } else CartSku.locate(site,p.width,p.height,cells,arrow)
            } catch (failed:CompareHold) {
                mask.missing(failed,p.cells+lines,p.width,p.height)
                if (quote || afterReturn || failed.restart || !failed.observation.startsWith("row_missing ")) throw failed
                throw CompareHold(failed.hint,failed.observation,
                    missingRow=MissingRow.from(p,mask,cells))
            }
            mask.row(item,p.width,p.height)
            val clip=if (item.summaryOnly && afterReturn) {
                val area=item.arrow
                CompareImages.crop(image,Box(item.crop.left,maxOf(item.crop.top,area.top-p.height/60),
                    item.crop.right,item.crop.bottom),lines+p.cells)
            } else if (photo) CompareImages.crop(image,item.crop,lines+p.cells) else ByteArray(0)
            val total=if (quote && item.total==null) focusedTotal(site,p,image,cells) else item.total
            val titles=if (photo) native.filter { c ->
                c.rect.overlaps(item.crop) && c.y in item.crop.top..item.arrow.y &&
                    c.rect.height<p.height*.08 && c.rect.width>p.width*.17 &&
                    ComparePage.safeText(c.text) && c.text.length>=4
            }.map { it.text }.distinct().take(4) else emptyList()
            val bound=if (!quote && cartFlow.needsTitle(site,item))
                CartTitleGuard.titleFragment(item,image,bridge::imageText) else item
            RowFrame(bound.copy(total=total),clip,titles)
        }
    }

    override fun pendingCartRead(site:Store)=cartFlow.pending(site)
    override suspend fun cartEvidence(site:Store,progress:(String)->Unit,entry:ComparePage?):CartEvidence =
        cartFlow.read(this,site,progress,entry=entry)

    private suspend fun <T:Any> waitForCart(phase:String,hint:String,read:suspend ()->T?) =
        awaitCartRead(phase,SystemClock::elapsedRealtime,trace,{ changes.awaitChange(); check() },hint=hint,sample=read)

    override suspend fun stableRow(site:Store,saved:SkuRow?,entry:ComparePage?):CartFrame {
        val frames=CartReadSequence(site,entry)
        var previous:Pair<ComparePage,RowFrame>?=null
        var prior:SkuRow?=null
        var mismatch=false
        val (screen,confirmed)=observeCartRows<Pair<ComparePage,RowFrame>>(site,
            info={ it.second.info },trace=trace) { confirm ->
            if (!confirm) previous=null
            val (p,frame)=waitForCart("row","请回到"+site.title+"原购物车，露出已勾选商品") {
                val current=frames.take() ?: cartObservation(site,"row")
                if (!current.isCartSurface() || current.sheet && saved!=null) return@waitForCart null
                current to row(site,current,confirm,frames,afterReturn=saved!=null)
            }
            if (saved!=null && !saved.sameProduct(frame.info)) {
                val item=frame.info
                trace("row mismatch title="+(saved.title.keyText()!=item.title.keyText())+
                    " spec="+(saved.sku.keyText()!=item.sku.keyText())+" shop="+
                    (saved.shop.keyText()!=item.shop.keyText())+" qty="+(saved.qty!=item.qty))
                if (mismatch || saved.qty!=item.qty || saved.sku.keyText()!=item.sku.keyText())
                    throw CompareHold("返回后商品、规格或件数已变化，请重新核对","row_changed",true)
                // A single torn title/shop read cannot replace the original. Require two
                // fresh matching observations even if the next frame matches again.
                mismatch=true
                throw CompareHold("正在重新核对原商品","frame_changed")
            }
            if (confirm && previous?.first?.identity!=p.identity) {
                previous=null
                throw CompareHold("购物车窗口还在变化","window_switch")
            }
            prior=previous?.second?.info
            (p to frame).also { previous=it }
        }
        trace("sku_row qty="+confirmed.info.qty+" frame="+screen.frame+" titleCut="+CartTitle.incomplete(confirmed.info.title))
        return CartFrame(screen,confirmed.info,requireNotNull(prior),confirmed.crop,confirmed.titles)
    }

    override suspend fun openCartVisit(site:Store,frame:CartFrame,kind:CartVisit,sent:()->Unit) {
        val screen=frame.page
        val item=frame.row
        check(!item.summaryOnly)
        val title=kind==CartVisit.TITLE
        val box=if (title) item.titleBox ?: throw CompareHold("没能定位该行商品名称，请让标题完整露出") else item.arrow
        val label=if (title) "商品名称" else "灰色规格箭头"
        var first=true
        visible(site,screen) {
            if (!first) {
                val now=row(site,cartObservation(site,"recheck"),false,CartReadSequence(site)).info
                if (!item.stable(now) || title && item.titleBox!=now.titleBox)
                    throw CompareHold("商品行位置变了，请重新核对","row_changed",true)
            }
            first=false
            beforeInteraction()
            ribbon.prepare(box)
            try {
                delay(120)
                val latest=cartObservation(site,"rebind")
                service.compareTarget(site,screen.window,box,label)
                val region=latest.nodes.filter { (if (title) it.box().contains(Box(box.x,box.y,box.x+1,box.y+1))
                    else it.box().contains(box)) && it.optBoolean("clickable") }
                    .minByOrNull { it.box().width*it.box().height }?.box() ?: box
                val onDispatch:()->Unit={
                    sent()
                    expect(ExpectedEvent(site,AccessibilityEvent.TYPE_VIEW_CLICKED,SystemClock.elapsedRealtime()+1000,
                        region,window=screen.window))
                    trace((if (title) "sku_title" else "sku_arrow")+" frame="+latest.frame)
                }
                val opened=if (title) service.openCartTitle(site,screen,latest,frame.prior,item,check,onDispatch,::clearDisplay)
                    else service.openCartSpec(site,screen,latest,item,check,onDispatch,::clearDisplay)
                if (!opened) throw CompareHold(label+"入口已变化，请让该商品完整显示")
            } finally { ribbon.finish() }
        }
    }

    override suspend fun observeVisit(site:Store,kind:CartVisit,row:SkuRow):CartVisitRead {
        if (kind!=CartVisit.OPTIONS || !cartFlow.scanPanels || cartFlow.judging) return visitFrame(site,kind,row)
        val previous=cartFlow.scanArea(site)
        val first=visitFrame(site,kind,row,previous)
        fun view(read:CartVisitRead)=read.options?.viewport ?: PanelView.incomplete()
        val area=view(first).area
        cartFlow.rememberArea(site,area)
        val scan=PanelScan<CartVisitRead>(::view,{ old,action ->
            // visitFrame already compared two independent screenshots. Only a
            // disclosure tap needs another coordinate binding before dispatch.
            val fresh=if (action.expand==null) old else visitFrame(site,kind,row,area)
            if (fresh!==old && !view(old).samePlace(view(fresh)) || !movePanel(site,view(fresh),action))
                PanelView.incomplete()
            delay(640)
            visitFrame(site,kind,row,area)
        },trace)
        val pages=scan.read(first,rewind=previous!=null) ?: PanelView.incomplete()
        val options=pages.map { requireNotNull(it.options) }
        return pages.last().copy(options=options.last().copy(
            selected=options.flatMap { it.selected }.distinct(),
            visible=options.flatMap { it.visible }.distinct().take(120),
            pages=options.map { it.photo }))
    }

    /** SCROLL from the model: one swipe on the sheet's own track, never a tap. */
    override suspend fun scrollVisit(site:Store,kind:CartVisit,row:SkuRow,read:CartVisitRead):CartVisitRead {
        val view=read.options?.viewport ?: throw CompareHold("规格面板没有看全，请核对后继续","sheet_scroll")
        if (!movePanel(site,view,PanelMotion(true))) throw CompareHold("规格面板没能滑动，请核对后继续","sheet_scroll")
        trace("sku_sheet scroll window="+view.page.window)
        delay(640)
        return visitFrame(site,kind,row,view.area)
    }

    private suspend fun visitFrame(site:Store,kind:CartVisit,row:SkuRow,area:Box?=null):CartVisitRead {
        val detail=kind==CartVisit.TITLE
        val label=if (detail) "商品详情" else "已选规格面板"
        var prior:List<Any>?=null
        var misses=0
        var last:ComparePage?=null
        val frames=CartReadSequence(site)
        return try { waitForCart(if (detail) "detail" else "sheet","还没看到"+site.title+label+"，页面稳定后点继续") {
            val p=frames.take() ?: cartObservation(site,if (detail) "detail" else "sheet")
            last=p
            if (detail && (p.cart || p.headedCart || p.resultsHeader)) {
                prior=null
                return@waitForCart null
            }
            val read=capture(site,p,true,frames) { image,lines,mask ->
                val words=mask.visible(p.cells)+lines
                if (detail) {
                    if (!CartTitle.productPage(p,words)) return@capture null
                    val title=CartTitle.region(row,words,p.width,p.height)
                    if (title==null) CartVisitRead(p)
                    else {
                        mask.requireVisible(title.box,"商品标题")
                        CartVisitRead(p,title=TitleRead(title.titles,CompareImages.crop(image,title.box,words,limit=1100)))
                    }
                } else {
                    val origin=cartFlow.visitOrigin(site)
                    // A new window of the same app right after this reader's own arrow tap.
                    // The selection model, not the sheet's wording, decides what is selected.
                    val opened=origin!=null && p.window>=0 && p.window!=origin &&
                        p.pkg==site.pkg && !p.isCartSurface() && !p.protected && !p.blocked
                    val headed=CartSku.panel(words,p.width,p.height,area)
                    val box=headed
                        ?: (if (opened) CartSku.openedSheet(words,p.width,p.height) else null)?.also {
                            if (area==null) trace("sku_sheet opened window="+p.window+" origin="+origin)
                        } ?: return@capture null
                    // The whole opened sheet is taller than a headed panel; capture it as a picker.
                    val whole=headed==null
                    mask.readRegion(box,"已选规格面板",p.cells,words,true,row.sku)
                    val inside=words.filter { box.contains(it.rect) && ComparePage.safeText(it.text) }
                    val selected=inside.filter { it.selected || it.checked==true || it.label.startsWith("已选") }
                        .map { it.text }.distinct().take(14)
                    if (inside.size<2) return@capture null
                    CartVisitRead(p,options=OptionsRead(selected,inside.map { it.text }.distinct().take(42),
                        if (whole) CompareImages.crop(image,box,words,1200,picker=true)
                        else CompareImages.crop(image,box,words,limit=1024),
                        PanelView(p,box,inside,pixel=image::getPixel,shared=whole)))
                }
            }
            if (read==null) { prior=null; return@waitForCart null }
            // An animated sheet can briefly contain the heading without its selected options.
            // Compare fresh, independent captures before accepting the second one.
            val fingerprint=listOf(p.identity,read.title?.titles.orEmpty(),read.options?.selected.orEmpty().sorted(),
                read.options?.visible.orEmpty().filterNot { it.contains("¥") || it.contains("￥") }.distinct().sorted())
            val stable=prior==fingerprint
            prior=fingerprint
            if (!stable || detail && read.title==null && ++misses<3) return@waitForCart null
            trace(if (detail) "sku_title_read lines="+read.title?.titles.orEmpty().size else
                "sku_sheet selected="+read.options!!.selected.size+" frame="+p.frame)
            read
        } } catch (e:CompareHold) {
            if (e.observation.startsWith("cart_timeout_") && last?.let { cartFlow.returnedManually(site,it) }==true)
                throw CompareHold("已回到购物车，没读到"+label+"，请点继续重新核对该行","visit_closed",true)
            throw e
        }
    }

    override suspend fun leaveVisit(site:Store,read:CartVisitRead,sent:()->Unit) {
        beforeInteraction()
        val p=waitForCart("before_back","正在等待原窗口稳定，请稍后继续") {
            cartObservation(site,"before_back")
        }
        if (p.identity!=read.page.identity || p.selected!=read.page.selected || p.qty!=read.page.qty ||
            p.nodes.isEmpty() || p.sheet!=read.page.sheet || p.isCartSurface()!=read.page.isCartSurface() ||
            p.detail!=read.page.detail || p.state.optBoolean("screenReady").not())
            throw CompareHold("页面或已选项已变，请核对后继续","visit_changed")
        check()
        if (!service.performGlobalAction(android.accessibilityservice.AccessibilityService.GLOBAL_ACTION_BACK))
            throw CompareHold("请手动返回购物车")
        sent()
        trace("sku_back frame="+p.frame)
        changes.awaitChange()
    }

    override suspend fun cartTotal(site: Store, row: SkuRow): Long? {
        val frames=CartReadSequence(site)
        return try {
            observeCartRows<SkuRow>(site,row,quote=true,info={ it },trace=trace) {
                changes.awaitChange()
                check()
                val current=frames.take() ?: cartObservation(site,"total")
                row(site,current,false,frames,quote=true).info
            }.total
        } catch (e: CompareHold) {
            if (e.observation!="unstable_total") throw e
            null
        }
    }

    override suspend fun readCart(site: Store, p: ComparePage, target: CartTarget): Observation {
        if (!p.cart && !p.headedCart) return Observation(p.frame,target,null,"还没确认到购物车")
        val read = CartReader.read(p.frame,site,target,p.cells,p.width,p.height)
        if (read.cents != null || read.note == "购物车正在重算") return read
        val visual = capture(site,p,true) { picture, lines, mask ->
            mask.selectedRow(p.cells+lines,p.width,p.height)
            mask.footer(p.cells+lines,p.width,p.height,true)
            CartReader.read(p.frame,site,target,CompareImages.cart(picture,lines,p,mask,bridge::imageText),p.width,p.height)
        }
        if (read.note == "请只勾选这件商品" && p.cells.any { it.checked != null } ||
            read.note == "底部结算件数与目标不一致") return read
        return if (visual.cents != null || read.note == "还没确认车里有没有" ||
            visual.note == "请只勾选这件商品") visual else read
    }
}
