package com.dealpilot.mobile

import org.json.JSONObject

/** A window-state event can identify the cart before its WebView has exposed any rows. */
internal class CartWindow {
    companion object {
        fun known(pkg: String?, name: String) = when (pkg) {
            "com.taobao.taobao", "com.tmall.wireless" -> name == "com.taobao.android.trade.cart.CartActivity"
            "com.jingdong.app.mall" -> name == "com.jd.lib.cart.ShoppingCartNewActivity"
            else -> false
        }
    }
    private var confirmedWindow = -1
    private var confirmedPackage = ""
    private var activity = ""

    fun changed(pkg: String, window: Int, className: String) {
        if (window < 0) return
        if (known(pkg,className)) {
            confirmedPackage = pkg
            confirmedWindow = window
            activity = className
        } else if (className.endsWith("Activity") && window == confirmedWindow) removed(window)
    }

    fun removed(window: Int) {
        if (window == confirmedWindow) { confirmedWindow = -1; confirmedPackage = ""; activity = "" }
    }

    fun current(pkg: String?, window: Int): String? =
        activity.takeIf { it.isNotEmpty() && pkg == confirmedPackage && window == confirmedWindow }

}

/** One accepted comparison-cart tap. Survives pause/resume, but never a new candidate.
 * A new window can trigger a local inspection. Only the live cart or a masked
 * cart screenshot can complete it. Neither the callback nor the window proves a row. */
internal class CartArrival {
    private var site:Store?=null
    private var from=-1
    private var sentAt=0L
    private var activity=-1
    private var inspected=-1
    private var direct:Pair<Store,Int>?=null
    private var lastLayout=0L
    private var distance=0
    private var settled=false
    private var deferred=false
    var layouts=0
        private set
    val sent get()=site!=null

    fun reset() {
        site=null
        from=-1
        activity=-1
        inspected=-1
        direct=null
        layouts=0
        distance=0
        lastLayout=0
        deferred=false
        settled=false
    }

    fun sent(store:Store,window:Int,now:Long) {
        reset()
        site=store
        from=window
        sentAt=now
    }

    fun destination(store:Store?,window:Int,name:String?,eventAt:Long) {
        if (store==null || site!=store || window<0 || name==null) return
        // Android can start the cart Activity before performAction returns.
        if (CartWindow.known(store.pkg,name) && eventAt-sentAt in -120L..1500L) {
            activity=window
            lastLayout=maxOf(lastLayout,eventAt)
        }
        else if (name.endsWith("Activity") && !CartWindow.known(store.pkg,name)) {
            if (activity==window) activity=-1
            if (inspected==window) inspected=-1
        }
    }

    /** Only while acquiring the first cart screen. Never suppress a user's
     * gesture, a later inventory scroll, or move the deadline on refresh. */
    fun passive(store:Store?,window:Int,dx:Int,dy:Int,eventAt:Long,now:Long):Boolean {
        if (settled || store==null || site!=store || activity<0 || activity==from || window!=activity ||
            now-sentAt !in 0L..2200L || now-eventAt !in 0L..300L || eventAt<lastLayout ||
            dx!=0 || dy !in 0..(280-distance) || layouts>=3) return false
        lastLayout=eventAt
        distance+=dy
        layouts++
        return true
    }

    fun settled() { settled=true }

    fun callback(store:Store,window:Int?,target:Box,region:Box?,eventAt:Long,now:Long):Boolean {
        if (site!=store || from<0 || window!=from || eventAt-sentAt !in -120L..800L ||
            now-eventAt !in 0L..350L) return false
        // A badge or caption can report its own bounds. A detached source has
        // no bounds at all and requires a confirmed different cart Activity.
        if (region==null || region.width<=0 || region.height<=0)
            return activity>=0 && activity!=from
        if (target.contains(region)) return true
        // A small wrapper can acknowledge the same icon after the activity changes.
        return activity>=0 && activity!=from && region.contains(target) &&
            region.width<=target.width*2 && region.height<=target.height*2
    }

    fun deferDetached(store:Store?,window:Int,region:Box?,eventAt:Long,now:Long):Boolean {
        if (store==null || site!=store || window!=from || from<0 || settled || activity>=0 ||
            deferred || region!=null && region.width>0 && region.height>0 ||
            eventAt-sentAt !in -120L..300L || now-eventAt !in 0L..250L) return false
        // A detached callback may arrive before the cart Activity event.
        // openCart must still observe a verified destination, with no retry.
        deferred=true
        return true
    }

    fun candidate(store:Store,p:ComparePage):Boolean =
        site==store && from>=0 && p.pkg==store.pkg && p.window>=0 &&
            (activity<0 || activity==from || activity==p.window) && (inspected<0 || inspected==p.window) &&
            inspectable(store,p)

    private fun inspectable(store:Store,p:ComparePage)=
            p.pkg==store.pkg && p.window>=0 && p.state.optBoolean("screenReady") && !p.state.optBoolean("truncated") &&
            !p.isCartSurface() && !p.sheet && !p.detail && !p.resultsHeader && !p.blocked && !p.protected &&
            !ComparePopup.modal(p) && !GuidedSurface.offerSurface(p.state)

    fun inspected(store:Store,p:ComparePage,confirmed:Boolean):Boolean {
        if (!confirmed || !candidate(store,p)) return false
        inspected=p.window
        return true
    }

    // A visual cart may appear without a toolbar tap. Never mint a tap receipt or
    // suppress user callbacks. Every subsequent row read still verifies live cart pixels.
    fun directCart(store:Store,seen:AddLanding):Boolean {
        if (sent || !seen.visualCart || !inspectable(store,seen.page)) return false
        direct=store to seen.page.window
        return true
    }
    fun inspection(store:Store,p:ComparePage)=inspected>=0 && inspected==p.window && candidate(store,p) ||
        !sent && direct==(store to p.window) && inspectable(store,p)
}

/** A confirmed cart tap may expose a new WebView window before Android reports its activity.
 * This permits a single destination to be checked locally, without establishing that it is a cart. */
internal class CartTransition {
    private var task: String? = null
    private var pkg = ""
    private var source = -1
    private var destination = -1
    private var deadline = 0L

    fun sent(taskId: String?, packageName: String, from: Int, now: Long) {
        task = taskId
        pkg = packageName
        source = from
        destination = -1
        deadline = now + 12_000
    }

    fun candidate(taskId: String?, packageName: String?, window: Int, now: Long): Boolean {
        if (taskId == null || taskId != task || pkg != packageName || source < 0 || window < 0 ||
            now > deadline) return false
        // A cart tab can replace content inside the existing Activity/WebView.
        // This is permission to inspect pixels, never proof of cart arrival.
        if (window == source) return destination < 0 && now >= deadline - 12_000 + 300
        if (destination < 0) destination = window
        return window == destination
    }
}

internal object BoundButton {
    fun same(a: JSONObject, b: JSONObject): Boolean =
        listOf("text", "className", "resourceId").all { a.optString(it) == b.optString(it) } &&
            listOf("left", "top", "right", "bottom").all {
                a.getJSONObject("bounds").optInt(it) == b.getJSONObject("bounds").optInt(it)
            }
}

internal object CartSurface {
    private val heading = Regex("^(?:我的)?购物车(?:[（(]?\\d+\\+?(?:件(?:商品)?)?[)）]?)?$")
    private val controls = Regex("^(?:全选|管理|编辑|清理失效宝贝|全部商品|已选\\d+件|(?:去)?结算(?:[（(]\\d+[)）])?|(?:合计|总计)[：:¥￥0-9].*)$")
    private val readable = Regex("结算|合计|全选|商品数量|^[×xX]\\s*\\d+")
    private val emptyCart = Regex("购物车.{0,4}(?:空空如也|还是空的|暂无商品|没有商品)")
    private val checkout = Regex("^(?:去|领券)?结算(?:[(（][0-9]{1,3}件?[)）])?$")
    /** This only identifies the cart for another read. Count and absence still
     * come from CartSku.inventory, independently on two live screenshots. */
    fun visual(cells:List<Cell>,w:Int,h:Int):Boolean {
        if (w<=0 || h<=0 || CartSku.panel(cells,w,h)!=null ||
            cells.any { it.y>h*.65 && it.label in setOf("加入购物车","立即购买","马上购买","提交订单","立即支付") })
            return false
        val header=cells.any { headingAt(it.label,it.x,it.y,w,h) }
        if (header && cells.any { it.y in h/8..h*70/100 && emptyCart.containsMatchIn(it.label) }) return true
        val footer=cells.any { it.y>h*.74 && it.x>w*.6 && it.rect.height in 1..h/10 &&
            checkout.matches(it.label.replace(" ","")) }
        return footer && (header || cells.any { it.x<w*.3 && it.y>h*.74 && it.label=="全选" })
    }

    fun headingAt(text: CharSequence?, x: Int, y: Int, w: Int, h: Int): Boolean =
        w > 0 && h > 0 && x in 0..(w*.74).toInt() && y in 0..(h*.21).toInt() &&
            heading.matches(GuidedSurface.navigationLabel(text).replace(" ",""))

    private fun content(state: JSONObject) = state.optJSONArray("targets")
    fun hasReadableContent(state: JSONObject): Boolean {
        val nodes = content(state) ?: return false
        return (0 until nodes.length()).any { i ->
            val label = GuidedSurface.navigationLabel(nodes.getJSONObject(i).optString("text"))
            readable.containsMatchIn(label) || emptyCart.containsMatchIn(label)
        }
    }

    private val cartTab = Regex("^购物车\\d*$")
    /** JD/Taobao home with its bottom "购物车" tab selected: the cart is a tab of the
     * home Activity (0.6.0 JD: MainFrameActivity, tab "购物车5" selected), not CartActivity.
     * Permission to inspect pixels; the image must still prove a cart. */
    fun selectedCartTab(state: JSONObject): Boolean {
        val nodes = content(state) ?: return false
        val h = state.optInt("height")
        if (h <= 0 || state.optString("packageName") !in setOf("com.jingdong.app.mall", "com.taobao.taobao", "com.tmall.wireless")) return false
        return (0 until nodes.length()).any { i ->
            val node = nodes.getJSONObject(i)
            val rect = node.optJSONObject("bounds") ?: return@any false
            node.optBoolean("selected") && (rect.optInt("top") + rect.optInt("bottom")) / 2 > h * .85 &&
                cartTab.matches(GuidedSurface.navigationLabel(node.optString("text")).replace(" ", ""))
        }
    }

    fun hasHeading(state: JSONObject): Boolean {
        val nodes = content(state) ?: return false
        val w = state.optInt("width"); val h = state.optInt("height")
        if (w <= 0 || h <= 0) return false
        return (0 until nodes.length()).any { i ->
            val node = nodes.getJSONObject(i)
            val rect = node.optJSONObject("bounds") ?: return@any false
            val x = (rect.optInt("left") + rect.optInt("right")) / 2
            val y = (rect.optInt("top") + rect.optInt("bottom")) / 2
            !node.optBoolean("editable") && !node.optString("resourceId").contains("search",true) &&
                headingAt(node.optString("text"), x, y, w, h)
        }
    }

    fun evidence(state: JSONObject, activity: Boolean, header: Boolean): String? {
        val nodes = content(state) ?: return null
        val labels = (0 until nodes.length()).map { GuidedSurface.navigationLabel(nodes.getJSONObject(it).optString("text")) }
        val reason = when {
            labels.any { "全选" in it } && labels.any { "结算" in it } -> "cart_footer"
            header && labels.any { controls.matches(it.replace(" ","")) || emptyCart.containsMatchIn(it) } -> "cart_heading_controls"
            activity -> "cart_activity"
            else -> return null
        }
        if (GuidedSurface.protectedShop(state) || GuidedSurface.offerSurface(state)) return null
        if (labels.any { it == "加入购物车" } && labels.any { it in setOf("确认规格","确定") } &&
            labels.any { it.startsWith("已选：") || it.startsWith("规格：") }) return null
        if (reason == "cart_activity") {
            val footer = (0 until nodes.length()).filter { i ->
                (nodes.getJSONObject(i).optJSONObject("bounds")?.optInt("top") ?: -1) > state.optInt("height")*.76
            }.map { labels[it] }
            if ("加入购物车" in footer && footer.any { it in setOf("立即购买","马上购买") }) return null
        }
        return reason
    }
}
