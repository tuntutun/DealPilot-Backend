package com.dealpilot.mobile

import org.json.JSONArray
import org.json.JSONObject
import java.text.Normalizer
import kotlin.math.ceil
import kotlin.math.floor

/** A cart footer details link is read-only. Its adjacent checkout CTA is only an exclusion anchor. */
internal object CartOfferEntry {
    data class Proof(val button: VisualSkuAdd, val checkout: List<Int>)
    data class Finding(val proof: Proof?, val reason: String)
    data class Crop(val bounds: List<Int>, val checkout: List<Int>, val scale: Int = 2)
    data class CropDecision(val crop: Crop?, val reason: String)
    private data class Row(val raw: JSONObject, val name: String, val box: List<Int>)
    private fun text(value: String) = Normalizer.normalize(value, Normalizer.Form.NFKC)
        .replace(Regex("\\s+"), "").trimStart('|', '丨', '¦')
    private val checkout = Regex("[^\\d()¥￥]{0,16}结算(?:\\((?:(\\d{1,4})(?:件)?)?\\))?")
    private val notControl = Regex("无法|不能|不支持|取消|失败|请勿|无需|退款|说明|规则")
    private val protected = Regex("验证码|安全验证|提交订单|确认订单|核对订单|收银台|支付密码|请先登录|密码登录|手机号登录|滑动验证|拖动滑块|访问受限|账号异常")
    private val details = Regex("(?:(?:共[减減]|已[减減]|已优惠)[¥￥]?\\d+(?:\\.\\d+)?(?:元)?[|丨1]?)?(查看明细|优惠明细)[へ^⌃∧>›入一]?")
    private val jdDetails = Regex("共[减減滅]{1,2}[¥￥]?\\d{1,8}(?:\\.\\d{1,2})?(?:元)?[|丨1]?(明细)[へ^⌃∧>›人入一]?")
    // Navigation landmark only: these OCR shapes never verify a quoted amount.
    private val jdAmount = Regex("[¥￥*yYvVxX]?(?:\\d{1,8}\\.[\\dOo]{2}|\\d{3,10})")

    private fun rows(rows: JSONArray, width: Int, height: Int): List<Row> =
        (0 until rows.length()).mapNotNull { i ->
            val row = rows.optJSONObject(i) ?: return@mapNotNull null
            val b = row.optJSONArray("bounds") ?: return@mapNotNull null
            if (b.length()!=4 || (0..3).any { b.opt(it) !is Int }) return@mapNotNull null
            val box = (0..3).map { b.getInt(it) }
            if (box[0]<0 || box[1]<0 || box[2]>width || box[3]>height || box[2]<=box[0] || box[3]<=box[1]) return@mapNotNull null
            Row(row, text(row.optString("text")), box)
        }

    /** Only the independently read counted checkout bounds may license a crop. */
    fun footerCrop(records: JSONArray, width: Int, height: Int, packageName: String): CropDecision {
        fun no(reason: String) = CropDecision(null, reason)
        if (packageName !in setOf("com.jingdong.app.mall", "com.taobao.taobao", "com.tmall.wireless")) return no("unsupported_package")
        if (width <= 0 || height <= 0) return no("invalid_size")
        if ((0 until records.length()).any { protected.containsMatchIn(text(records.optJSONObject(it)?.optString("text").orEmpty())) })
            return no("protected_text")
        val candidates = rows(records, width, height).filter { row ->
            row.box[1] >= height*.73 && checkout.matches(row.name) && !notControl.containsMatchIn(row.name)
        }
        if (candidates.size != 1) return no("checkout_not_unique")
        val row = candidates.single(); val box = row.box
        if ((checkout.matchEntire(row.name)?.groupValues?.get(1)?.toIntOrNull() ?: 0) <= 0) return no("checkout_not_counted")
        if (box[0] < width*.55 || box[3] > height*.985) return no("checkout_geometry")
        val bounds = listOf(0, floor(height*.85).toInt(), box[0]-ceil(width*.04).toInt(),
            minOf(floor(height*.985).toInt(), box[3]+ceil(height*.04).toInt()))
        if (bounds[2] <= 0 || bounds[2] > width || bounds[1] < 0 || bounds[3] > height || bounds[3] <= bounds[1])
            return no("crop_geometry")
        return CropDecision(Crop(bounds, box), "bounded_footer")
    }

    private fun amount(name: String) = jdAmount.matches(name) || Regex("[¥￥*]?[\\d.,]+").matches(name) ||
        Regex("^(?:合计|台计|总计)[:：]?[¥￥]?").containsMatchIn(name)
    private fun inside(box: List<Int>, bounds: List<Int>) = box[0] >= bounds[0] && box[1] >= bounds[1] &&
        box[2] <= bounds[2] && box[3] <= bounds[3]

    /** Map crop-local OCR back to the original image; never replace amount evidence. */
    fun mergeFooter(original: JSONArray, refined: JSONArray, crop: Crop, width: Int, height: Int): JSONArray {
        val bound = crop.bounds
        val valid = rows(original, width, height).associateBy { it.raw }
        val kept = (0 until original.length()).mapNotNull { original.optJSONObject(it) }.filter { raw ->
            val row = valid[raw]
            row == null || !inside(row.box, bound) || amount(row.name) || checkout.matches(row.name)
        }
        val mapped = rows(refined, (bound[2]-bound[0])*crop.scale, (bound[3]-bound[1])*crop.scale).mapNotNull { row ->
            // A clearer decimal is still not permission to rewrite a quote.
            if (amount(row.name) || checkout.matches(row.name)) return@mapNotNull null
            val b = row.box
            val mappedBox = listOf(bound[0]+b[0]/crop.scale, bound[1]+b[1]/crop.scale,
                bound[0]+(b[2]+crop.scale-1)/crop.scale, bound[1]+(b[3]+crop.scale-1)/crop.scale)
            if (!inside(mappedBox, bound)) return@mapNotNull null
            JSONObject(row.raw.toString()).put("bounds", JSONArray(mappedBox))
        }
        // Preserve duplicate source anchors: deduplication could turn ambiguous
        // original amounts or crop controls into an apparently unique proof.
        return JSONArray(kept + mapped)
    }

    fun find(rows: JSONArray, width: Int, height: Int, packageName: String = ""): Proof? =
        inspect(rows, width, height, packageName).proof

    fun inspect(records: JSONArray, width: Int, height: Int, packageName: String = ""): Finding {
        fun no(reason: String) = Finding(null, reason)
        if (width <= 0 || height <= 0) return no("invalid_size")
        val entries = rows(records, width, height).map { it.name to it.box }
        if (entries.any { protected.containsMatchIn(it.first) }) return no("protected_text")
        val heading = entries.any { (name, b) -> b[1]<height*.2 && b[0]<width*.65 &&
            Regex("[^\\u4e00-\\u9fffA-Za-z0-9]*(?:我的)?购物车(?:\\(\\d+\\))?").matches(name) }
        val total = entries.any { (name,b) -> b[1]>=height*.73 && Regex("^(?:合计|台计|总计)[:：]?[¥￥]?\\d").containsMatchIn(name.trimStart('|','丨','¦')) }
        val checkoutRow = entries.filter { (name,b) -> b[1]>=height*.73 && checkout.matches(name) && !notControl.containsMatchIn(name) }
            .singleOrNull() ?: return no("checkout_not_unique")
        val check = checkoutRow.second
        if (check[0]<width*.55 || check[3]>height*.985) return no("checkout_geometry")
        // JD merges the cart title with an address and omits the total label.
        // Only its independent header, selection control, counted checkout and
        // unique footer amount license the shorter two-character details link.
        val jdTotal = if (packageName == "com.jingdong.app.mall" &&
            (checkout.matchEntire(checkoutRow.first)?.groupValues?.get(1)?.toIntOrNull() ?: 0)>0 &&
            entries.count { (name,b) -> b[1]<height*.2 && b[0]<width*.65 &&
                Regex("^[^\\u4e00-\\u9fffA-Za-z0-9]*(?:我的)?购物车\\(\\d{1,4}\\)").containsMatchIn(name) } == 1 &&
            entries.any { (name,b) -> Regex("[O0〇○]?全选").matches(name) && b[1]>=height*.85 && b[2]<width*.4 &&
                kotlin.math.abs((b[1]+b[3]-check[1]-check[3])/2.0)<=height*.065 }) {
            // Numeric shape anchors read-only navigation; it never verifies the
            // amount. The host separately checks a decimal lost by image OCR.
            entries.filter { (name,b) -> jdAmount.matches(name) &&
                b[1]>=height*.85 && b[3]<=height*.985 && b[0]>=width*.3 && b[2]<=check[0]-width*.04 &&
                b[3]-b[1]<=height*.045 && kotlin.math.abs((b[1]+b[3]-check[1]-check[3])/2.0)<=height*.065 }
                .singleOrNull()?.second
        } else null
        if ((!heading || !total) && jdTotal==null) return no("cart_anchors_unconfirmed")
        val candidates = entries.mapNotNull { (name,b) ->
            val match = details.matchEntire(name) ?: jdTotal?.let { jdDetails.matchEntire(name) } ?: return@mapNotNull null
            val l=b[0];val t=b[1];val r=b[2];val d=b[3]
            if (t<height*.85 || d>height*.985 || r-l>width*.6 || d-t>height*.04 ||
                kotlin.math.abs((t+d-check[1]-check[3])/2.0)>height*.065) return@mapNotNull null
            val label=match.groups[1] ?: return@mapNotNull null
            val unit=(r-l).toDouble()/name.length
            val left=(l+unit*label.range.first).toInt();val right=(l+unit*(label.range.last+1)).toInt()
            val shortJd = label.value=="明细" && jdTotal!=null
            if (left<width*.15 || right>check[0]-width*.04 || right-left<width*(if(shortJd) .03 else .06)) return@mapNotNull null
            Proof(VisualSkuAdd(label.value,left,t,right,d,"offer_details"),check)
        }
        return candidates.singleOrNull()?.let { Finding(it, "entry_found") }
            ?: no(if (candidates.isEmpty()) "details_unconfirmed" else "details_not_unique")
    }
}
