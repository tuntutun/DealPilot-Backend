package com.dealpilot.mobile

/** Taobao card and layout evidence. The platform loop still owns query verification. */
internal object TaobaoResults {
    private val badge=Regex("""^(?:入选|登上|上榜|榜单|热销榜|行业榜|热销爆款|同款低价|权威检测|假一赔十|退货宝|新品首发|官方立减|满减|首单|券后|补贴后|已补|店铺券|品牌新客|全网|包邮|官方正品|已售|月销|折后|直播|广告$)|(?:热销|好评|人气|品牌|畅销|销量|推荐)榜|^(?:[\d.]+万?\+?人(?:付款|收货|购买)|\d+年老店)""")
    private val prefix=Regex("""^(?:天猫(?:奢品)?|百亿补贴|淘宝|补贴|广告|官方补贴)[\s·|｜,，]*""")
    private val price=Regex("""[¥￥]\s*\d+(?:\.\d{1,2})?|\d+(?:\.\d{1,2})?元""")
    private val splitter=Regex("""[\r\n｜|]""")
    // Taobao exposes a product, price and sales counter as one accessibility
    // label. Only parse a trailing statistic inside the text of a result card.
    private val sales=Regex("""\s*(?:全网)?\d+(?:\.\d+)?[千万亿]?\+?人付款$""")
    private val footer=Regex("""(?:进店|官方频道)$|^(?:更多|月涨粉|好评率)""")
    private val tailPrice=Regex("""\s+\d+(?:\.\d+)?元$""")

    // An inert price caption can sit on top of a commerce button. A combined
    // accessibility label starting with a product title is not a price button.
    fun priceOrAdd(label:String):Boolean = label=="+" || label=="＋" ||
        price.find(label)?.range?.first==0

    private fun product(raw:String,shop:String,minLength:Int=5):String? {
        val label=raw.trim()
        if (footer.containsMatchIn(label)) return null
        val display=if (sales.containsMatchIn(label))
            label.replace(sales,"").replace(tailPrice,"") else label
        val text=display.replaceFirst(prefix,"").trim()
            .substringBefore('￥').substringBefore('¥').substringBefore("新人到手价")
            .substringBefore("已售").trim().take(110)
        return text.takeIf { it.length>=minLength && it.count(Char::isLetter)>=2 &&
            !badge.containsMatchIn(it) && it!=shop && !ComparePage.shopName.matches(it) &&
            !PlatformCandidates.mediaLabel(Store.TB,it) && ComparePage.safeText(it) }
    }

    fun listing(words:List<String>,shop:String,node:org.json.JSONObject):Listing? {
        val title=words.asSequence().flatMap { it.split(splitter) }.mapNotNull { product(it,shop) }
            .maxByOrNull { it.length }
        if (title!=null) return Listing(shop,title,node)
        // Sparse native cards may expose only the shop, price and a badge. The
        // anchor binds local image reads, never a product title or a tap.
        if (shop.isBlank()) return null
        val value=words.filterNot { badge.containsMatchIn(it) && !it.startsWith("券后") && !it.startsWith("补贴后") }
            .flatMap { price.findAll(it).map { m -> m.value.filter { c -> c.isDigit() || c=='.' } } }
            .distinct().singleOrNull() ?: return null
        return Listing(shop,"",node,visualAnchor=value)
    }

    // On wide list rows the title is beside the thumbnail, above the price.
    // Do not import lines from neighbours, the thumbnail, a badge or the footer.
    fun imageTitle(box:Box,lines:List<Cell>,shop:String):String? {
        if (box.width<box.height*3/2) return null
        val region=lines.filter { box.contains(it.rect) && it.rect.left>=box.left+box.width/3 &&
            it.y<box.top+box.height*46/100 && it.rect.height in 1..box.height/4 }.sortedBy { it.y }
        val parts=region.takeWhile { !price.containsMatchIn(it.label) }
            .mapNotNull { product(it.label,shop,minLength=2) }.distinct().take(2)
        return parts.joinToString("").take(110).takeIf { it.length>=5 && ComparePage.safeText(it) }
    }

    // Only stop pagination. Independent visual ranking and detail checks stay mandatory.
    fun prioritize(selection:org.json.JSONObject,query:String,cards:List<Candidate>):Boolean {
        if (selection.optString("origin")!="selected" || selection.optBoolean("needsEvidence")) return false
        val key=query.keyText()
        if (key.length<8 || key.count(Char::isLetter)<5 || key.take(3).none { it in '一'..'龥' }) return false
        val prefix=key.take(8)
        val source=listOf("name","item").map { selection.optString(it).keyText() }
        if (source.none { key.take(3) in it } || source.none { prefix.drop(3) in it }) return false
        return cards.any { c ->
            val item=c.listing
            val title=item.title.keyText()
            !c.placeholder && item.shop.isNotBlank() && key.take(3) in item.shop.keyText() &&
                prefix in title && !accessory.containsMatchIn(title) &&
                CandidateBinding.modelHints(query).all { it in CandidateBinding.modelHints(title) } &&
                PickerEvidence.codes(query).all { it in PickerEvidence.codes(title) }
        }
    }
    private val accessory=Regex("适用|兼容|替换|配件|保护套|手机壳|贴膜|鞋带|鞋垫")

    fun collapsed(cells:List<Cell>,width:Int,height:Int):Boolean {
        val top=cells.filter { it.y in 1..height/8 }
        val names=if (top.any { it.label=="上新" }) listOf("全部","天猫","店铺","上新")
            else listOf("全部","天猫","店铺")
        val tabs=names.map { name ->
            top.singleOrNull { (it.label==name || name=="全部" && it.label=="已选中，全部") &&
                it.rect.width>0 } ?: return false
        }
        return tabs.indices.all { tabs[it].x in it*width/tabs.size until (it+1)*width/tabs.size } &&
            tabs.maxOf { it.y }-tabs.minOf { it.y }<=height/35 &&
            tabs.drop(1).none { it.selected || it.checked==true } &&
            top.none { it.label.startsWith("已选中，") && it.label!="已选中，全部" }
    }

    // The sticky controls can resize or detach the scroll source within the
    // callback. Match only one viewport, with the same horizontal track.
    fun sameList(list:Box,reported:Box?,dy:Int):Boolean {
        if (list.width<=0 || list.height<=0 || dy==0 || kotlin.math.abs(dy.toLong())>list.height) return false
        if (reported==null) return true
        return kotlin.math.abs(reported.left-list.left)<=list.width/12 &&
            kotlin.math.abs(reported.right-list.right)<=list.width/12 &&
            kotlin.math.abs(reported.bottom-list.bottom)<=list.height/8 &&
            kotlin.math.abs(reported.top-list.top)<=list.height/3
    }
}
