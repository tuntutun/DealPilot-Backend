package com.dealpilot.mobile

import org.json.JSONArray
import org.json.JSONObject

internal class CompareHold(val hint: String, val observation: String = "", val restart: Boolean = false,
                           val missingRow:MissingRow?=null, val observedWindow:Int?=null) : Exception(hint)
internal class CompareExit(val hint: String) : Exception(hint)
internal class CompareNext(val hint: String) : Exception(hint)

internal fun JSONObject.box() = getJSONObject("bounds").let {
    Box(it.getInt("left"), it.getInt("top"), it.getInt("right"), it.getInt("bottom"))
}
internal enum class ReadAction { RECOVER_SEARCH, RETURN_RESULTS, DISMISS_AD, CLAIM_COUPON, HOME, SEARCH, FOCUS, TYPE, SUBMIT, IME, DETAIL, PANEL, OPTION, MORE, LESS, CART, FORWARD, BACKWARD }

internal data class Listing(val shop: String, val title: String, val node: JSONObject,
                            val visualAnchor:String?=null) {
    val key = shop.keyText() + "|" + (visualAnchor?.let { "image:$it" } ?: title.keyText())
}

internal class ComparePage(val state: JSONObject, val frame: Long, val jdMainFrame:Boolean=false,
                           val confirmedHome:Boolean=false, val skuPrompt:SkuEntry.Prompt?=null,
                           val allowPlainPicker:Boolean=false) {
    fun forPicker(allow:Boolean) = if (allow==allowPlainPicker) this
        else ComparePage(state,frame,jdMainFrame,confirmedHome,null,allow)
    fun withPrompt(value:SkuEntry.Prompt?) =
        if (skuPrompt==value) this else ComparePage(state,frame,jdMainFrame,confirmedHome,value,allowPlainPicker)
    val width = state.getInt("width")
    val height = state.getInt("height")
    val window = state.getInt("windowId")
    val pkg = state.getString("packageName")
    val nodes = state.getJSONArray("targets").objects()
    private val byId = nodes.associateBy { it.getString("ref") }
    fun node(id: String) = byId[id]
    fun label(n: JSONObject): String {
        val raw=n.optString("text").trim()
        return if (raw in setOf("+","＋","−","－","-")) raw else GuidedSurface.navigationLabel(raw)
    }
    val cells = nodes.map { n ->
        Cell(n.optString("text").trim(), n.box(), if (n.isNull("checked")) null else n.getBoolean("checked"),
            n.getString("ref"), n.optBoolean("selected"))
    }
    val cart = state.has("cartPageEvidence") || CartSurface.selectedCartTab(state) ||
        CartSurface.hasHeading(state) && cells.any { it.y > height*.74 && it.text.contains("结算") }
    fun isCartSurface()=cart || headedCart || state.optBoolean("cartHeaderCandidate")
    val blocked = cells.any { limits.containsMatchIn(it.text) }
    val protected = GuidedSurface.protectedShop(state) || cells.any { gate.containsMatchIn(it.text) }
    private val sortHeader = cells.any { it.y < height*.38 &&
        Regex("^(综合|销量|筛选|价格排序|京东物流)$|显示模式[,，]|搜索栏内容").containsMatchIn(it.label) }
    val collapsedTaobaoResults = !sortHeader && pkg==Store.TB.pkg && TaobaoResults.collapsed(cells,width,height)
    val resultsHeader = sortHeader || collapsedTaobaoResults
    // JD's gallery has its own 尺码 tab between 图集 and 口碑. Exclude just
    // this heading, only alongside a separate, intact product toolbar.
    private fun gallerySizeTab():Boolean {
        if (pkg!=Store.JD.pkg) return false
        return cells.any { size ->
            if (size.label!="尺码" || size.y !in height/5..height*2/3 || size.rect.width>width/4) return@any false
            val tabs=cells.filter { kotlin.math.abs(it.y-size.y)<height/45 }
            tabs.any { it.x<size.x && album.matches(it.label) } &&
                tabs.any { it.x>size.x && it.label in setOf("口碑","推荐") }
        }
    }
    private val galleryTab=gallerySizeTab()
    private fun galleryDetail():Boolean {
        if (resultsHeader || cart || protected || blocked || explicitSheet || !state.optBoolean("screenReady") ||
            state.optBoolean("truncated") || cells.count { heading.matches(it.label) }!=1 ||
            cells.any(::sheetControl)) return false
        val footer=cells.filter { it.rect.top>height*.81 && it.rect.bottom<=height }
        val add=footer.singleOrNull { SkuEntry.isAdd(it.label) } ?: return false
        val cartIcon=footer.singleOrNull { GuidedSurface.namedCartControl(it.label) } ?: return false
        return cartIcon.x<add.x && cartIcon.rect.width<width*.22 && add.rect.width<width*.55 &&
            footer.any { it.x<cartIcon.x && it.label in setOf("店铺","客服","联系客服") } &&
            footer.any { it.x>add.x && !it.rect.overlaps(add.rect) && it.label.endsWith("立即购买") }
    }
    private val jdGallery = galleryTab && galleryDetail()
    private val specText = !jdGallery && cells.any { heading.matches(it.label) } && cells.any {
        it.label.matches(Regex("数量|购买数量|已选.*|确定|加入购物车")) }
    // A detail can display size/color rows beside its ordinary cart toolbar.
    // Those words and an add button alone are not evidence of an overlay.
    val inlineSpecs = specText && !galleryTab && !cart && !protected && !blocked && !ComparePopup.modal(this) &&
        !state.optBoolean("truncated") && cells.none { it.label in sheetControls } && cells.any {
            it.rect.top>height*.75 && it.rect.width>=width*.2 && it.label in purchaseControls
        } && cells.any {
            it.rect.top>height*.75 && it.rect.width<width*.38 && GuidedSurface.namedCartControl(it.label)
        }
    private fun selector(n:JSONObject):Boolean {
        if (!clickable(n) || n.box().height>height/6) return false
        val text=SkuEntry.caption(this,n)
        return panelLabel.matches(text) && safeText(text) &&
            nodes.none { it!==n && descendant(it,n) && (it.optBoolean("clickable") ||
                it.optBoolean("editable") || unsafe.containsMatchIn(label(it))) }
    }
    // A result filter ("颜色", "已选…") and an in-card add button can coexist.
    // Keep real pickers, including a sheet drawn over a still-visible search bar.
    val sheet = specText && !(inlineSpecs && nodes.any(::selector)) && (
        !resultsHeader || cart || explicitSheet || cells.any {
            it.label in setOf("数量","购买数量","确定","确认") ||
                it.y>height*.8 && it.rect.width>=width*.2 && it.label in purchaseControls
        })
    val explicitSheet get() = ComparePopup.modal(this) ||
        cells.any { it.label=="关闭规格" || it.label=="关闭规格面板" }
    val sheetCanClose get() = sheet && !inlineSpecs && !isCartSurface() && !resultsHeader &&
        !protected && !blocked && !state.optBoolean("truncated") && state.optBoolean("screenReady") &&
        !ComparePopup.blocking(this) && (explicitSheet || qty>0)
    fun sameCartSheet(old:ComparePage) = identity==old.identity && frame>old.frame &&
        old.sheetCanClose && sheetCanClose && old.explicitSheet==explicitSheet &&
        old.qty==qty && old.selected==selected &&
        old.options().map(old::label)==options().map(::label)
    val headedCart = CartSurface.hasHeading(state) && !sheet &&
        cells.none { it.y > height*.65 && it.label in setOf("加入购物车","立即购买") }
    val globalSearch = cells.none { it.y < height*.28 && localSearch.containsMatchIn(it.text) }
    val jdSearchHome get() = pkg==Store.JD.pkg && JdHomeSearch.entry(this)!=null
    val detail = sheet || !resultsHeader && cells.any { it.y > height*.65 &&
        (SkuEntry.isAdd(it.label) || it.label in setOf("立即购买","选规格")) } && !jdSearchHome
    val searchField get() = nodes.singleOrNull { it.optBoolean("editable") && it.box().bottom < height*.28 }
    val suggestions = cells.any { it.label in setOf("历史搜索","搜索历史","猜你想搜","搜索发现","热门搜索","最近搜索","清空历史") }
    val emptySearchResults get()=cells.any { it.label.contains("没有找到相关") || it.label.contains("无搜索结果") }
    fun resultQueryMatches(query: String): Boolean? {
        val labels=nodes.filter { it.box().bottom<height*.28 }.mapNotNull { n ->
            val label=label(n)
            when {
                n===searchField -> n.optString("value")
                label.contains("搜索栏内容") && !label.startsWith("删除") ->
                    label.substringAfter("搜索栏内容").trim().ifBlank { label.substringBefore("搜索栏内容") }
                else -> null
            }?.keyText()?.takeIf { it.isNotBlank() }
        }
        val key=query.keyText()
        var complete=false
        for (label in labels) {
            if (label==key) { complete=true; continue }
            // A visibly ellipsized prefix is partial evidence, never an exact match.
            val prefix=label.trimEnd('…','.')
            if (prefix.length<6 || !key.startsWith(prefix) ||
                !(label.endsWith("…") || label.endsWith("..."))) return false
        }
        return true.takeIf { complete }
    }
    val identity get() = listOf(pkg,window,width,height)
    val selected get() = cells.filter { (it.selected || it.checked == true || it.label.startsWith("已选")) &&
        safeText(it.text) && it.y < height*.94 && it.label !in setOf("商品","详情","评价","推荐") }.map { it.text }.distinct()
    val qty get() = if (isCartSurface()) cells.mapNotNull { CartSku.checkoutCount(it,width,height) }.singleOrNull() ?: 0
        else cells.mapNotNull { quantity.matchEntire(it.text.replace(" ",""))?.groupValues?.get(1)?.toIntOrNull() }
        .distinct().singleOrNull() ?: cells.singleOrNull { n ->
            sheet && n.text.matches(Regex("[1-9][0-9]{0,2}")) && n.x > width*.55 &&
                cells.any { it.text in setOf("+","＋","增加数量") && it.x>n.x && kotlin.math.abs(it.y-n.y)<height*.018 }
        }?.text?.toIntOrNull() ?: 0

    private fun clickable(n: JSONObject) = n.optBoolean("clickable") && n.optBoolean("enabled") &&
        !n.optBoolean("editable") && n.isNull("checked") && Box(0,0,width,height).contains(n.box())
    internal fun descendant(n: JSONObject, root: JSONObject): Boolean {
        var at = n
        repeat(40) {
            if (at === root) return true
            at = byId[at.optString("parentRef")] ?: return false
        }
        return false
    }

    // Search-result cards must be independently actionable containers, never a price or + button.
    fun listings(): List<Listing> {
        if (cart || detail || !globalSearch || suggestions || !resultsHeader) return emptyList()
        val site=Store.entries.firstOrNull { it.pkg==pkg } ?: return emptyList()
        val found=nodes.mapNotNull { n ->
            val r = n.box()
            if (!clickable(n) || r.top < height*.095 || r.height !in height/10..height*59/100 ||
                r.width < width*.34 || n.optString("className").endsWith("Button") ||
                unsafe.containsMatchIn(label(n)) || n.optBoolean("scrollable")) return@mapNotNull null
            val parts = nodes.filter { descendant(it,n) && r.contains(it.box()) }
            if (parts.any { PlatformCandidates.media(site,it,label(it)) }) return@mapNotNull null
            val words = parts.map(::label).filter { it.isNotBlank() }
            if (words.none { Regex("[¥￥]\\s*\\d|\\d+(?:\\.\\d+)?元").containsMatchIn(it) }) return@mapNotNull null
            val shop = words.firstOrNull { shopName.matches(it) && safeText(it) }.orEmpty().removePrefix("逛过的店")
            if (site==Store.TB) return@mapNotNull TaobaoResults.listing(words,shop,n)
            val title = words.map { word ->
                word.substringBefore('｜').substringBefore('￥').substringBefore('¥')
                    .substringBefore("新人到手价").substringBefore("已售").take(110).trim()
            }.filter { it != shop && it.length >= 5 && safeText(it) }
                .maxByOrNull { it.length } ?: return@mapNotNull null
            if (title.length < 4) return@mapNotNull null
            Listing(shop,title,n)
        }.sortedBy { it.node.box().top }
        return found.filter { row -> row.visualAnchor==null || found.count { it.key==row.key }==1 }
            .distinctBy { it.key }
    }

    fun scrollNode(forward: Boolean) = nodes.filter { it.optBoolean("verticalScroll") &&
        it.optBoolean(if (forward) "scrollForward" else "scrollBackward") &&
        it.box().width >= width*.63 && it.box().height > height*.35 }.maxByOrNull { it.box().height }

    fun options(): List<JSONObject> = if (!sheet || cart) emptyList() else nodes.filter { n ->
        val r = n.box()
        clickable(n) && !heading.matches(label(n)) && !n.optString("className").endsWith("EditText") &&
            cells.any { it.y <= r.top && heading.matches(it.label) } &&
            !nodes.any { it !== n && descendant(it,n) && unsafe.containsMatchIn(label(it)) } &&
            r.top > height*.18 && r.bottom < height*.90 && r.width < width*.75 &&
            r.height < height*.13 && label(n).length in 1..38 && safeText(label(n)) &&
            label(n) !in setOf("数量","返回","评价","商品","详情","更多","关闭","×","+","-","＋","－","−","增加数量","减少数量","店铺","购物车","首页","规格说明","尺码表")
    }.take(60)

    fun chosen(label: String): Boolean {
        val key=label.keyText()
        return key.isNotEmpty() && selected.any { raw ->
            val line=GuidedSurface.navigationLabel(raw).removePrefix("已选").trim(' ','：',':')
            line.keyText()==key || line.split(Regex("[,，、；; /]+")).any { it.keyText()==key }
        }
    }

    fun belongs(target: CartTarget): Boolean {
        if (cart || headedCart || protected || blocked || !detail || state.optBoolean("truncated")) return false
        val words=cells.filter { it.y<height*.90 && it.text.length<=160 }.map { it.label }
        val shops=words.filter { shopName.matches(it) }.map { it.storeKey() }.distinct()
        return target.item.keyText().length>=2 && target.shop.isNotBlank() &&
            words.any { it.keyText().contains(target.item.keyText()) } &&
            (shops.isEmpty() || shops.singleOrNull()==target.shop.storeKey())
    }

    fun addButton(fromPicker:Boolean=false,visionConfirmed:Boolean=false): JSONObject? {
        if (!sheet || inlineSpecs && qty==0 || cart || headedCart || protected || blocked ||
            !state.optBoolean("screenReady") || ComparePopup.blocking(this)) return null
        return nodes.singleOrNull { n ->
            if (!clickable(n) || n.optBoolean("skuPopup") || n.optBoolean("skuExpand") ||
                n.optBoolean("skuChoice") || n.box().top<=height*.68 || n.box().width<=width*.22) return@singleOrNull false
            val text=SkuEntry.caption(this,n)
            (SelectedSkuCart.isAdd(text) || SkuEntry.isAdd(text) ||
                fromPicker && text in setOf("确定","确认") && SkuEntry.confirm(this,visionConfirmed)) && SkuEntry.fits(this,n)
        }
    }

    fun detailProof(target: CartTarget): DetailProof? {
        if (!belongs(target) || cells.none { it.label.storeKey()==target.shop.storeKey() }) return null
        return DetailProof(window,target.shop,target.item)
    }

    fun binding(target: CartTarget, labels: List<String>, proof: DetailProof? = null, fromPicker:Boolean=false): ReplaySheet? {
        if (!belongs(target) || !sheet || qty!=target.qty || selected.isEmpty() ||
            labels.isEmpty() || !labels.all(::chosen) ||
            cells.any { it.label in setOf("库存不足","已售罄","无货","已下架","已失效","不可购买") }) return null
        // Tie the approval to live item evidence, not to the option labels alone.
        // Some sheets cover the store name. A verified same-window detail can supply it
        // only while the item remains visible. A pause or any conflicting shop invalidates it.
        if (detailProof(target)==null && proof!=DetailProof(window,target.shop,target.item)) return null
        val button=addButton(fromPicker) ?: return null
        return ReplaySheet(window,target.shop,target.item,labels,selected.sorted(),qty,button.box(),proof,fromPicker)
    }

    private fun stepButton(n: JSONObject,up: Boolean): Boolean {
        if (!sheet || cart || headedCart || qty==0) return false
        val b=n.box()
        val names=if (up) setOf("+","＋","增加数量") else setOf("-","−","－","减少数量")
        if (label(n) !in names || b.width>width*.19 || b.height>height*.09 ||
            b.top<height*.2 || b.bottom>height*.92 || b.x<width*.45) return false
        return cells.any { c ->
            (c.text==qty.toString() || quantity.matches(c.text.replace(" ",""))) &&
                kotlin.math.abs(c.y-b.y)<height*.022 && (if (up) b.x-c.x else c.x-b.x) in 1..width/4
        }
    }

    private fun parent(n: JSONObject) = byId[n.optString("parentRef")]
    private fun homeLabel(n: JSONObject): String {
        // Taobao can use a completely blank home search wrapper. Its live
        // resource id and bounds remain part of the before/after binding.
        if (label(n).isBlank() && n.box().width>=width*.55 && n.box().bottom<=height*.28 &&
            searchBarId.matches(n.optString("resourceId").substringAfterLast('/')) &&
            nodes.none { it!==n && descendant(it,n) && (it.optBoolean("clickable") ||
                it.optBoolean("editable") || localSearch.containsMatchIn(label(it)) || unsafe.containsMatchIn(label(it))) })
            return "搜索栏"
        val holder = parent(n)
        if (label(n).isBlank() && holder != null && !holder.optBoolean("clickable") &&
            holder.box().contains(n.box()) && label(holder) == "搜索栏" && SearchEntryGuard.shapeRefusal(state,n)==null &&
            nodes.count { parent(it) === holder && clickable(it) && SearchEntryGuard.shapeRefusal(state,it)==null } == 1)
            return label(holder)
        return label(n)
    }
    internal fun homeSearchNode(n:JSONObject)=globalSearch && clickable(n) &&
        !n.optBoolean("password") && !unsafe.containsMatchIn(label(n)) &&
        n.box().top<height*.25 && homeLabel(n) in setOf("搜索栏","搜索框","搜索商品","搜索宝贝") &&
        SearchEntryGuard.shapeRefusal(state,n)==null

    private fun homeTab():JSONObject? {
        if (!SearchEntryGuard.hasNavigation(state) || sheet || protected || blocked || resultsHeader ||
            state.optBoolean("truncated") || ComparePopup.modal(this) || GuidedSurface.offerSurface(state)) return null
        return nodes.singleOrNull { n ->
            val b=n.box()
            clickable(n) && !n.optBoolean("selected") && b.top>height*.78 && b.right<=width*.31 &&
                b.height<=height*.12 && label(n).replace(Regex("[,， ]"),"") in setOf("首页","首页未选中")
        }
    }
    private fun entryState(n: JSONObject): JSONObject {
        if (homeLabel(n)==label(n)) return state
        // A standalone non-clickable search heading can own one full-width clickable child.
        val copy = JSONObject(state.toString())
        copy.getJSONArray("targets").objects().single { it.getString("ref")==n.getString("ref") }
            .put("text",homeLabel(n))
        return copy
    }
    fun searchRefusal(old:ComparePage,previous:JSONObject,entry:JSONObject):String {
        if (!state.optBoolean("screenReady") || !globalSearch || protected || blocked) return "surface"
        val fresh=entryState(entry)
        val bound=fresh.getJSONArray("targets").objects().singleOrNull { it.optString("ref")==entry.optString("ref") }
        return SearchEntryGuard.refusal(old.entryState(previous),fresh,bound) ?: "node_binding"
    }

    private fun containedLabel(n: JSONObject, accept: (String) -> Boolean): Boolean {
        if (accept(label(n))) return true
        if (label(n).isNotBlank()) return false
        val children = nodes.filter { parent(it) === n && label(it).isNotBlank() }
        val child = children.singleOrNull() ?: return false
        return !child.optBoolean("clickable") && n.box().contains(child.box()) && accept(label(child))
    }

    // JD can expose a blank cart button with two children (count + label).
    // The count is not a second action. Require a genuine detail footer, and
    // never treat an add/purchase button, nested control or login as navigation.
    private fun jdCartWithBadge(n:JSONObject):Boolean {
        if (pkg!=Store.JD.pkg || n.optString("text").isNotBlank() || !detail || protected || blocked ||
            resultsHeader || state.optBoolean("truncated") || ComparePopup.modal(this)) return false
        val box=n.box()
        if (box.top<height*.83 || box.right>width*.50 || box.width>width*.20 || box.height>height*.12) return false
        val children=nodes.filter { parent(it)===n }
        if (children.size!=2 || children.any { child -> child.optBoolean("clickable") || child.optBoolean("editable") ||
                !child.isNull("checked") || !box.contains(child.box()) || nodes.any { parent(it)===child } }) return false
        val name=children.singleOrNull { label(it)=="购物车" } ?: return false
        val count=children.single { it!==name }
        return count.box().bottom<=name.box().top && count.optString("text").trim().matches(Regex("""[0-9]{1,4}\+?"""))
    }

    fun find(op: ReadAction): JSONObject? = when (op) {
        ReadAction.DISMISS_AD -> ComparePopup.close(this)
        ReadAction.CLAIM_COUPON -> ComparePopup.claim(this)
        ReadAction.FORWARD, ReadAction.BACKWARD -> scrollNode(op == ReadAction.FORWARD)
        ReadAction.FOCUS, ReadAction.TYPE -> searchField
        ReadAction.IME -> searchField?.takeIf { it.optBoolean("imeEnter") && it.optBoolean("focused") }
        ReadAction.SUBMIT -> if (pkg==Store.JD.pkg) SearchInputGuard.submitTarget(state)
            else nodes.singleOrNull { n -> globalSearch && searchField!=null && clickable(n) &&
                !unsafe.containsMatchIn(label(n)) && n.box().bottom<height*.28 && SearchInputGuard.compareSubmit(n,nodes) }
        ReadAction.HOME -> if (pkg==Store.JD.pkg) JdHomeSearch.homeTab(this) else homeTab()
        ReadAction.SEARCH -> if (pkg==Store.JD.pkg) JdHomeSearch.entry(this)
        else if (isCartSurface() || detail || resultsHeader || sheet || blocked || protected ||
            state.optBoolean("truncated") || !SearchEntryGuard.hasNavigation(state) ||
            ComparePopup.modal(this) || GuidedSurface.offerSurface(state) || nodes.any { n ->
                n.box().top>height*.78 && (label(n).startsWith("首页") && label(n).contains("未选中") ||
                    n.optBoolean("selected") && label(n).startsWith("我的"))
            }) null
        else nodes.filter(::homeSearchNode).let { found -> found.singleOrNull { n ->
            found.none { outer -> outer !== n && descendant(n,outer) && outer.box()==n.box() }
        } }
        else -> nodes.filter { n ->
            val name = label(n)
            val r = n.box()
            clickable(n) && !unsafe.containsMatchIn(name) && when (op) {
                ReadAction.MORE,ReadAction.LESS -> stepButton(n,op==ReadAction.MORE)
                ReadAction.CART -> !cart && (!sheet || inlineSpecs) && (r.top > height*.69 || r.bottom < height*.23) && r.width < width*.38 &&
                    (containedLabel(n) { GuidedSurface.namedCartControl(it) } || jdCartWithBadge(n))
                ReadAction.PANEL -> detail && !sheet && !cart && selector(n)
                else -> false
            }
        }.singleOrNull()
    }

    /** Bind to a fresh node in the same window, and check its role again immediately before dispatch. */
    fun rebind(old: ComparePage, n: JSONObject, op: ReadAction, query: String,
               rejected:(String)->Unit={}): JSONObject? {
        fun refuse(reason:String):JSONObject? { rejected(reason); return null }
        if (identity!=old.identity) return refuse("window_changed")
        if (protected || blocked || !state.optBoolean("screenReady")) return refuse("guard")
        if (old.node(n.optString("ref"))!==n) return refuse("stale_node")
        if (!globalSearch && op in searchOps) return refuse("not_global")
        if (pkg==Store.JD.pkg && op in setOf(ReadAction.DETAIL,ReadAction.PANEL,ReadAction.FORWARD,ReadAction.BACKWARD)
            && ComparePopup.blocking(this)) return null
        if (op==ReadAction.SEARCH && pkg==Store.JD.pkg) {
            if (!JdHomeSearch.stillHome(old,this)) return null
            val bound=find(op) ?: return null
            return bound.takeIf { BoundButton.same(n,bound) && old.jdEntryPoint(n)!=null && jdEntryPoint(bound)!=null }
        }
        if (query.isNotEmpty() && (op==ReadAction.FORWARD ||
                op==ReadAction.BACKWARD && pkg==Store.TB.pkg)) {
            if (op==ReadAction.BACKWARD && old.collapsedTaobaoResults && !collapsedTaobaoResults)
                return refuse("header_visible")
            if (old.find(op)!==n || !old.sameResultPage(this,query)) return refuse("results_context")
            // Scroll the current results container, even when the sticky header moved it.
            return scrollNode(op==ReadAction.FORWARD)?.takeIf { it.optBoolean("enabled") && !it.optBoolean("editable") }
        }
        val live = if (op==ReadAction.TYPE || op==ReadAction.FOCUS || op==ReadAction.IME) {
            val field=searchField
            if (field==null) return refuse("missing_or_multiple_editors")
            if (!field.optBoolean("enabled")) return refuse("editor_disabled")
            if (!SearchInputGuard.sameField(n,field)) return refuse("editor_changed")
            field
        } else nodes.singleOrNull { BoundButton.same(n,it) && it.optBoolean("enabled") &&
            it.optBoolean("editable") == n.optBoolean("editable") && it.optBoolean("clickable") == n.optBoolean("clickable") }
            ?: return null
        if (cart && op !in setOf(ReadAction.HOME,ReadAction.FORWARD,ReadAction.BACKWARD)) return null
        val allowed = when (op) {
            ReadAction.DISMISS_AD, ReadAction.CLAIM_COUPON -> old.find(op)===n && find(op)===live && old.selected==selected && old.qty==qty &&
                ComparePopup.evidence(old)==ComparePopup.evidence(this)
            ReadAction.CART -> old.find(op)===n && find(op)===live &&
                (!old.jdGallery || jdGallery && CandidateBinding.sameEntryProduct(old,this))
            ReadAction.DETAIL -> old.listings().singleOrNull { it.node === n }?.let { item ->
                listings().count { it.key == item.key && it.node === live } == 1
            } == true
            ReadAction.PANEL -> if (SkuEntry.addControl(old,n) || SkuEntry.addControl(this,live))
                SkuEntry.samePicker(old,this,n,live)
                else find(op)===live && old.find(op)===n && SkuEntry.caption(old,n)==SkuEntry.caption(this,live) &&
                    CandidateBinding.sameEntryProduct(old,this)
            ReadAction.FORWARD -> find(op)===live && old.find(op)===n && (!old.detail ||
                SkuEntry.canSeek(old) && SkuEntry.canSeek(this) && old.selected==selected && old.qty==qty &&
                CandidateBinding.sameEntryProduct(old,this))
            ReadAction.MORE,ReadAction.LESS -> old.qty==qty && old.selected==selected &&
                old.find(op)===n && find(op)===live
            ReadAction.OPTION -> old.options().any { it === n } && options().any { it === live } &&
                !live.optBoolean("selected") && old.selected == selected
            ReadAction.SEARCH -> {
                val fresh = entryState(live)
                val bound = fresh.getJSONArray("targets").objects().single { it.getString("ref")==live.getString("ref") }
                old.find(op) === n && find(op) === live && SearchEntryGuard.stable(old.entryState(n),fresh,bound)
            }
            ReadAction.TYPE, ReadAction.SUBMIT, ReadAction.FOCUS, ReadAction.IME -> {
                val submit = op == ReadAction.SUBMIT
                val field = searchField ?: return null
                val intent = if (submit) "SUBMIT_SEARCH" else "TYPE_SEARCH"
                (op != ReadAction.IME || field.optBoolean("focused")) &&
                    old.globalSearch && !old.detail && !old.cart && !detail && !headedCart &&
                    old.find(op) === n && find(op) === live &&
                    (!(submit || op==ReadAction.IME) || field.optString("value")==query &&
                        old.searchField?.optString("value")==query && !field.optBoolean("hintShown")) &&
                    query.length in 1..60 && SearchInputGuard.stable(old.state,state,live,intent,compare=true,rejected=rejected)
            }
            else -> find(op) === live && old.find(op) === n
        }
        return live.takeIf { allowed }
    }

    companion object {
        private const val unsafeActions="购物袋|加购|加入|放入|领券|减购|领红包|去使用|试用|退款|领补贴|收货|退货|修改|收取|清空|预订|抢购|保存|完成|换购|送礼|评价|客服|领用|优惠|领取|购买|下单|支付|结算|付款|确认|确定|提交|勾选|全选|删除|移除|开通|关注|收藏|分享|同意|授权|立即抢|订阅|拍下|兑换|去抢|一键|秒杀|切换账号|联系客服"
        val unsafe = Regex("$unsafeActions|自动")
        // 自动 can describe an appliance variant. Billing and enrolment remain forbidden.
        val unsafeVariant = Regex("$unsafeActions|续费|续订|扣款|代扣|续约|自动下单")
        val limits = Regex("操作.{0,4}频繁|访问受限|账号异常|访问过于频繁")
        val gate = Regex("验证码|安全验证|登录验证|滑块|请先登录|请登录|立即登录|账号登录|短信登录|人脸识别|确认订单|收银台|输入密码")
        val personal = Regex("地址|配送至|收货|送至|定位|电话|联系人|[0-9]{3}[*＊]{3,}|1[3-9][0-9]{9}|@|://|订单号|账号|隐私|昵称|小区|门牌")
        val shopName = Regex("^.{1,40}(?:旗舰店|专卖店|专营店|授权经销商|自营店|自营|店铺|超市|商行|商城|官方店|小店|折扣店|品牌店)$")
        internal val heading = Regex("""(?:颜色分类|颜色|机身颜色|外观|尺码|鞋码|尺寸|规格分类|套餐类型|套餐|选择规格|商品规格|机身内存|版本|版本选择|款式|容量|型号|内存容量|存储容量|存储版本|包装)(?:[（(]\d+[)）])?""")
        internal val localSearch = Regex("店内|搜本店|搜店铺|外卖搜索|秒送搜索|小时达搜索|附近门店搜索|搜索本店|店铺内搜索")
        private val quantity = Regex("(?:购买)?数量[:：]?([1-9][0-9]{0,2})(?:件|双|个)?")
        private val panelLabel = Regex("^(?:选规格|选择(?:商品规格|规格|颜色|尺码|款式|版本|容量|套餐|型号|尺寸|分类)|已选(?:择|规格)?|规格)(?:[:： ，,].*)?$")
        private val album = Regex("""图集(?:\s*\d+\s*/\s*\d+)?""")
        private val sheetMarker = Regex("^(?:已选|(?:购买|增加|减少)?数量|关闭|增值服务|保障服务|优选服务|确认订单|提交订单|立即支付)")
        private val purchaseControls = setOf("加入购物车","添加到购物车","加购物车","加入购物袋","立即购买")
        private val sheetControls = setOf("确定","确认","关闭","关闭规格","关闭规格面板","×","✕","✖")
        internal fun sheetControl(c:Cell)=c.label in sheetControls || c.text in setOf("+","＋","−","－","-") ||
            sheetMarker.containsMatchIn(c.label) || c.checked==true
        private val searchBarId=Regex("(?:(?:tb|tmall|home|header)_)*search(?:_?(?:box|bar|view|layout|container|entry))+",RegexOption.IGNORE_CASE)
        private val searchOps = setOf(ReadAction.SEARCH,ReadAction.FOCUS,ReadAction.TYPE,ReadAction.SUBMIT,ReadAction.IME)
        fun safeText(s: String) = s.isNotBlank() && s.length <= 120 && !personal.containsMatchIn(s) &&
            !gate.containsMatchIn(s) && !unsafe.containsMatchIn(s) && !limits.containsMatchIn(s)
    }
}
