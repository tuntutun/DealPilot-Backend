package com.dealpilot.mobile

import org.json.JSONArray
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
    fun readOnlyOfferExpansion(label: String): Boolean =
        Regex("(?:已享优惠详情|展开优惠明细|查看全部优惠|全部优惠|查看更多(?:\\(\\d+\\)|（\\d+）)?)").matches(label)
    /** Folded rows of a cart "金额明细" sheet, expanded by their own arrow. */
    fun readOnlyBreakdownRow(label: String): Boolean =
        label in setOf("店铺优惠", "店铺满减", "官方立减", "平台优惠", "跨店满减", "促销", "优惠券", "红包")
    private val sensitive = Regex("验证码|密码登录|手机号登录|安全验证|滑动验证|拖动滑块|操作.{0,4}频繁|访问受限|账号异常|提交订单|确认订单|收银台|支付密码|京东验证|快速验证|请(?:先)?登录|登录后继续")
    private fun words(state: JSONObject): List<String> {
        val nodes = state.optJSONArray("targets") ?: return emptyList()
        return (0 until nodes.length()).map { nodes.getJSONObject(it).optString("text") }.filter { it.isNotBlank() }
    }
    private val panelNames = setOf("优惠","商品优惠","优惠详情","优惠明细","价格明细","金额明细","优惠管理","可用优惠","领券中心",
        "红包详情","红包明细","红包规则","红包使用规则","红包使用说明","我的红包","红包","优惠规则","优惠说明","补贴详情","政府补贴详情","补贴规则","活动细则",
        "价格详情","优惠与服务","优惠活动","优惠权益","更多优惠","全部优惠","优惠券","优惠信息","优惠明细及规则",
        "凑单规则","满减详情","满减规则","活动详情")
    private val closeNames = setOf("关闭","收起","关闭优惠","关闭弹窗","关闭面板","关闭浮层","关闭窗口","×","✕","✖")
    private val popupCloseNames = setOf("关闭","关闭弹窗","关闭广告","关闭浮层","关闭窗口","×","✕","✖","跳过","跳过广告")
    /** The live screen still shows a small popup close control mid-screen ("关闭按钮" reads as "关闭"). */
    internal fun popupClose(state: JSONObject): Boolean {
        val w = state.optInt("width"); val h = state.optInt("height")
        if (w <= 0 || h <= 0) return false
        return nodes(state).any { n ->
            val b = n.optJSONObject("bounds") ?: return@any false
            val cy = (b.optInt("top") + b.optInt("bottom")) / 2
            n.optBoolean("clickable") && navigationLabel(n.optString("text")) in popupCloseNames &&
                b.optInt("right") - b.optInt("left") in 1..(w * 16 / 100) && b.optInt("bottom") - b.optInt("top") in 1..(h * 9 / 100) &&
                cy > h * 15 / 100 && cy < h * 92 / 100
        }
    }
    /** JD launcher can retain its cart tab. Only its bound bottom home tab is allowed. */
    internal fun searchHomeTarget(state: JSONObject, target: JSONObject?): Boolean {
        val w=state.optInt("width");val h=state.optInt("height")
        if (w<=0 || h<=0 || target==null || state.optString("packageName")!="com.jingdong.app.mall" ||
            !isCart(state) || popupClose(state) || offerSurface(state)) return false
        val tabs=nodes(state).filter { n ->
            val b=n.optJSONObject("bounds") ?: return@filter false
            n.optBoolean("clickable") && n.optBoolean("enabled",true) && !n.optBoolean("editable") &&
                b.optInt("left")>=0 && b.optInt("right")<=w &&
                b.optInt("top")>=h*.90 && b.optInt("bottom")<=h*.99 &&
                b.optInt("right")-b.optInt("left")>=w*.10 && b.optInt("right")-b.optInt("left")<=w*.30 &&
                b.optInt("bottom")>b.optInt("top") && b.optInt("bottom")-b.optInt("top")<=h*.09
        }
        val home=tabs.singleOrNull { it.optString("text").trim()=="首页" &&
            it.getJSONObject("bounds").getInt("right")<=w*.30 } ?: return false
        if (!exactTarget(target,home)) return false
        val hb=home.getJSONObject("bounds")
        fun beside(pattern:Regex)=tabs.count { n ->
            val b=n.getJSONObject("bounds")
            pattern.matches(n.optString("text").replace(Regex("\\s+"),"")) && b.getInt("left")>=hb.getInt("right") &&
                kotlin.math.abs(b.getInt("top")-hb.getInt("top"))<=h*.015 &&
                kotlin.math.abs(b.getInt("bottom")-hb.getInt("bottom"))<=h*.015
        }==1
        return beside(Regex("购物车\\d*\\+?")) && beside(Regex("我的(?:京东)?"))
    }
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
        return ("加入购物车" in labels &&
            labels.any { it in setOf("店铺","购物车","客服","收藏") }) || taobaoReadOnlyDetail(state) || jdReadOnlyDetail(state)
    }
    internal fun taobaoReadOnlyDetail(state: JSONObject): Boolean {
        // Read-only counterpart of guided_pages.taobao_readonly_detail. A
        // purchase CTA helps identify the product shell; it never grants input.
        if (state.optString("packageName") !in setOf("com.taobao.taobao","com.tmall.wireless") ||
            state.optBoolean("protectedShop") || protectedShop(state)) return false
        val w=state.optInt("width");val h=state.optInt("height")
        if(w<=0 || h<=0)return false
        val rows=nodes(state).mapNotNull { node ->
            val box=node.optJSONObject("bounds") ?: return@mapNotNull null
            val b=listOf("left","top","right","bottom").map { box.optInt(it,-1) }
            if(b[0]<0 || b[1]<0 || b[0]>=b[2] || b[1]>=b[3] || b[2]>w || b[3]>h)null else node to b
        }
        val shell=rows.any { (n,b) -> n.optString("resourceId").endsWith(":id/tt_scrollerLayout") &&
            b[2]-b[0]>=w*.8 && b[3]-b[1]>=h*.5 }
        val gallery=rows.any { (n,b) -> n.optString("className")=="com.taobao.android.detail.ttdetail.widget.TTViewPager" &&
            b[1]<h*.25 && b[2]-b[0]>=w*.8 }
        val footer=rows.filter { (_,b) -> b[1]>=h*.85 }
        val navigation=footer.map { (n,_) -> navigationLabel(n.optString("text")) }.toSet()
            .intersect(setOf("店铺","客服","收藏"))
        val purchase=footer.any { (n,b) -> navigationLabel(n.optString("text")) in setOf("领券购买","立即购买") &&
            b[2]-b[0]>=w*.35 && b[2]>=w*.75 }
        val price=rows.any { (n,b) -> b[1]>h*.25 && b[1]<h*.85 && Regex("[¥￥]\\s*\\d").containsMatchIn(n.optString("text")) }
        val offer=rows.any { (n,b) -> navigationLabel(n.optString("text"))=="查看优惠" && b[0]>=w*.7 &&
            b[2]-b[0]<=w*.1 && b[1]>h*.25 && b[3]<h*.85 && b[3]-b[1]<=h*.06 }
        return shell && gallery && navigation.size>=2 && purchase && price && offer
    }
    /** JD education detail can replace purchase controls with an authentication CTA.
     * This proves only a readable product shell; it does not authorize that CTA.
     * Keep these independent anchors in sync with guided_pages.jd_readonly_detail.
     */
    internal fun jdReadOnlyDetail(state: JSONObject): Boolean {
        if (state.optString("packageName")!="com.jingdong.app.mall" ||
            state.optBoolean("protectedShop") || protectedShop(state)) return false
        val w=state.optInt("width");val h=state.optInt("height")
        if(w<=0 || h<=0)return false
        val rows=nodes(state).mapNotNull { node ->
            val box=node.optJSONObject("bounds") ?: return@mapNotNull null
            val names=listOf("left","top","right","bottom")
            if(names.any { box.opt(it) !is Int })return@mapNotNull null
            val b=names.map { box.getInt(it) }
            if(b[0]<0 || b[1]<0 || b[0]>=b[2] || b[1]>=b[3] || b[2]>w || b[3]>h)null else node to b
        }
        fun product(node:JSONObject)=node.optString("resourceId").startsWith("com.jd.lib.productdetail.feature:id/")
        val shell=rows.any { (n,b) -> product(n) &&
            n.optString("className") in setOf("androidx.drawerlayout.widget.DrawerLayout","androidx.viewpager.widget.ViewPager") &&
            b[2]-b[0]>=w*.8 && b[3]-b[1]>=h*.5 }
        val gallery=rows.filter { (n,b) -> Regex("商品图片\\d*").matches(navigationLabel(n.optString("text"))) &&
            n.optString("className")=="android.widget.ImageView" && b[1]<h*.1 && b[2]-b[0]>=w*.8 && b[3]<h*.6 }
            .singleOrNull()?.second ?: return false
        val counter=rows.any { (n,b) -> b[1]>=gallery[3]-h*.15 && b[3]<=gallery[3]+h*.02 &&
            Regex("^图集\\d+/\\d+(?:\\s|$)").containsMatchIn(navigationLabel(n.optString("text"))) }
        val prices=rows.filter { (n,b) -> product(n) && b[1]>=gallery[3]-h*.02 && b[3]<h*.85 &&
            Regex("^[¥￥]\\s*\\d").containsMatchIn(navigationLabel(n.optString("text"))) }
        val priceTop=prices.minOfOrNull { (_,b) -> b[1] } ?: return false
        val priceBottom=prices.filter { (_,b) -> b[1]==priceTop }.maxOf { (_,b) -> b[3] }
        val titles=rows.filter { (n,b) -> product(n) && n.optString("className")=="android.widget.TextView" &&
            navigationLabel(n.optString("text")).length>=15 && !Regex("[¥￥]").containsMatchIn(n.optString("text")) &&
            b[2]-b[0]>=w*.6 && b[1]>priceBottom && b[3]<h*.9 }
        val titleTop=titles.minOfOrNull { (_,b) -> b[1] } ?: return false
        if(titles.count { (_,b) -> b[1]==titleTop }!=1)return false
        val headings=rows.filter { (_,b) -> b[0]<w*.35 && b[1]>=priceBottom && b[3]<=titleTop }
            .map { (n,_) -> navigationLabel(n.optString("text")).trimEnd(':','：') }.toSet()
            .intersect(setOf("已享受","可再享","开通享"))
        val footer=rows.filter { (_,b) -> b[1]>=h*.9 }
        val navigation=footer.map { (n,_) -> navigationLabel(n.optString("text")) }.toSet()
        val authentication=footer.any { (n,b) -> product(n) && n.optString("className")=="android.widget.Button" &&
            navigationLabel(n.optString("text"))=="立即认证" && b[0]>w*.5 }
        return shell && counter && headings.size>=2 &&
            navigation.containsAll(setOf("店铺","客服","购物车")) && authentication
    }

    /** Authentication may be exposed as a label inside an otherwise blank button. */
    private fun authenticationTarget(state:JSONObject,target:JSONObject?):Boolean {
        if(target==null)return false
        if(navigationLabel(target.optString("text"))=="立即认证")return true
        val live=nodes(state)
        val bound=live.singleOrNull { exactTarget(target,it) } ?: return false
        val byRef=live.associateBy { it.optString("ref") }
        return live.filter { navigationLabel(it.optString("text"))=="立即认证" }.any { label ->
            generateSequence(label) { byRef[it.optString("parentRef")] }.drop(1).take(12)
                .any { it.optString("ref")==bound.optString("ref") }
        }
    }
    private val timer = Regex("\\d{1,2}\\s*[:：]\\s*\\d{2}\\s*[:：]\\s*\\d{2}")
    private val titleId = Regex("(?:ware_?name|product_?name|item_?title|detail_?title|sku_?name)$", RegexOption.IGNORE_CASE)
    private fun nodes(state: JSONObject): List<JSONObject> = state.optJSONArray("targets")?.let { array ->
        (0 until array.length()).map { array.getJSONObject(it) }
    } ?: emptyList()
    private fun geometry(node: JSONObject): String = node.optJSONObject("bounds")?.let { box ->
        listOf("left","top","right","bottom").joinToString(",") { box.optInt(it,-1).toString() }
    }.orEmpty()
    private fun explainedText(text: String): String {
        // Expiry times, prices and arbitrary numeric SKU descriptions are not timers.
        val expiry=Regex("有效期|有效至|截至|截止|开始时间|结束时间|\\d{4}[年./-]").containsMatchIn(text)
        val timed = if (!expiry && (timer.matches(text.trim()) || Regex("倒计时|距.{0,8}结束|还剩|剩余时间").containsMatchIn(text)))
            text.replace(timer,"<countdown>") else text
        // Keep the number of images; only the current page of an explicit image
        // counter can change. A bare 1/16 may be a product configuration.
        return timed.replace(Regex("^第\\d+张图片([,，、 ]*共\\d+张)$"),"第<page>张图片$1")
            .replace(Regex("^(图片[：: ]*)\\d+([/／]\\d+)$"),"$1<page>$2")
    }
    private fun entry(node: JSONObject, normalize: Boolean = false): String = listOf(
        if(normalize) explainedText(node.optString("text")) else node.optString("text"),
        node.optString("resourceId"),node.optString("className"),geometry(node),
        node.optBoolean("editable"),if(node.optBoolean("editable"))node.optString("value") else ""
    ).joinToString("|")
    private fun selections(state: JSONObject) = nodes(state).filter {
        !it.isNull("checked") || it.optBoolean("selected")
    }.map { entry(it,true)+"|"+it.opt("checked")+"|"+it.optBoolean("selected") }.sorted()
    private fun critical(state: JSONObject) = nodes(state).filter {
        val text=it.optString("text")
        titleId.containsMatchIn(it.optString("resourceId")) ||
            Regex("[\\d¥￥]|已选|规格|型号|颜色|尺码|容量|数量|配置|套餐|版本|选中").containsMatchIn(text)
    }.map { entry(it,true) }.sorted()

    fun sameCaptureContent(a: JSONObject, b: JSONObject): Boolean {
        if (a.optBoolean("protectedShop") || b.optBoolean("protectedShop") || protectedShop(a) || protectedShop(b) || selections(a)!=selections(b)) return false
        if (sameContent(a,b)) return true
        // Countdown changes occur behind SKU sheets and on cart promotions.
        // Preserve every price, quantity and selected value while ignoring time ticks.
        if (!protectedShop(a) && !protectedShop(b) &&
            (isCart(a) && isCart(b) || a.has("selectedSkuAdd") && b.has("selectedSkuAdd")) &&
            words(a).map { it.replace(timer, "<countdown>") } == words(b).map { it.replace(timer, "<countdown>") }) return true
        val detail = detailSurface(a) && detailSurface(b)
        val offers = offerSurface(a) && offerSurface(b)
        if ((!detail && !offers) || offerSurface(a) != offerSurface(b)) return false
        val clocks=StructuredCountdown.match(a,b)
        return nodes(a).filter { it.optString("text").isNotBlank() && it.optString("ref") !in clocks.before }.map { entry(it,true) }.sorted() ==
            nodes(b).filter { it.optString("text").isNotBlank() && it.optString("ref") !in clocks.after }.map { entry(it,true) }.sorted()
    }
    fun exactTarget(expected: JSONObject, current: JSONObject): Boolean =
        current.optBoolean("enabled",true) &&
            listOf("text","resourceId","className").all { expected.optString(it)==current.optString(it) } &&
            expected.optJSONObject("bounds")!=null && geometry(expected)==geometry(current)

    fun captureChanges(before: JSONObject, after: JSONObject): JSONObject {
        val a=nodes(before);val b=nodes(after)
        val removed=a.filter { old -> b.none { entry(old)==entry(it) } }
        val added=b.filter { next -> a.none { entry(next)==entry(it) } }
        val result=JSONObject().put("before_controls",a.size).put("after_controls",b.size)
            .put("removed_count",removed.size).put("added_count",added.size)
            .put("changed_count",maxOf(removed.size,added.size))
            .put("selection_changed",selections(before)!=selections(after))
            .put("critical_changed",critical(before)!=critical(after))
            .put("content_compatible",sameCaptureContent(before,after))
        fun money(s:JSONObject)=nodes(s).filter { Regex("[¥￥]|价格|到手价|合计|总价|满\\d|减\\d").containsMatchIn(it.optString("text")) }
            .map { entry(it,true) }.sorted()
        result.put("price_changed",money(before)!=money(after))
        if(before.optBoolean("protectedShop")||after.optBoolean("protectedShop")||protectedShop(before)||protectedShop(after))return result.put("text_redacted",true)
        result.put("countdown_context",JSONObject().put("matched_groups",StructuredCountdown.match(before,after).groups)
            .put("before",StructuredCountdown.context(before)).put("after",StructuredCountdown.context(after)))
        fun summaries(rows:List<JSONObject>)=JSONArray(rows.take(6).map { n -> JSONObject()
            .put("text",n.optString("text").take(96)).put("resource",n.optString("resourceId").take(80))
            .put("bounds",n.optJSONObject("bounds")) })
        return result.put("removed",summaries(removed)).put("added",summaries(added))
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
    fun canCapture(state: JSONObject, cartHandoff: Boolean = false, confirmedCart: Boolean = false, selectedHandoff: Boolean = false,
                   readonlyOfferHandoff: Boolean = false): Boolean =
        captureFailure(state, cartHandoff, confirmedCart, selectedHandoff, readonlyOfferHandoff) == null

    internal fun protectedImageText(text: String): Boolean = sensitive.containsMatchIn(text)
    internal fun protectedImageText(records: JSONArray): Boolean = (0 until records.length()).any {
        protectedImageText(records.optJSONObject(it)?.optString("text").orEmpty())
    }
    fun captureFailure(state: JSONObject, cartHandoff: Boolean = false, confirmedCart: Boolean = false, selectedHandoff: Boolean = false,
                       readonlyOfferHandoff: Boolean = false): String? {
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
        // A read-only handoff may inspect an unfamiliar layout. It grants no input.
        if (readonlyOfferHandoff) return if (state.optString("packageName") in
            setOf("com.taobao.taobao","com.tmall.wireless","com.jingdong.app.mall")) null else "unsupported_foreground"
        // A user selection handoff authorizes evidence capture even for an opaque WebView.
        // Button identification happens against the captured pixels, never inferred SKU values.
        if (selectedHandoff) return null
        val sku = labels.any { it.startsWith("已选：") || it.startsWith("规格：") || it.startsWith("型号：") } &&
            labels.any { it in setOf("确定", "确认规格", "完成选择") }
        val offers = labels.any { it.trim() in setOf("优惠", "领券中心", "可用优惠") } &&
            labels.any { it.trim() in setOf("关闭", "收起", "关闭优惠", "关闭弹窗", "关闭面板") }
        val confirmedShell = confirmedCart && state.optString("packageName") in setOf("com.taobao.taobao", "com.tmall.wireless", "com.jingdong.app.mall") &&
            labels.all { navigationLabel(it).trimEnd('.', '…', '。') in webShellLabels }
        val cartCandidate = cartHandoff && (CartSurface.hasHeading(state) || CartSurface.selectedCartTab(state) ||
            state.optBoolean("cartDestinationCandidate") || confirmedShell)
        val supported = isCart(state) || cartCandidate || state.has("selectedSkuAdd") || sku || offers || offerSurface(state) || taobaoReadOnlyDetail(state) || jdReadOnlyDetail(state) || labels.any { SelectedSkuCart.receipt.matches(it.trim()) || it.contains("加入购物车") || it.contains("优惠明细") || it.contains("优惠详情") ||
            it.contains("优惠管理") || it.contains("价格明细") || it.contains("可用优惠") }
        return if (supported) null else "capture_surface_unconfirmed"
    }
    fun permits(kind: String, intent: String, current: JSONObject, expected: JSONObject, app: String, shop: Boolean,
                otherSupportedShop: Boolean = false, boundSearchTarget: Boolean = false, boundNavigationTarget: Boolean = false, visualOffer: Boolean = false, visualCart: Boolean = false,
                searchControl: JSONObject? = null): Boolean {
        if (userOwnedCartAction(intent)) return false
        if (!current.optBoolean("screenReady") || current.optBoolean("protectedShop") || protectedShop(current)) return false
        // The live target is supplied here for all native controls, not only search.
        // A readable education product shell does not grant an authentication tap.
        if (kind=="tap" && authenticationTarget(current,searchControl)) return false
        if (kind in setOf("open_app", "open_link")) return shop || otherSupportedShop || current.optString("packageName") == app
        if (!shop) return false
        if (intent in setOf("OPEN_DISCOUNT_PANEL","OPEN_CART","OPEN_OFFER_SECTION","CLOSE_OFFER_VIEW","CLOSE_CART_SHEET","RETURN_SEARCH_HOME") &&
            selections(expected)!=selections(current))return false
        if (!sameContent(expected, current)) {
            val search = boundSearchTarget && intent in setOf("OPEN_SEARCH", "TYPE_SEARCH", "SUBMIT_SEARCH") &&
                (SearchInputGuard.stable(expected,current,searchControl,intent) ||
                    intent == "OPEN_SEARCH" && searchHeader(expected).let { it.isNotEmpty() && it == searchHeader(current) } ||
                    kind == "tap" && intent == "OPEN_SEARCH" && SearchEntryGuard.stable(expected,current,searchControl))
            val navigation = boundNavigationTarget && intent in setOf("OPEN_DISCOUNT_PANEL", "OPEN_CART", "OPEN_OFFER_SECTION", "CLOSE_OFFER_VIEW", "CLOSE_CART_SHEET", "CLOSE_POPUP", "RETURN_SEARCH_HOME", "SELECT_CART_ROW", "DESELECT_CART_ROW") &&
                sameCaptureContent(expected, current)
            // A popup's own carousel keeps changing its text (0.5.72 Taobao "好物立减/单品直降"
            // refused both closes). Its exact close node, still a mid-screen popup close and
            // with no selection change, is enough: closing commits nothing.
            val popup = boundNavigationTarget && kind == "tap" && intent == "CLOSE_POPUP" &&
                popupClose(expected) && popupClose(current) && selections(expected) == selections(current)
            if (!search && !navigation && !popup) return false
        }
        if (kind == "tap" && intent in setOf("SELECT_CART_ROW","DESELECT_CART_ROW")) return (boundNavigationTarget || visualCart) && isCart(current)
        if (kind == "swipe") return canCapture(current) && when (intent) {
            "FIND_OFFER_ENTRY" -> detailSurface(current) && !offerSurface(current)
            // A pictured offer sheet also opens over the cart ("金额明细", 0.5.109).
            "SCROLL_OFFER_CONTENT" -> offerSurface(current) || visualOffer && (detailSurface(current) || isCart(current))
            "SCROLL_CART_CONTENT" -> visualCart && isCart(current)
            else -> false
        }
        if (kind == "tap" && intent in setOf("OPEN_OFFER_SECTION", "CLOSE_OFFER_VIEW")) return boundNavigationTarget && offerSurface(current) || visualOffer
        if (kind == "tap" && intent == "CLOSE_CART_SHEET") return boundNavigationTarget && canCapture(current)
        // A shop popup's own close control, bound to the exact live node (Python found it
        // under a poplayer/dialog body); the semantic click never reaches the popup's buttons.
        if (kind == "tap" && intent == "CLOSE_POPUP") return boundNavigationTarget && popupClose(current)
        if (kind == "tap" && intent == "RETURN_SEARCH_HOME") return boundNavigationTarget && searchHomeTarget(current,searchControl)
        return (kind == "type_text" && intent == "TYPE_SEARCH") ||
            (kind == "tap" && intent in setOf("OPEN_SEARCH", "SUBMIT_SEARCH", "OPEN_DISCOUNT_PANEL", "OPEN_CART"))
    }
}
