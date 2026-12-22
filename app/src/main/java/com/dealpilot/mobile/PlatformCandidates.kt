package com.dealpilot.mobile

import org.json.JSONObject
import java.text.Normalizer

/** A result is only a lead. Reaching the end of a batch never confirms an SKU
 * or permits a cart change. Ranking and the platform's detail check still run. */
internal object PlatformCandidates {
    private val mediaAction=Regex(
        """(?:^|[\s，,、【｜|])(?:进入直播间|进直播间|观看直播|正在直播|直播中|去看直播|点击看直播|看直播|观看视频|播放视频|点击看视频|视频讲解)(?=$|[\s，,、】｜|:：·\d])""")
    private val mediaBadge=Regex("直播|直播间|看直播|视频|短视频|看视频|视频讲解|直播讲解|直播回放|视频播放")
    private val mediaId=Regex(
        """(?:^|_)(?:live_?(?:room|entry|card)|(?:short_?)?video_?(?:play|entry|card)|enter_?live)(?:_|$)""",
        RegexOption.IGNORE_CASE)

    private fun mediaLabel(site:Store,label:String):Boolean {
        if (mediaAction.containsMatchIn(label) || mediaBadge.matches(label)) return true
        return when (site) {
            Store.JD -> label=="京东直播" || label=="京东视频"
            Store.TB,Store.TM -> label=="淘宝直播" || label=="天猫直播" || label=="逛逛视频"
        }
    }

    // Test only the card's own subtree. A live tab elsewhere must not suppress
    // ordinary goods such as a camera whose title mentions recording video.
    fun media(site:Store,node:JSONObject,label:String):Boolean =
        mediaLabel(site,label) || mediaId.containsMatchIn(node.optString("resourceId").substringAfterLast('/'))

    private val token=Regex("""[a-z0-9]+(?:[._+-][a-z0-9]+)*""")
    private val nonModel=Regex("""(?:ram|rom|gb|mah|rmb|usd|eur)\d+""")
    private fun models(text:String)=token.findAll(text.lowercase()).map { it.value }
        .filter { it.first() in 'a'..'z' && it.count(Char::isDigit)>=3 && !nonModel.matches(it) }
        .toSet()
    private val accessory=Regex("适用|兼容|替换|配件|保护套|手机壳|贴膜|钢化膜|鞋带|鞋垫")
    private val variant=Regex("""(?<![a-z0-9])(?:pro|max|plus|ultra|lite|mini)(?![a-z0-9])""")
    private val dimension=Regex("""(?:EU|鞋码|尺码|欧码)?[2-5]\d(?:\.5)?码|EU[2-5]\d(?:\.5)?|(?:\d{1,2}(?:GB|G)?\+)?(?:64|128|256|512|1024|2048)(?:GB|G)""",RegexOption.IGNORE_CASE)

    private val shoeSize=Regex("""(?:eu|鞋码|尺码|欧码)?([2-5]\d(?:\.5)?)码?""")
    private val measuredSize=Regex(
        """(?<![a-z0-9.])(?:(?:eu|鞋码|尺码|欧码)\s*)?([2-5]\d(?:\.5)?)码?\s*[（(]\s*(\d{3})\s*(?:mm|毫米)\s*[)）]""")
    private const val COLORS="[红橙黄绿青蓝紫黑白灰粉棕金银褐]"
    private val color=Regex("${COLORS}+色?")

    private fun corroborates(title:String,code:String,selected:List<String>):Boolean {
        val raw=title.lowercase().replace(code," ")
        // Preserve the boundary in "43 (275mm)" before keyText joins the
        // numbers. Never infer a shoe size from the length or the model code.
        val measured=measuredSize.findAll(raw).map { it.groupValues.drop(1) }.distinct().toList()
        if (measured.size>1) return false
        val rest=raw.keyText()
        if (dimension.findAll(title).any { CompareResult.conflicts(selected,listOf(it.value)) }) return false
        return selected.all { spec ->
            val label=spec.keyText()
            val text=label.replace(code,"")
            val size=shoeSize.matchEntire(text)
            // A number in the model itself must not count as a shoe size.
            when {
                text.isEmpty() -> label==code
                size!=null && measured.isNotEmpty() -> size.groupValues[1]==measured.single().first()
                // A longer colour combination is not evidence for a shorter one.
                color.matches(text) -> Regex("(?<!$COLORS)$text(?!$COLORS)").containsMatchIn(rest)
                text.first().isDigit() || text.last().isDigit() ->
                    Regex("(?<![0-9.])"+Regex.escape(text)+"(?![0-9.])").containsMatchIn(rest)
                else -> rest.contains(text)
            }
        }
    }

    fun enough(site:Store,selection:JSONObject,cards:List<Listing>):Boolean {
        if (!selection.optBoolean("modelKnown") || selection.optBoolean("needsEvidence") ||
            selection.optString("origin")!="selected") return false
        val item=selection.optString("item")
        val code=models(item).singleOrNull() ?: return false
        val specs=selection.optJSONArray("specs") ?: return false
        val selected=(0 until specs.length()).map { specs.optString(it).trim() }
        if (selected.isEmpty() || selected.any { !ComparePage.safeText(it) }) return false
        val versions=variant.findAll(item.lowercase()).map { it.value }.toSet()
        return cards.any { card ->
            val title=card.title
            ComparePage.safeText(title) && !mediaLabel(site,title) && !accessory.containsMatchIn(title) &&
                models(title)==setOf(code) &&
                variant.findAll(title.lowercase()).map { it.value }.toSet()==versions &&
                corroborates(title,code,selected)
        }
    }

    // FloatingCompare's private trace caps event strings at 180 characters.
    // Sanitize before shortening and keep the envelope valid even after JSON escaping.
    private val space=Regex("""[\p{C}\p{Z}\s]+""")
    private val sensitive=Regex("""(?:\d[ .-]*){10}|微信|手机号|电子邮箱|www\.""",RegexOption.IGNORE_CASE)
    private fun field(raw:String):String {
        val value=Normalizer.normalize(raw,Normalizer.Form.NFKC).replace(space," ").trim()
        if (value.isEmpty()) return ""
        val compact=value.replace(" ","")
        return if (value.length<=120 && ComparePage.safeText(compact) && !sensitive.containsMatchIn(compact))
            value else "[已隐藏]"
    }
    private fun event(tag:String,meta:JSONObject,key:String,raw:String):String {
        val value=field(raw)
        var size=value.length
        while (true) {
            val text=if (size==value.length) value else value.take(size).trimEnd { it.isHighSurrogate() }+"…"
            val entry=tag+" "+meta.put(key,text)
            if (entry.length<=180 || size==0) return entry
            size=maxOf(size/2,size-(entry.length-180)-1)
        }
    }

    fun collected(site:Store,id:Int,screen:Int,listing:Listing):String {
        val shop=field(listing.shop).take(40).trimEnd { it.isHighSurrogate() }
        val meta=JSONObject().put("site",site.code).put("id",id).put("screen",screen)
            .put("shop",shop.takeIf { JSONObject.quote(it).length<=64 } ?: "[已隐藏]")
        return event("candidate_card",meta,"title",listing.title)
    }

    fun ranked(site:Store,id:Int,rank:Int,decision:JSONObject):String {
        val match=decision.optString("match").takeIf { it in setOf("same","near","skip") } ?: "unknown"
        val meta=JSONObject().put("site",site.code).put("id",id).put("rank",rank).put("match",match)
        if (decision.has("needsEvidence")) meta.put("needsEvidence",decision.optBoolean("needsEvidence"))
        return event("candidate_rank",meta,"reason",decision.opt("reason") as? String ?: "")
    }
}
