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
    private val shopBadge=Regex("""^(?:超级店|本周上新|逛过的店|店铺粉丝[\d.]+万?)""")
    private val recommendations=setOf("猜你喜欢","看了又看","为你推荐","商品推荐")

    private fun normalize(s:String)=suffix.replace(Normalizer.normalize(s,Normalizer.Form.NFKC).lowercase()) {
        it.groupValues[1]+"-"+it.groupValues[2]
    }
    private fun models(s:String)=token.findAll(s).map { it.value }.filter {
        it.first() in 'a'..'z' && it.count(Char::isDigit)>=3
    }.toSet()

    fun matches(wanted:Listing,p:ComparePage):Boolean {
        if (!p.detail || p.isCartSurface() || p.blocked || p.protected || p.resultsHeader ||
            !p.state.optBoolean("screenReady") || p.state.optBoolean("truncated") ||
            !p.sheet && ComparePopup.modal(p)) return false
        val end=p.cells.filter { it.label in recommendations }.minOfOrNull { it.y } ?: p.height
        val words=p.cells.filter { it.y<end && it.y<p.height*.90 && it.label.length in 1..160 }
            .map { it.label }
        val shops=words.filter { ComparePage.shopName.matches(it) }.map { it.storeKey() }.distinct()
        val shop=wanted.shop.replaceFirst(shopBadge,"").storeKey()
        val sameShop=shop.isNotBlank() && shops.singleOrNull()==shop
        if (shops.size>1 || shops.isNotEmpty() && shop.isNotBlank() && !sameShop) return false

        val title=normalize(wanted.title)
        val codes=models(title)
        if (title.keyText().length<5 || codes.size>1) return false
        val lines=words.filterNot { ComparePage.shopName.matches(it) }.map(::normalize)
        // A conflicting suffix, a longer code or a recommended alternative
        // cannot establish continuity even if one text contains the title.
        if (codes.isNotEmpty() && lines.flatMap(::models).toSet()!=codes) return false
        return lines.any { line ->
            if (edition.findAll(title).map { it.value }.toSet()!=edition.findAll(line).map { it.value }.toSet() ||
                accessory.containsMatchIn(line)!=accessory.containsMatchIn(title)) return@any false
            if (line.keyText()==title.keyText() && (p.sheet || sameShop)) return@any true
            val code=codes.singleOrNull() ?: return@any false
            if (code !in models(line)) return@any false
            // Several sellers can offer an identical model. With the store
            // obscured, also require a distinctive part of the product name.
            val name=title.replace(code,"").keyText()
            val text=line.replace(code,"").keyText()
            sameShop || code.length>=6 && name.windowed(5).any { text.contains(it) }
        }
    }
}
