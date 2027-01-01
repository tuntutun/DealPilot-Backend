package com.dealpilot.mobile

import java.text.Normalizer

/** Binds an interrupted visit to the result that was tapped, never to the
 * source query or the model's rank. This permits reading a page or opening
 * its native options only. Cart writes still need their own SKU proof. */
internal object CandidateBinding {
    private val token=Regex("""[a-z0-9]+(?:[._+-][a-z0-9]+)*""")
    private val suffix=Regex("""(?<![a-z0-9])([a-z]{1,8}\d{4})\s+(\d{3})(?![a-z0-9])""")
    private val edition=Regex("""(?<![a-z0-9])(?:pro|max|ultra|mini|lite|plus)(?![a-z0-9])""")
    private val accessory=Regex("适用|兼容|替换|配件|保护套|手机壳|贴膜|钢化膜|鞋带|鞋垫")
    private val shopBadge=Regex("""^(?:超级店|本周上新|逛过的店|\d{1,2}年老店|店铺粉丝\d+(?:\.\d+)?[千万]?)""")
    private val returningBuyers=Regex("""^店铺回头客\s*\d+(?:\.\d+)?[千万]?\+?\s*""")
    private val recommendations=Regex("猜你喜欢|看了又看|为你推荐|商品推荐|相似商品|商品评价|图文详情")
    fun productEnd(cells:List<Cell>,height:Int)=cells.asSequence()
        .filter { recommendations.containsMatchIn(it.label) && (it.y>height*.18 || it.label !in setOf("商品评价","图文详情")) }
        .minOfOrNull { it.rect.top } ?: height

    private fun normalize(s:String)=suffix.replace(Normalizer.normalize(s,Normalizer.Form.NFKC).lowercase()) {
        it.groupValues[1]+"-"+it.groupValues[2]
    }
    private fun models(s:String)=token.findAll(s).map { it.value }.filter {
        it.first() in 'a'..'z' && it.count(Char::isDigit)>=3
    }.toSet()

    // A hint can stop a scroll. It cannot establish the identity of a cart row.
    fun modelHints(text:String)=models(normalize(text))

    // Only for locating a search result again before the tap. A price,
    // delivery estimate or fan count cannot prove the identity of a product.
    private val tailPrice=Regex("""(?<![0-9.])\d{1,6}(?:\.\d{1,2})?元(?=[,，\s]|$)""")
    fun refreshedCard(wanted:Listing,rows:List<Listing>):Listing? {
        val shop=shopKey(wanted.shop)
        if (shop.isBlank()) return null
        fun name(title:String)=normalize(tailPrice.find(title)?.let { title.take(it.range.first) } ?: title).keyText()
        val key=name(wanted.title)
        if (key.length<8 || key.none(Char::isDigit)) return null
        return rows.singleOrNull { shopKey(it.shop)==shop && name(it.title)==key }
    }

    // Only normalize listing decorations for read-only comparisons. Payment and
    // cart operations must still prove the merchant from the actual live store.
    fun shopKey(raw:String,site:Store?=null):String {
        val label=GuidedSurface.navigationLabel(raw)
        val name=if (site==Store.JD && returningBuyers.containsMatchIn(label))
            label.replaceFirst(returningBuyers,"").trim() else label.replaceFirst(shopBadge,"").trim()
        return (if (ComparePage.shopName.matches(name)) name else label).storeKey()
    }

    // Some search cards have no merchant text. Only use a single merchant
    // actually displayed on this candidate's detail or picker for cart lookup.
    private val shopAction=Regex("关注店铺|进入店铺|查看店铺|推荐店铺|全部店铺|收藏店铺|浏览店铺")
    fun observedShop(detail:ComparePage,words:List<String>,checked:Pair<ComparePage,String>?=null):String? =
        (identityRows(detail).map { it.label }+words+listOfNotNull(checked?.takeIf { it.first===detail }?.second))
            .filter { ComparePage.shopName.matches(it) && !shopAction.containsMatchIn(it) &&
                ComparePage.safeText(it) && shopKey(it).isNotBlank() }
            .distinctBy(::shopKey).singleOrNull()

    enum class Evidence(val hint:String) {
        MATCH(""), PAGE("当前页面无法核对"), SHOP("店铺不一致"), MODEL("商品型号不一致"),
        VARIANT("版本或商品类型不一致"), MISSING("缺少可核对的商品名称或型号"), AMBIGUOUS("候选含多个型号")
    }

    // Do not allow a title from the previous frame to prove a replacement
    // product in the same Activity. This is local and only used on recovery.
    fun anchors(p:ComparePage)=p.cells.filter {
        it.y<p.height*.90 && it.label.length in 4..160 && it.label.none { c -> c=='¥' || c=='￥' }
    }.map { it.label to it.rect }.toSet()

    // Allow text to reflow during the read-only model turn. Include short
    // titles and model numbers even if the line also contains a price.
    private val price=Regex("""[¥￥]\s*\d+(?:\.\d{1,2})?|(?<![\d.])\d+(?:\.\d{1,2})?元""")
    fun productLabels(p:ComparePage):List<String> {
        val end=minOf(productEnd(p.cells,p.height),p.height*9/10)
        return p.cells.filter { it.y<end && it.label.isNotBlank() }
            .map { price.replace(it.label.trim(),"").trim() }.filter(String::isNotEmpty).sorted()
    }

    // A model turn may span a carousel change, a promotion or a split timer.
    // Check only identity evidence, never an inventory of all rendered strings.
    private fun identityRows(p:ComparePage):List<Cell> {
        val end=minOf(productEnd(p.cells,p.height),p.height*9/10)
        return p.cells.filter { it.y<end && it.label.isNotBlank() }
    }

    fun entryChange(before:ComparePage,after:ComparePage):String? {
        if (before.identity!=after.identity) return "window"
        val a=identityRows(before)
        val b=identityRows(after)
        fun shops(rows:List<Cell>)=rows.map { it.label }.filter(ComparePage.shopName::matches).map(::shopKey).toSet()
        if (shops(a)!=shops(b)) return "shop"
        // Only use product text, not a numeric fragment, clock or promotional copy.
        fun titles(rows:List<Cell>)=rows.filter { c ->
            c.y>before.height/8 && !c.selected && c.checked==null &&
                !ComparePage.shopName.matches(c.label) && !decoration.containsMatchIn(c.label) &&
                (c.label.count(Char::isLetter)>=2 && c.label.length>=5 || modelHints(c.label).isNotEmpty())
        }
        val left=titles(a)
        val right=titles(b)
        fun codes(rows:List<Cell>)=rows.flatMap { modelHints(it.label) }.toSet()
        val old=codes(left)
        val now=codes(right)
        if (old!=now) return "model"
        if (old.isNotEmpty()) return null
        // Detect a replaced model-less title at the same position. A reflow
        // or an unrelated label appearing elsewhere does not veto a tap.
        fun title(c:Cell)=price.replace(c.label,"").keyText()
        val anchor=left.maxByOrNull { title(it).length }
        if (anchor!=null && right.none { title(it)==title(anchor) } &&
            right.any { it.rect.overlaps(anchor.rect) && title(it)!=title(anchor) }) return "title"
        return null
    }
    private val decoration=Regex("优惠|失效|销量|已售|月销|倒计时|[:：]\\d{2}|补贴|限时|还剩|人看过|人已买|人付款|评价|领券|到手价|已选|运费|配送|满减|促销")
    fun sameEntryProduct(before:ComparePage,after:ComparePage)=entryChange(before,after)==null

    fun inspect(wanted:Listing,p:ComparePage,ocr:List<Cell> = emptyList()):Evidence {
        if (!p.detail || p.isCartSurface() || p.blocked || p.protected || p.resultsHeader ||
            !p.state.optBoolean("screenReady") || p.state.optBoolean("truncated") ||
            !p.sheet && ComparePopup.modal(p)) return Evidence.PAGE
        val cells=p.cells+ocr
        val end=productEnd(cells,p.height)
        val words=cells.filter { it.y<end && it.y<p.height*.90 && it.label.length in 1..160 }
            .map { it.label }.distinct()
        val site=Store.JD.takeIf { p.pkg==it.pkg }
        val shops=words.filter { ComparePage.shopName.matches(it) }.map { shopKey(it,site) }.distinct()
        val shop=shopKey(wanted.shop,site)
        val sameShop=shop.isNotBlank() && shops.singleOrNull()==shop
        if (shops.size>1 || shops.isNotEmpty() && shop.isNotBlank() && !sameShop) return Evidence.SHOP
        val title=normalize(wanted.title)
        val codes=models(title)
        if (codes.size>1) return Evidence.AMBIGUOUS
        if (title.keyText().length<5) return Evidence.MISSING
        val lines=words.filterNot { ComparePage.shopName.matches(it) }.map(::normalize)
        val seen=lines.flatMap(::models).toSet()
        if (codes.isNotEmpty() && seen.any { it !in codes }) return Evidence.MODEL
        val code=codes.singleOrNull()
        val variants=edition.findAll(title).map { it.value }.toSet()
        var match=false
        for (line in lines) {
            val exact=line.keyText()==title.keyText()
            if (!exact && (code==null || code !in models(line))) continue
            if (variants!=edition.findAll(line).map { it.value }.toSet() ||
                accessory.containsMatchIn(line)!=accessory.containsMatchIn(title)) return Evidence.VARIANT
            if (exact && (p.sheet || sameShop)) match=true
            if (code==null || code !in models(line)) continue
            val name=title.replace(code,"").keyText()
            val text=line.replace(code,"").keyText()
            if (sameShop || code.length>=6 && name.windowed(5).any { text.contains(it) }) match=true
        }
        return if (match && (codes.isEmpty() || seen==codes)) Evidence.MATCH else Evidence.MISSING
    }
}
