package com.dealpilot.mobile

import android.content.Intent
import android.graphics.Bitmap
import android.os.Bundle
import android.os.SystemClock
import android.view.accessibility.AccessibilityEvent
import android.view.accessibility.AccessibilityNodeInfo
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.delay
import kotlinx.coroutines.withContext
import org.json.JSONObject

internal data class CompareLive(val page: ComparePage, val views: Map<String, AccessibilityNodeInfo>)
internal data class ProductRead(val crop: ByteArray, val words: List<String>)
internal data class CartEvidence(val row: SkuRow, val rowPhoto: ByteArray, val sheetPhoto: ByteArray,
                                val selected: List<String>, val visible: List<String>,
                                val titles: List<String> = emptyList(), val detailPhoto: ByteArray? = null)
internal data class Candidate(val listing: Listing, val photo: ByteArray)
internal data class ExpectedEvent(val site: Store, val type: Int, val until: Long,
                                  val box: Box? = null, val value: String? = null, val window: Int? = null) {
    fun accepts(pkg: String, kind: Int, at: Long, region: Box?, text: String, windowId: Int? = null): Boolean =
        pkg == site.pkg && type == kind && at <= until && (window==null || windowId==window) &&
            (box == null || region == box) &&
            (value == null || value == text)
}

internal interface ComparePort : ReplayPort {
    fun page(store: Store): ComparePage
    suspend fun next(store: Store): ComparePage = page(store)
    suspend fun waitPage(store: Store, ready: (ComparePage) -> Boolean): ComparePage
    suspend fun launch(store: Store)
    suspend fun back(site: Store)
    suspend fun act(site: Store, old: ComparePage, op: ReadAction, n: JSONObject? = old.find(op), q: String = ""): Boolean
    suspend fun product(site: Store, p: ComparePage): ProductRead
    suspend fun cards(site: Store, p: ComparePage, cards: List<Listing>): List<Candidate>
    suspend fun readCart(site: Store, p: ComparePage, target: CartTarget): Observation
    suspend fun cartEvidence(site: Store, progress: (String)->Unit): CartEvidence =
        error("Cart evidence unavailable")
    suspend fun cartTotal(site: Store, row: SkuRow): Long? = error("Cart observation unavailable")
    fun encode(bytes: ByteArray): String = CompareImages.encoded(bytes)
    fun pair(images: List<ByteArray>, first: Int): String = CompareImages.numbered(images,first)
}

/** Only the dedicated replay methods may dispatch a permitted add or single-row check. */
internal class CompareTools(
    private val service: PhoneAccessibilityService,
    private val check: () -> Unit,
    private val hide: (Boolean) -> Unit,
    private val expect: (ExpectedEvent) -> Unit,
    private val block: (Store) -> Unit,
    private val trace: (String) -> Unit,
    private val changes: ObservationPulse = ObservationPulse(),
    private val observedSearch: Boolean = false,
    private val awaitRelease: suspend () -> Unit = {},
    private val waiting: (String) -> Unit = {}
) : ComparePort {
    private val bridge get() = (service.application as MobileApplication).controller.bridge
    private val coverWait=CoverWait(SystemClock::elapsedRealtime, {
        changes.awaitChange()
        check()
    },waiting,trace)

    private suspend fun beforeInteraction() {
        awaitRelease()
        check()
    }

    private suspend fun <T> visible(site: Store, p: ComparePage, work: suspend ()->T): T {
        var first=true
        return coverWait.read({ service.compareMask(site,p.window) }) {
            beforeInteraction()
            if (!first) {
                val fresh=next(site)
                if (p.identity!=fresh.identity || p.selected!=fresh.selected || p.qty!=fresh.qty ||
                    p.cart!=fresh.cart || p.sheet!=fresh.sheet)
                    throw CompareHold("页面或所选商品已变化，请核对后继续")
            }
            first=false
            try {
                work()
            } catch (e: CompareHold) {
                if (e.observation!="window_moving") throw e
                trace("cover frame_discarded")
                val next=next(site)
                if (next.identity!=p.identity || next.qty!=p.qty || next.selected!=p.selected ||
                    p.cart!=next.cart || p.sheet!=next.sheet) throw CompareHold("页面或商品已变化，请重新核对")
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
    override suspend fun next(store: Store): ComparePage {
        repeat(3) { attempt ->
            changes.awaitChange()
            check()
            val start=SystemClock.elapsedRealtime()
            try {
                val p=service.observeCompare(store)
                check()
                validate(store,p)
                return p
            } catch (e: CompareHold) {
                if (e.observation!="tree_timeout" || attempt==2) throw e
                trace("tree_timeout attempt=${attempt+1}")
            } finally {
                val ms=SystemClock.elapsedRealtime()-start
                if (ms>800) trace("observation ms=$ms")
            }
        }
        throw CompareHold("页面加载较慢，请稍后继续")
    }
    override fun page(store: Store) = live(store).page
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
        throw CompareHold("请打开"+store.title+"的对应页面再继续")
    }

    override suspend fun launch(store: Store) {
        beforeInteraction()
        if (service.compareStore() == store) return
        val i = service.packageManager.getLaunchIntentForPackage(store.pkg)
            ?: throw CompareExit("未检测到"+store.title)
        expect(ExpectedEvent(store, AccessibilityEvent.TYPE_WINDOW_STATE_CHANGED, SystemClock.elapsedRealtime()+800))
        trace("open_"+store.code)
        val start=SystemClock.elapsedRealtime()
        runCatching { service.startActivity(i.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)) }
            .getOrElse { throw CompareHold("请打开"+store.title+"后继续") }
        trace("launch dispatched ms="+(SystemClock.elapsedRealtime()-start))
        // Wait for the package first. Do not walk the whole tree while the app is starting.
        repeat(22) {
            changes.awaitChange()
            check()
            if (withContext(Dispatchers.IO) { service.compareStore() } == store) {
                check()
                trace("foreground "+store.code+" ms="+(SystemClock.elapsedRealtime()-start))
                return
            }
        }
        throw CompareHold("请打开"+store.title+"后继续")
    }

    override suspend fun back(site: Store) {
        beforeInteraction()
        val p = page(site)
        if (p.nodes.isEmpty()) throw CompareHold("请手动返回上一页")
        expect(ExpectedEvent(site, AccessibilityEvent.TYPE_WINDOW_STATE_CHANGED, SystemClock.elapsedRealtime()+800))
        check()
        if (!service.performGlobalAction(android.accessibilityservice.AccessibilityService.GLOBAL_ACTION_BACK))
            throw CompareHold("请手动返回上一页")
        trace("back")
        delay(530)
    }

    override suspend fun act(site: Store, old: ComparePage, op: ReadAction, n: JSONObject?, q: String): Boolean {
        n ?: return false
        if (old.pkg != site.pkg) return false
        return visible(site,old) { dispatch(site,old,op,n,q) }
    }

    private suspend fun dispatch(site: Store, old: ComparePage, op: ReadAction, n: JSONObject, q: String): Boolean {
        hide(true)
        val success = try {
            delay(80)
            val current = live(site)
            val fresh = current.page.rebind(old,n,op,q) ?: run {
                trace("$op blocked=rebind frame=${current.page.frame}")
                return false
            }
            val target=fresh.box()
            val area=if (op==ReadAction.FORWARD || op==ReadAction.BACKWARD)
                Box(target.x,target.y,target.x+1,target.y+1) else target
            val field=when (op) {
                ReadAction.TYPE,ReadAction.FOCUS,ReadAction.IME,ReadAction.SEARCH -> "搜索框"
                ReadAction.SUBMIT -> "搜索按钮"
                ReadAction.OPTION,ReadAction.PANEL -> "规格选项"
                ReadAction.CART -> "购物车入口"
                ReadAction.MORE,ReadAction.LESS -> "件数按钮"
                else -> "当前操作位置"
            }
            service.compareTarget(site,old.window,area,field)
            if (service.compareCovered(current.page.state,target)) return false
            val view = current.views[fresh.getString("ref")] ?: return false
            if (!view.refresh() || !view.isVisibleToUser || view.isPassword || view.packageName?.toString() != site.pkg ||
                view.windowId != old.window || !view.isEnabled || view.isCheckable) return false
            val b = android.graphics.Rect().also { view.getBoundsInScreen(it) }
            val text = listOfNotNull(view.text?.toString(),view.contentDescription?.toString()).distinct().joinToString(" ").take(300)
            if (fresh.box() != Box(b.left,b.top,b.right,b.bottom) || fresh.optString("text") != text ||
                service.compareStore() != site) return false
            val action = when (op) {
                ReadAction.IME -> {
                    val enter=AccessibilityNodeInfo.AccessibilityAction.ACTION_IME_ENTER.id
                    if (!view.isFocused || !view.isEditable || view.isShowingHintText ||
                        view.text?.toString()!=q || view.actionList.none { it.id==enter }) return false
                    enter
                }
                ReadAction.TYPE -> AccessibilityNodeInfo.ACTION_SET_TEXT
                ReadAction.FOCUS -> AccessibilityNodeInfo.ACTION_FOCUS
                ReadAction.FORWARD -> AccessibilityNodeInfo.ACTION_SCROLL_FORWARD
                ReadAction.BACKWARD -> AccessibilityNodeInfo.ACTION_SCROLL_BACKWARD
                else -> AccessibilityNodeInfo.ACTION_CLICK
            }
            val event = when (op) {
                ReadAction.TYPE -> AccessibilityEvent.TYPE_VIEW_TEXT_CHANGED
                ReadAction.FORWARD,ReadAction.BACKWARD -> AccessibilityEvent.TYPE_VIEW_SCROLLED
                else -> AccessibilityEvent.TYPE_VIEW_CLICKED
            }
            check()
            val args = if (op == ReadAction.TYPE) Bundle().apply {
                putCharSequence(AccessibilityNodeInfo.ACTION_ARGUMENT_SET_TEXT_CHARSEQUENCE,q)
            } else null
            service.compareTarget(site,old.window,area,field)
            expect(ExpectedEvent(site,event,SystemClock.elapsedRealtime()+800,target,q.takeIf { op==ReadAction.TYPE },old.window))
            val dispatched=view.performAction(action,args)
            trace("$op frame=${current.page.frame} window=${old.window} sent=$dispatched")
            dispatched
        } finally { hide(false) }
        // ObservedSearch waits for the next frame itself. Preserve the detail flow's timing.
        if (!observedSearch || op !in setOf(ReadAction.FOCUS,ReadAction.TYPE,ReadAction.SUBMIT,ReadAction.IME,ReadAction.SEARCH))
            delay(if (op==ReadAction.FOCUS || op==ReadAction.TYPE) 360 else 620)
        return success
    }

    private suspend fun <T> capture(store: Store, p: ComparePage, ocr: Boolean,
                                    process: (Bitmap,List<Cell>,CompareMask) -> T): T = visible(store,p) {
        hide(true)
        val shot=try {
            delay(150)
            service.compareImage(store,p.window,check)
        } finally { hide(false) }
        val bitmap=shot.bitmap
        val mask=shot.mask
        try {
            val before=service.observeCompare(store)
            check()
            validate(store,before)
            if (p.identity!=before.identity || p.selected!=before.selected || p.qty!=before.qty ||
                bitmap.width!=p.width || bitmap.height!=p.height) throw CompareHold("画面变了，请确认后继续")
            val start=SystemClock.elapsedRealtime()
            val result=withContext(Dispatchers.Default) {
                val lines=if (ocr) mask.visible(CompareImages.ocr(bridge.imageText(bitmap))) else emptyList()
                if (lines.any { ComparePage.gate.containsMatchIn(it.text) }) throw CompareHold("请先完成登录或验证")
                if (lines.any { ComparePage.limits.containsMatchIn(it.text) }) {
                    block(store)
                    throw CompareExit("平台今天限制访问，已停止")
                }
                process(bitmap,lines,mask)
            }
            trace("capture frame=${p.frame} masks=${mask.layers.size} ocr=$ocr ms="+(SystemClock.elapsedRealtime()-start))
            val latest=service.observeCompare(store)
            check()
            validate(store,latest)
            if (latest.identity!=p.identity || latest.selected!=p.selected || latest.qty!=p.qty)
                throw CompareHold("商品选择变了，请重新确认")
            result
        } finally { bitmap.recycle() }
    }

    override suspend fun product(site: Store, p: ComparePage): ProductRead {
        if (!p.detail || p.cart || p.headedCart) throw CompareHold("请先打开商品详情或规格面板")
        return capture(site,p,p.selected.isEmpty() || p.qty == 0 || p.cells.size < 12) { picture, lines, mask ->
            val all = mask.visible(p.cells) + lines
            val box = CompareImages.productBox(p, all)
            mask.requireVisible(box,if (p.sheet) "规格面板" else "商品主图")
            p.cells.filter { it.selected || it.checked==true || it.label.startsWith("已选") }
                .forEach { mask.requireVisible(it.rect,"已选规格") }
            val stop = all.filter { it.y > p.height*.18 && Regex("为你推荐|猜你喜欢|看了又看").containsMatchIn(it.text) }
                .minOfOrNull { it.rect.top } ?: p.height
            val facts = all.filter { it.y < stop && it.y > p.height*.04 && ComparePage.safeText(it.text) &&
                (it.rect.overlaps(box) || it.selected || it.checked == true || ComparePage.shopName.matches(it.label) ||
                    it.label.startsWith("已选") || it.label.startsWith("数量") ||
                    !p.sheet && it.text.length in 8..80 && it.y < minOf(box.bottom + p.height*.23,p.height*.72)) }
                .map { it.text }.distinct().take(32)
            if (facts.isEmpty() && p.selected.isEmpty()) throw CompareHold("请回到商品主图或展开已选规格")
            ProductRead(CompareImages.crop(picture,box,all),facts)
        }
    }

    override suspend fun cards(site: Store, p: ComparePage, cards: List<Listing>): List<Candidate> {
        val out = capture(site,p,false) { image, _, mask ->
            cards.map {
                mask.requireVisible(it.node.box(),"候选商品")
                Candidate(it,CompareImages.crop(image,it.node.box(),p.cells))
            }
        }
        val fresh = page(site).listings()
        if (cards.any { card -> fresh.none { card.key == it.key && it.node.box() == card.node.box() } })
            throw CompareHold("搜索结果正在变化，请稍后继续")
        return out
    }

    private suspend fun slice(site: Store, p: ComparePage): CartSlice {
        if (!p.cart && !p.headedCart && !p.state.optBoolean("cartHeaderCandidate") || p.sheet)
            throw CompareHold("请回到"+site.title+"购物车")
        return capture(site,p,true) { image,lines,mask ->
            val native=mask.visible(p.cells)
            if (CartSku.panel(lines+native,p.width,p.height)!=null) throw CompareHold("请先收起规格面板")
            mask.selectedRow(p.cells+lines,p.width,p.height)
            mask.footer(p.cells+lines,p.width,p.height,false)
            val cells=CompareImages.cart(image,lines,p,mask)
            val labels=native.filter { it.y<p.height*.23 && it.label.contains("购物车") }
            val found=CartSku.inventory(site,p.width,p.height,cells+mask.visible(localQty(image,p,cells))+labels,
                { CartSku.stepper(p.width,p.height,it,image::getPixel) }) {
                CartSpecArrow.find(p.width,p.height,it.rect,image::getPixel)
            }
            for (mark in found.rows) {
                mask.requireVisible(mark.box,"商品勾选框")
                mask.row(mark.row,p.width,p.height)
            }
            found
        }
    }

    override suspend fun inventory(site: Store, target: CartTarget): Inventory {
        val scan=CartScan(target)
        for (i in 0..11) {
            val p=page(site)
            val snapshot=slice(site,p)
            val result=scan.accept(snapshot)
            if (result!=null) {
                val next=page(site)
                if (next.identity!=p.identity || snapshot!=slice(site,next))
                    throw CompareHold("购物车正在变化，请等加载完成后继续")
                trace("inventory rows="+snapshot.rows.size+" selected="+result.selected+" absent="+result.absent)
                return result
            }
            if (i==11 || p.scrollNode(true)==null || !act(site,p,ReadAction.FORWARD)) break
        }
        return Inventory(null,null)
    }

    override suspend fun addOne(site: Store, target: CartTarget, sheet: ReplaySheet): Boolean {
        beforeInteraction()
        hide(true)
        val sent=try {
            delay(90)
            val snapshot=live(site)
            val p=snapshot.page
            if (p.binding(target,sheet.options,sheet.proof)!=sheet) return false
            val button=p.addButton() ?: return false
            val box=button.box()
            if (service.compareCovered(p.state,box)) return false
            val view=snapshot.views[button.getString("ref")] ?: return false
            if (!view.refresh() || !view.isVisibleToUser || view.isPassword || !view.isEnabled ||
                !view.isClickable || view.isCheckable || view.isEditable || view.windowId!=sheet.window ||
                view.packageName?.toString()!=site.pkg) return false
            val rect=android.graphics.Rect().also { view.getBoundsInScreen(it) }
            val text=listOfNotNull(view.text?.toString(),view.contentDescription?.toString()).distinct().joinToString(" ")
            if (Box(rect.left,rect.top,rect.right,rect.bottom)!=box || text!=button.optString("text") ||
                service.compareStore()!=site) return false
            check()
            service.compareTarget(site,p.window,box,"加入购物车按钮")
            expect(ExpectedEvent(site,AccessibilityEvent.TYPE_VIEW_CLICKED,SystemClock.elapsedRealtime()+800,box,window=p.window))
            view.performAction(AccessibilityNodeInfo.ACTION_CLICK)
        } catch (cover: CompareObstruction) {
            trace("add blocked "+cover.diagnostic())
            return false
        } finally { hide(false) }
        delay(850)
        return sent
    }

    override suspend fun checkOne(site: Store, target: CartTarget, mark: CartMark): Boolean {
        val p=page(site)
        if (mark.checked || !target.owns(mark.row) || target.qty!=mark.row.qty ||
            !target.matches(listOf(mark.row.title,mark.row.sku))) return false
        val read=CartScan(target).accept(slice(site,p)) ?: return false
        if (read.selected!=0 || read.mark!=mark) return false
        beforeInteraction()
        hide(true)
        val sent=try {
            delay(100)
            val fresh=live(site).page
            if (p.identity!=fresh.identity || p.selected!=fresh.selected) return false
            service.checkCompareRow(site,fresh,mark,check) {
                expect(ExpectedEvent(site,AccessibilityEvent.TYPE_VIEW_CLICKED,SystemClock.elapsedRealtime()+900,mark.box,window=p.window))
            }
        } catch (cover: CompareObstruction) {
            trace("check blocked "+cover.diagnostic())
            return false
        } finally { hide(false) }
        delay(800)
        return sent
    }

    private data class RowFrame(val info: SkuRow, val crop: ByteArray,
                                val titles: List<String>, val closeUp: ByteArray?)
    private fun localQty(image: Bitmap, p: ComparePage, lines: List<Cell>): List<Cell> {
        // Full-frame OCR often drops the small ×1 chip. Re-read just the quantity column locally.
        val left=p.width*76/100
        val top=p.height/9
        val part=Bitmap.createBitmap(image,left,top,p.width-left,p.height*73/100)
        return try {
            CompareImages.ocr(bridge.imageText(part)).mapNotNull { cell ->
                val label=cell.text.replace(" ","")
                if (!Regex("""(?:[×xX]?[1-9]\d{0,2}|[+＋−-])""").matches(label)) return@mapNotNull null
                val b=cell.rect
                val box=Box(b.left+left,b.top+top,b.right+left,b.bottom+top)
                Cell(label,box).takeUnless { lines.any { old -> old.rect.overlaps(box) && old.text==label } }
            }
        } finally { part.recycle() }
    }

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

    private suspend fun row(site: Store, p: ComparePage, photo: Boolean, quote: Boolean=false): RowFrame {
        if (!p.cart && !p.headedCart && !p.state.optBoolean("cartHeaderCandidate"))
            throw CompareHold("请打开"+site.title+"购物车，单独勾选要比的商品")
        return capture(site,p,true) { image, lines, mask ->
            val native=mask.visible(p.cells)
            if (CartSku.panel(lines+native,p.width,p.height)!=null)
                throw CompareHold("请先收起规格面板，露出已勾选的商品")
            mask.selectedRow(p.cells+lines,p.width,p.height)
            mask.footer(p.cells+lines,p.width,p.height,quote)
            val cells=CompareImages.cart(image,lines,p,mask)
            fun find(words: List<Cell>) = CartSku.locate(site,p.width,p.height,words,
                { n -> CartSku.stepper(p.width,p.height,n,image::getPixel) }) { spec ->
                CartSpecArrow.find(p.width,p.height,spec.rect,image::getPixel)
            }
            val item=try { find(cells) } catch (missing: CompareHold) {
                mask.missing(missing,p.cells+lines,p.width,p.height)
                val extras=mask.visible(localQty(image,p,cells))
                if (extras.isEmpty()) throw missing
                find(cells+extras)
            }
            mask.row(item,p.width,p.height)
            val clip=if (photo) CompareImages.crop(image,item.crop,lines+p.cells) else ByteArray(0)
            val total=if (quote && item.total==null) focusedTotal(site,p,image,cells) else item.total
            val titles=if (photo) native.filter { c ->
                c.rect.overlaps(item.crop) && c.y in item.crop.top..item.arrow.y &&
                    c.rect.height<p.height*.08 && c.rect.width>p.width*.17 &&
                    ComparePage.safeText(c.text) && c.text.length>=4
            }.map { it.text }.distinct().take(4) else emptyList()
            // Preserve the row's vertical bounds. Only widen the title edge.
            val region=item.crop.copy(right=p.width*99/100)
            val extra=if (photo && region.bottom>region.top+30)
                CompareImages.crop(image,region,lines+p.cells,limit=1200) else null
            RowFrame(item.copy(total=total),clip,titles,extra)
        }
    }

    private data class SheetFrame(val page: ComparePage, val selected: List<String>,
                                  val visible: List<String>, val photo: ByteArray)
    private suspend fun sheet(site: Store): SheetFrame {
        repeat(4) {
            val p=next(site)
            val read=capture(site,p,true) { image,lines,mask ->
                val words=lines+mask.visible(p.cells)
                val box=CartSku.panel(words,p.width,p.height) ?: return@capture null
                mask.requireVisible(box,"已选规格面板")
                val inBox=words.filter { box.contains(it.rect) && ComparePage.safeText(it.text) }
                val selected=inBox.filter { it.selected || it.checked==true || it.label.startsWith("已选") }
                    .map { it.text }.distinct().take(14)
                SheetFrame(p,selected,inBox.map { it.text }.distinct().take(42),CompareImages.crop(image,box,words))
            }
            if (read!=null) return read
        }
        throw CompareHold("未看到"+site.title+"已选规格。请收起其他面板，回到购物车")
    }

    override suspend fun cartEvidence(site: Store, progress: (String)->Unit): CartEvidence {
        progress("正在找"+site.title+"勾选商品的灰色规格箭头")
        var previous: ComparePage?=null
        val (current,confirmed)=observeCartRows<Pair<ComparePage,RowFrame>>(site,
            info={ it.second.info },trace=trace) { confirm ->
            val p=next(site)
            if (confirm && p.identity!=previous?.identity) throw CompareHold("购物车页面已变化，请重新核对")
            previous=p
            p to row(site,p,confirm)
        }
        val item=confirmed.info
        trace("sku_row qty="+item.qty+" frame="+current.frame)
        progress("正在打开"+site.title+"已选规格")
        openRowArrow(site,current,item)
        val sheet=sheet(site)
        val live=page(site)
        if (live.identity!=sheet.page.identity || live.selected!=sheet.page.selected || live.qty!=sheet.page.qty)
            throw CompareHold("已选项变化，请回到购物车重读")
        trace("sku_sheet selected="+sheet.selected.size+" frame="+sheet.page.frame)
        // Back dismisses the sheet. Never click any option or the confirmation button.
        back(site)
        waitPage(site) { it.cart || it.headedCart || it.state.optBoolean("cartHeaderCandidate") }
        observeCartRows<SkuRow>(site,item,info={ it },trace=trace) { row(site,next(site),false).info }
        return CartEvidence(item,confirmed.crop,sheet.photo,sheet.selected,sheet.visible,confirmed.titles,confirmed.closeUp)
    }

    private suspend fun openRowArrow(site: Store, current: ComparePage, item: SkuRow) {
        var first=true
        visible(site,current) {
            if (!first) {
                val now=row(site,next(site),false).info
                if (!item.stable(now)) throw CompareHold("商品行位置变了，请重新核对")
            }
            first=false
            beforeInteraction()
            hide(true)
            try {
                delay(120)
                val latest=live(site).page
                service.compareTarget(site,current.window,item.arrow,"灰色规格箭头")
                val control=latest.nodes.filter { it.box().contains(item.arrow) && it.optBoolean("clickable") }
                    .minByOrNull { it.box().width*it.box().height }
                val region=control?.box() ?: item.arrow
                val opened=service.openCartSpec(site,current,latest,item,check) {
                    expect(ExpectedEvent(site,AccessibilityEvent.TYPE_VIEW_CLICKED,SystemClock.elapsedRealtime()+900,
                        region,window=current.window))
                }
                if (!opened) throw CompareHold("灰色规格入口已变化，请让该商品完整显示")
                trace("sku_arrow frame="+latest.frame)
            } finally { hide(false) }
        }
    }

    override suspend fun cartTotal(site: Store, row: SkuRow): Long? {
        return try {
            observeCartRows<SkuRow>(site,row,quote=true,info={ it },trace=trace) {
                row(site,next(site),false,quote=true).info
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
            CartReader.read(p.frame,site,target,CompareImages.cart(picture,lines,p,mask),p.width,p.height)
        }
        if (read.note == "请只勾选这件商品" && p.cells.any { it.checked != null } ||
            read.note.startsWith("车里有")) return read
        return if (visual.cents != null || read.note == "还没确认车里有没有" ||
            visual.note == "请只勾选这件商品") visual else read
    }
}
