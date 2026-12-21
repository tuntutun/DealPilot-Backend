package com.dealpilot.mobile

/** MainFrameActivity hosts several tabs. Its presence rules out a detail Back,
 * but by itself never authorizes a Home or search tap. */
internal class JdMainWindow {
    private var id = -1

    fun changed(pkg: String?, window: Int, name: String?) {
        if (window < 0 || name?.endsWith("Activity") != true) return
        if (pkg == Store.JD.pkg && name == "com.jingdong.app.mall.MainFrameActivity") id = window
        else removed(window)
    }
    fun removed(window: Int) { if (window == id) id = -1 }
    fun matches(site: Store, window: Int) = site == Store.JD && window >= 0 && window == id
}

internal enum class JdLanding { MAIN, PRODUCT, UNKNOWN }

/** Used solely before entering a JD query. A feed card can contain the same
 * purchase labels as the bottom bar of a product page. No OCR tap targets. */
internal object JdSearchLanding {
    private val add = setOf("加入购物车", "加购物车")
    private val buy = setOf("立即购买", "马上购买")
    private val tabs = setOf("商品", "评价", "详情", "推荐")
    private val sensitive = Regex("授权|用户协议|同意|登录|验证码|订单确认|付款|收银台|领券|结算|确认订单|选择规格")

    fun canInspect(p: ComparePage) = p.pkg == Store.JD.pkg && !p.isCartSurface() && !p.sheet &&
        !p.resultsHeader && !p.suggestions && p.globalSearch && p.searchField == null &&
        !p.protected && !p.blocked && !p.state.optBoolean("protectedShop") &&
        p.state.optBoolean("screenReady") && !p.state.optBoolean("truncated") &&
        !ComparePopup.modal(p) && !GuidedSurface.popupClose(p.state) && !GuidedSurface.offerSurface(p.state)

    private fun main(p: ComparePage, words: List<Cell>) =
        p.jdMainFrame || JdHomeSearch.hasNavigation(p, p.cells) || JdHomeSearch.hasNavigation(p, words)

    private fun purchaseBar(p: ComparePage, words: List<Cell>): Pair<Box,Box>? {
        val lower = words.filter { it.y > p.height * .85 && it.rect.height in 1..p.height/8 }
        val left = lower.singleOrNull { it.label in add }?.rect ?: return null
        val right = lower.singleOrNull { it.label in buy }?.rect ?: return null
        if (left.right > right.left || kotlin.math.abs(left.y-right.y) > p.height/40 ||
            left.width < p.width/10 || right.width < p.width/12) return null
        return left to right
    }

    fun detailBar(p: ComparePage): Pair<Box,Box>? {
        if (!canInspect(p) || !p.detail || main(p, emptyList())) return null
        val top = p.cells.filter { it.y < p.height * .28 && it.label in tabs }.map { it.label }.toSet()
        if ("商品" !in top || top.size < 2) return null
        return purchaseBar(p, p.cells)
    }

    fun classify(p: ComparePage, words: List<Cell>): JdLanding {
        if (!canInspect(p)) return JdLanding.UNKNOWN
        if (main(p, words)) return JdLanding.MAIN
        if (words.any { sensitive.containsMatchIn(it.label) }) return JdLanding.UNKNOWN
        val native = detailBar(p) ?: return JdLanding.UNKNOWN
        val image = purchaseBar(p, words) ?: return JdLanding.UNKNOWN
        return if (native.first.overlaps(image.first) && native.second.overlaps(image.second))
            JdLanding.PRODUCT else JdLanding.UNKNOWN
    }

    fun stillDetail(old: ComparePage, fresh: ComparePage): Boolean {
        val bar = detailBar(old) ?: return false
        return old.identity == fresh.identity && old.selected == fresh.selected &&
            old.qty == fresh.qty && bar == detailBar(fresh)
    }
}

/** A single programmatic Back can restore the feed's scroll position. Defer
 * one vertical event only until two independently observed home frames agree. */
internal class JdSearchReturn {
    private var origin = -1
    private var destination = -1
    private var started = 0L
    private var deferred = false
    private var first: Pair<Int,Box>? = null
    private var samples = 0
    var attempted = false
        private set
    val pending get() = origin >= 0

    fun begin(window: Int, uptime: Long) {
        check(!attempted && window >= 0)
        attempted = true
        origin = window
        started = uptime
    }

    fun destination(window: Int) {
        if (pending && window >= 0 && window != origin && destination < 0) destination = window
    }

    fun deferScroll(site: Store?, step: CompareStep, window: Int, dx: Int, dy: Int,
                    eventAt: Long, now: Long): Boolean {
        if (!pending || deferred || site != Store.JD || step != CompareStep.SEARCH ||
            window < 0 || window != origin && window != destination || dx != 0 || dy == 0 || eventAt !in started..now || now-started !in 0L..650L)
            return false
        deferred = true
        return true
    }

    fun cancel() { origin = -1 }

    fun observe(p: ComparePage): Boolean {
        check(pending)
        val entry = if (JdSearchLanding.canInspect(p)) p.find(ReadAction.SEARCH) else null
        val key = entry?.takeIf { p.jdEntryPoint(it) != null }?.let { p.window to it.box() }
        if (key != null && key == first) {
            cancel()
            return true
        }
        first = key
        if (++samples >= 5 || p.pkg != Store.JD.pkg || p.blocked || p.protected || p.sheet ||
            p.isCartSurface() || ComparePopup.modal(p) || p.searchField != null || p.resultsHeader) {
            cancel()
            throw CompareHold("返回后没有确认京东首页，请核对页面后继续","jd_return_changed")
        }
        return false
    }
}

/** Only armed by the explicit "open global search" hold. A click is provisional:
 * a fresh, empty JD search editor in a different window must follow before acting. */
internal class JdSearchAssist {
    private var requested:Int?=null
    private var origin:Int?=null
    private var clicked=false
    val awaiting get() = origin!=null

    fun request(window:Int) { requested=window }
    fun resume() { origin=requested; requested=null; clicked=false }
    fun cancel() { origin=null }
    fun deferClick(site:Store?, step:CompareStep, window:Int):Boolean {
        if (site!=Store.JD || step!=CompareStep.SEARCH || window!=origin || clicked) return false
        clicked=true
        return true
    }
    fun ready(p:ComparePage):Boolean {
        if (!awaiting || p.pkg!=Store.JD.pkg || p.isCartSurface() || p.sheet || p.resultsHeader ||
            !p.globalSearch || p.protected || p.blocked || ComparePopup.modal(p) ||
            p.state.optBoolean("truncated") || !p.state.optBoolean("screenReady") ||
            p.state.optBoolean("protectedShop")) throw CompareHold("请确认京东全站搜索页面后继续")
        if (p.window==origin && p.searchField==null && p.jdMainFrame) return false
        val field=p.searchField ?: return false
        if (p.window==origin || p.detail || !field.optBoolean("enabled") ||
            !field.optBoolean("focused") || !p.suggestions && p.find(ReadAction.SUBMIT)==null ||
            !field.optBoolean("hintShown") && field.optString("value").isNotBlank())
            throw CompareHold("请打开空白的京东全站搜索框后继续")
        cancel()
        return true
    }
}
