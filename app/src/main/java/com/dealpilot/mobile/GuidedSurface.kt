package com.dealpilot.mobile

import org.json.JSONObject

internal object GuidedSurface {
    fun userOwnedCartAction(intent: String) = intent in setOf("SELECT_CART_ROW","DESELECT_CART_ROW","SELECT_ALL_CART","SET_CART_QUANTITY")
    private val offerChevron = Regex("^[^\\u4e00-\\u9fffA-Za-z0-9]*(?:查看优惠|优惠详情|优惠明细|价格明细|优惠管理|查看优惠明细|更多优惠|全部优惠|查看全部优惠|优惠信息|查看红包详情|查看红包明细|查看红包|红包使用规则|红包使用说明|红包详情|红包明细|补贴详情|政府补贴详情)(?:[,，、\\s]*按钮)?$")
    fun namedOfferChevron(label: CharSequence?) = label != null && offerChevron.matches(label.toString().trim())
    private val decorations = Regex("^[^\\u4e00-\\u9fffA-Za-z0-9¥￥]+")
    private val buttonSuffix = Regex("[,，、\\s]*按钮$")
    internal fun navigationLabel(text: CharSequence?): String {
        val raw = text?.toString()?.trim().orEmpty()
        if (raw in setOf("×","✕","✖")) return raw
        return raw.replace(decorations,"").replace(buttonSuffix,"").trim()
    }
    private val cartControl = Regex("^(?:去|查看|进入|打开我的|打开|我的)?购物车(?:[（(]?\\d+\\+?(?:件(?:商品)?)?[)）]?)?$")
    fun namedCartControl(text: CharSequence?) = cartControl.matches(navigationLabel(text).replace(Regex("[,，\\s]"), ""))
    fun readOnlyOfferTab(label: String, viewerTop: Int, viewerBottom: Int, controlTop: Int, controlBottom: Int): Boolean =
        label in setOf("已享受优惠", "可再享优惠", "开通立享") && viewerBottom>viewerTop &&
            controlTop>=viewerTop && controlBottom>controlTop && controlBottom<=viewerTop+(viewerBottom-viewerTop)*.15
    private val sensitive = Regex("验证码|密码登录|手机号登录|安全验证|滑动验证|拖动滑块|操作.{0,4}频繁|访问受限|账号异常|提交订单|确认订单|收银台|支付密码")
    private fun words(state: JSONObject): List<String> {
        val nodes = state.optJSONArray("targets") ?: return emptyList()
        return (0 until nodes.length()).map { nodes.getJSONObject(it).optString("text") }.filter { it.isNotBlank() }
    }
    private val panelNames = setOf("优惠","商品优惠","优惠详情","优惠明细","价格明细","优惠管理","可用优惠","领券中心",
        "红包详情","红包明细","红包规则","红包使用规则","红包使用说明","我的红包","红包","优惠规则","优惠说明","补贴详情","政府补贴详情","补贴规则","活动细则",
        "价格详情","优惠与服务","优惠活动","优惠权益","更多优惠","全部优惠","优惠券","优惠信息","优惠明细及规则",
        "凑单规则","满减详情","满减规则","活动详情")
    private val closeNames = setOf("关闭","收起","关闭优惠","关闭弹窗","关闭面板","关闭浮层","关闭窗口","×","✕","✖")
    internal fun offerSurface(state: JSONObject): Boolean {
        val labels = words(state).map(::navigationLabel)
        val breakdown = labels.any { "更多优惠" in it } && labels.any { "已享" in it && "优惠" in it ||
            "券后" in it && ("红包" in it || "权益" in it) } && labels.any { "可享" in it || "预估" in it || "叠加" in it || "优惠券" in it }
        if (breakdown || labels.any { it in closeNames } && labels.any { it in panelNames }) return true
        if (labels.none { it in setOf("返回","返回上一页") }) return false
        val nodes = state.getJSONArray("targets")
        return (0 until nodes.length()).any { index ->
            val node = nodes.getJSONObject(index)
            val r = node.optJSONObject("bounds")
            val x = if (r == null) -1 else (r.optInt("left") + r.optInt("right")) / 2
            navigationLabel(node.optString("text")) in panelNames && r != null &&
                x > state.optInt("width") * .27 && x < state.optInt("width") * .73 && r.optInt("bottom") < state.optInt("height") * .19
        }
    }
    private fun detailSurface(state: JSONObject): Boolean {
        val labels = words(state).map(::navigationLabel)
        return "加入购物车" in labels &&
            labels.any { it in setOf("店铺","购物车","客服","收藏") }
    }
    fun sameCaptureContent(a: JSONObject, b: JSONObject): Boolean {
        if (sameContent(a,b)) return true
        // Countdown changes occur behind SKU sheets and on cart promotions.
        // Preserve every price, quantity and selected value while ignoring time ticks.
        val timer = Regex("\\d{1,2}\\s*[:：]\\s*\\d{2}\\s*[:：]\\s*\\d{2}")
        if (!protectedShop(a) && !protectedShop(b) &&
            (isCart(a) && isCart(b) || a.has("selectedSkuAdd") && b.has("selectedSkuAdd")) &&
            words(a).map { it.replace(timer, "<countdown>") } == words(b).map { it.replace(timer, "<countdown>") }) return true
        if (protectedShop(a) || protectedShop(b) || !detailSurface(a) || !detailSurface(b) || offerSurface(a) != offerSurface(b)) return false
        fun anchors(s: JSONObject): List<String> {
            val array = s.getJSONArray("targets")
            return (0 until array.length()).mapNotNull { i ->
                val n = array.getJSONObject(i)
                val name = n.optString("text")
                if (name in panelNames || name in closeNames || namedOfferChevron(name) ||
                    Regex("(?:ware_?name|product_?name|item_?title|detail_?title|sku_?name)$", RegexOption.IGNORE_CASE)
                        .containsMatchIn(n.optString("resourceId"))) name + n.optJSONObject("bounds") else null
            }
        }
        val previous = anchors(a)
        val title = Regex("(?:ware_?name|product_?name|item_?title|detail_?title|sku_?name)$", RegexOption.IGNORE_CASE)
        val nodes = a.getJSONArray("targets")
        val identified = (0 until nodes.length()).any { i ->
            val n = nodes.getJSONObject(i)
            title.containsMatchIn(n.optString("resourceId")) && n.optString("text").length >= 4
        }
        return identified && previous.isNotEmpty() && previous == anchors(b)
    }
    fun sameContent(before: JSONObject, after: JSONObject) = words(before) == words(after)
    fun protectedShop(state: JSONObject) = words(state).any(sensitive::containsMatchIn)
    private fun searchHeader(state: JSONObject): List<String> {
        val nodes = state.optJSONArray("targets") ?: return emptyList()
        val height = state.optInt("height")
        return (0 until nodes.length()).mapNotNull { index ->
            val node = nodes.getJSONObject(index)
            val rect = node.optJSONObject("bounds") ?: return@mapNotNull null
            if (height <= 0 || rect.optInt("top") >= height * .28) return@mapNotNull null
            listOf(node.optString("text"), node.optString("value"), node.optString("resourceId"),
                node.optString("className"), node.optBoolean("editable"), rect.optInt("left"),
                rect.optInt("top"), rect.optInt("right"), rect.optInt("bottom")).joinToString("|")
        }
    }
    fun isCart(state: JSONObject): Boolean {
        return CartSurface.evidence(state, CartWindow.known(state.optString("packageName"),state.optString("cartActivityClass")), CartSurface.hasHeading(state)) != null
    }
    fun cartKey(state: JSONObject): String {
        val evidence = words(state).filter { it.contains("选中") || it.contains("数量") || it.contains("合计") ||
            it.contains("结算") || it.contains("还差") || it.startsWith("¥") || it.startsWith("￥") }
        val nodes = state.optJSONArray("targets")
        val checked = if (nodes == null) emptyList() else (0 until nodes.length()).mapNotNull { i ->
            val node = nodes.getJSONObject(i)
            if (node.has("checked")) listOf(node.optString("text"),node.optString("resourceId"),node.opt("checked"),node.opt("bounds")).joinToString("|") else null
        }
        return java.security.MessageDigest.getInstance("SHA-256").digest((evidence+checked).joinToString("\n").toByteArray())
            .joinToString("") { "%02x".format(it) }
    }
    private val webShellLabels = setOf("返回", "返回上一页", "关闭", "刷新", "加载中", "加载完成", "网页", "WebView", "淘宝", "天猫", "京东")
    @JvmOverloads
    fun canCapture(state: JSONObject, cartHandoff: Boolean = false, confirmedCart: Boolean = false, selectedHandoff: Boolean = false): Boolean =
        captureFailure(state, cartHandoff, confirmedCart, selectedHandoff) == null

    fun captureFailure(state: JSONObject, cartHandoff: Boolean = false, confirmedCart: Boolean = false, selectedHandoff: Boolean = false): String? {
        val labels = words(state)
        if (!state.optBoolean("screenReady")) return "screen_not_ready"
        if (state.optBoolean("protectedShop") || labels.any(sensitive::containsMatchIn)) return "protected_surface"
        val windows = state.optJSONArray("windows")
        if (windows != null) {
            val layers = (0 until windows.length()).map { windows.getJSONObject(it) }
            val layer = layers.singleOrNull { it.optInt("id")==state.optInt("windowId") }?.optInt("layer") ?: return "window_inventory_stale"
            val size = state.optLong("width")*state.optLong("height")
            if (layers.any { window ->
                val rect = window.optJSONObject("bounds")
                val area = if (rect==null) 0L else (rect.optLong("right")-rect.optLong("left"))*(rect.optLong("bottom")-rect.optLong("top"))
                window.optInt("layer")>layer && area>size/6 && (window.optInt("type")!=1 || window.optString("package")!=state.optString("packageName"))
            }) return "capture_window_obscured"
        }
        // A user selection handoff authorizes evidence capture even for an opaque WebView.
        // Button identification happens against the captured pixels, never inferred SKU values.
        if (selectedHandoff) return null
        val sku = labels.any { it.startsWith("已选：") || it.startsWith("规格：") || it.startsWith("型号：") } &&
            labels.any { it in setOf("确定", "确认规格", "完成选择") }
        val offers = labels.any { it.trim() in setOf("优惠", "领券中心", "可用优惠") } &&
            labels.any { it.trim() in setOf("关闭", "收起", "关闭优惠", "关闭弹窗", "关闭面板") }
        val confirmedShell = confirmedCart && state.optString("packageName") in setOf("com.taobao.taobao", "com.tmall.wireless", "com.jingdong.app.mall") &&
            labels.all { navigationLabel(it).trimEnd('.', '…', '。') in webShellLabels }
        val cartCandidate = cartHandoff && (CartSurface.hasHeading(state) || state.optBoolean("cartDestinationCandidate") || confirmedShell)
        val supported = isCart(state) || cartCandidate || state.has("selectedSkuAdd") || sku || offers || offerSurface(state) || labels.any { SelectedSkuCart.receipt.matches(it.trim()) || it.contains("加入购物车") || it.contains("优惠明细") || it.contains("优惠详情") ||
            it.contains("优惠管理") || it.contains("价格明细") || it.contains("可用优惠") }
        return if (supported) null else "capture_surface_unconfirmed"
    }
    fun permits(kind: String, intent: String, current: JSONObject, expected: JSONObject, app: String, shop: Boolean,
                otherSupportedShop: Boolean = false, boundSearchTarget: Boolean = false, boundNavigationTarget: Boolean = false, visualOffer: Boolean = false, visualCart: Boolean = false,
                searchControl: JSONObject? = null): Boolean {
        if (userOwnedCartAction(intent)) return false
        if (!current.optBoolean("screenReady") || current.optBoolean("protectedShop") || protectedShop(current)) return false
        if (kind in setOf("open_app", "open_link")) return shop || otherSupportedShop || current.optString("packageName") == app
        if (!shop) return false
        if (!sameContent(expected, current)) {
            val search = boundSearchTarget && intent in setOf("OPEN_SEARCH", "TYPE_SEARCH", "SUBMIT_SEARCH") &&
                (searchHeader(expected).let { it.isNotEmpty() && it == searchHeader(current) } ||
                    kind == "tap" && intent == "OPEN_SEARCH" && SearchEntryGuard.stable(expected,current,searchControl))
            val navigation = boundNavigationTarget && intent in setOf("OPEN_DISCOUNT_PANEL", "OPEN_CART", "OPEN_OFFER_SECTION", "CLOSE_OFFER_VIEW", "CLOSE_CART_SHEET", "SELECT_CART_ROW", "DESELECT_CART_ROW") &&
                sameCaptureContent(expected, current)
            if (!search && !navigation) return false
        }
        if (kind == "tap" && intent in setOf("SELECT_CART_ROW","DESELECT_CART_ROW")) return (boundNavigationTarget || visualCart) && isCart(current)
        if (kind == "swipe") return canCapture(current) && when (intent) {
            "FIND_OFFER_ENTRY" -> detailSurface(current) && !offerSurface(current)
            "SCROLL_OFFER_CONTENT" -> offerSurface(current) || visualOffer && detailSurface(current)
            "SCROLL_CART_CONTENT" -> visualCart && isCart(current)
            else -> false
        }
        if (kind == "tap" && intent in setOf("OPEN_OFFER_SECTION", "CLOSE_OFFER_VIEW")) return boundNavigationTarget && offerSurface(current) || visualOffer
        if (kind == "tap" && intent == "CLOSE_CART_SHEET") return boundNavigationTarget && canCapture(current)
        return (kind == "type_text" && intent == "TYPE_SEARCH") ||
            (kind == "tap" && intent in setOf("OPEN_SEARCH", "SUBMIT_SEARCH", "OPEN_DISCOUNT_PANEL", "OPEN_CART"))
    }
}
