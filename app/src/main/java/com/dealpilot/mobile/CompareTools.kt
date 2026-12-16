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
internal data class Candidate(val listing: Listing, val photo: ByteArray)
internal data class ExpectedEvent(val site: Store, val type: Int, val until: Long,
                                  val box: Box? = null, val value: String? = null) {
    fun accepts(pkg: String, kind: Int, at: Long, region: Box?, text: String): Boolean =
        pkg == site.pkg && type == kind && at <= until && (box == null || region == box) &&
            (value == null || value == text)
}

internal interface ComparePort {
    fun page(store: Store): ComparePage
    suspend fun waitPage(store: Store, ready: (ComparePage) -> Boolean): ComparePage
    suspend fun launch(store: Store)
    suspend fun back(site: Store)
    suspend fun act(site: Store, old: ComparePage, op: ReadAction, n: JSONObject? = old.find(op), q: String = ""): Boolean
    suspend fun product(site: Store, p: ComparePage): ProductRead
    suspend fun cards(site: Store, p: ComparePage, cards: List<Listing>): List<Candidate>
    suspend fun readCart(site: Store, p: ComparePage, target: CartTarget): Observation
    fun encode(bytes: ByteArray): String = CompareImages.encoded(bytes)
    fun pair(images: List<ByteArray>, first: Int): String = CompareImages.numbered(images,first)
}

/** The only operations available to this run. No pixel tap, generic executor or cart mutation. */
internal class CompareTools(
    private val service: PhoneAccessibilityService,
    private val check: () -> Unit,
    private val hide: (Boolean) -> Unit,
    private val expect: (ExpectedEvent) -> Unit,
    private val block: (Store) -> Unit,
    private val trace: (String) -> Unit
) : ComparePort {
    private val bridge get() = (service.application as MobileApplication).controller.bridge
    private fun live(store: Store): CompareLive {
        check()
        val snapshot = service.comparePage(store)
        val p = snapshot.page
        if (p.blocked) { block(store); throw CompareExit(store.title+"今天限制访问，已停止") }
        if (p.protected) throw CompareHold("请在"+store.title+"完成登录或验证")
        return snapshot
    }
    override fun page(store: Store) = live(store).page
    override suspend fun waitPage(store: Store, ready: (ComparePage) -> Boolean): ComparePage {
        repeat(10) {
            delay(330)
            check()
            if (service.compareStore() == store) {
                val p = page(store)
                if (ready(p)) return p
            }
        }
        throw CompareHold("请打开"+store.title+"的对应页面再继续")
    }

    override suspend fun launch(store: Store) {
        check()
        if (service.compareStore() == store) return
        val i = service.packageManager.getLaunchIntentForPackage(store.pkg)
            ?: throw CompareExit("未检测到"+store.title)
        expect(ExpectedEvent(store, AccessibilityEvent.TYPE_WINDOW_STATE_CHANGED, SystemClock.elapsedRealtime()+800))
        trace("open_"+store.code)
        runCatching { service.startActivity(i.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)) }
        waitPage(store) { true }
    }

    override suspend fun back(site: Store) {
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
        hide(true)
        val success = try {
            delay(80)
            val current = live(site)
            val fresh = current.page.rebind(old,n,op,q) ?: return false
            if (service.compareCovered(current.page.state,fresh.box())) return false
            val view = current.views[fresh.getString("ref")] ?: return false
            if (!view.refresh() || !view.isVisibleToUser || view.isPassword || view.packageName?.toString() != site.pkg ||
                view.windowId != old.window || !view.isEnabled || view.isCheckable) return false
            val b = android.graphics.Rect().also { view.getBoundsInScreen(it) }
            val text = listOfNotNull(view.text?.toString(),view.contentDescription?.toString()).distinct().joinToString(" ").take(300)
            if (fresh.box() != Box(b.left,b.top,b.right,b.bottom) || fresh.optString("text") != text ||
                service.compareStore() != site) return false
            val action = when (op) {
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
            expect(ExpectedEvent(site,event,SystemClock.elapsedRealtime()+800,fresh.box(),q.takeIf { op==ReadAction.TYPE }))
            trace("$op frame=${current.page.frame} window=${old.window}")
            val args = if (op == ReadAction.TYPE) Bundle().apply {
                putCharSequence(AccessibilityNodeInfo.ACTION_ARGUMENT_SET_TEXT_CHARSEQUENCE,q)
            } else null
            view.performAction(action,args)
        } finally { hide(false) }
        delay(if (op in listOf(ReadAction.FOCUS,ReadAction.TYPE)) 360 else 620)
        return success
    }

    private suspend fun <T> capture(store: Store, p: ComparePage, ocr: Boolean,
                                    process: (Bitmap,List<Cell>) -> T): T {
        hide(true)
        val bitmap = try {
            delay(150)
            service.compareImage(store,p.window,check)
        } finally { hide(false) }
        try {
            val before = page(store)
            if (p.identity != before.identity || p.selected != before.selected ||
                bitmap.width != p.width || bitmap.height != p.height) throw CompareHold("画面变了，请确认后继续")
            val result = withContext(Dispatchers.Default) {
                val lines = if (ocr) CompareImages.ocr(bridge.imageText(bitmap)) else emptyList()
                if (lines.any { ComparePage.gate.containsMatchIn(it.text) }) throw CompareHold("请先完成登录或验证")
                if (lines.any { ComparePage.limits.containsMatchIn(it.text) }) {
                    block(store)
                    throw CompareExit("平台今天限制访问，已停止")
                }
                process(bitmap,lines)
            }
            val latest = page(store)
            if (latest.identity != p.identity || latest.selected != p.selected || latest.qty != p.qty)
                throw CompareHold("商品选择变了，请重新确认")
            return result
        } finally { bitmap.recycle() }
    }

    override suspend fun product(site: Store, p: ComparePage): ProductRead {
        if (!p.detail || p.cart || p.headedCart) throw CompareHold("请先打开商品详情或规格面板")
        return capture(site,p,p.selected.isEmpty() || p.qty == 0 || p.cells.size < 12) { picture, lines ->
            val all = p.cells + lines
            val box = CompareImages.productBox(p, all)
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
        val out = capture(site,p,false) { image, _ ->
            cards.map { Candidate(it,CompareImages.crop(image,it.node.box(),p.cells)) }
        }
        val fresh = page(site).listings()
        if (cards.any { card -> fresh.none { card.key == it.key && it.node.box() == card.node.box() } })
            throw CompareHold("搜索结果正在变化，请稍后继续")
        return out
    }

    override suspend fun readCart(site: Store, p: ComparePage, target: CartTarget): Observation {
        if (!p.cart && !p.headedCart) return Observation(p.frame,target,null,"还没确认到购物车")
        val read = CartReader.read(p.frame,site,target,p.cells,p.width,p.height)
        if (read.cents != null || read.note == "购物车正在重算") return read
        val visual = capture(site,p,true) { picture, lines ->
            CartReader.read(p.frame,site,target,CompareImages.cart(picture,lines,p),p.width,p.height)
        }
        if (read.note == "请只勾选这件商品" && p.cells.any { it.checked != null } ||
            read.note.startsWith("车里有")) return read
        return if (visual.cents != null || read.note == "还没确认车里有没有" ||
            visual.note == "请只勾选这件商品") visual else read
    }
}
