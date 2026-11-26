package com.dealpilot.mobile

import org.json.JSONArray
import java.text.Normalizer

/** A cart footer details link is read-only. Its adjacent checkout CTA is only an exclusion anchor. */
internal object CartOfferEntry {
    data class Proof(val button: VisualSkuAdd, val checkout: List<Int>)
    private fun text(value: String) = Normalizer.normalize(value, Normalizer.Form.NFKC)
        .replace(Regex("\\s+"), "").trimStart('|', '丨', '¦')
    private val checkout = Regex("[^\\d()¥￥]{0,16}结算(?:\\((?:(\\d{1,4})(?:件)?)?\\))?")
    private val notControl = Regex("无法|不能|不支持|取消|失败|请勿|无需|退款|说明|规则")
    private val protected = Regex("验证码|安全验证|提交订单|确认订单|核对订单|收银台|支付密码|请先登录|密码登录|手机号登录|滑动验证|拖动滑块|访问受限|账号异常")
    private val details = Regex("(?:(?:共[减減]|已[减減]|已优惠)[¥￥]?\\d+(?:\\.\\d+)?(?:元)?[|丨1]?)?(查看明细|优惠明细)[へ^⌃∧>›]?")
    private val jdDetails = Regex("共[减減][¥￥]?\\d{1,8}(?:\\.\\d{1,2})?(?:元)?[|丨1]?(明细)[へ^⌃∧>›人]?")

    fun find(rows: JSONArray, width: Int, height: Int, packageName: String = ""): Proof? {
        if (width <= 0 || height <= 0) return null
        val entries = (0 until rows.length()).mapNotNull { i ->
            val row = rows.optJSONObject(i) ?: return@mapNotNull null
            val b = row.optJSONArray("bounds") ?: return@mapNotNull null
            if (b.length()!=4 || (0..3).any { b.opt(it) !is Int }) return@mapNotNull null
            val box = (0..3).map { b.getInt(it) }
            if (box[0]<0 || box[1]<0 || box[2]>width || box[3]>height || box[2]<=box[0] || box[3]<=box[1]) return@mapNotNull null
            text(row.optString("text")) to box
        }
        if (entries.any { protected.containsMatchIn(it.first) }) return null
        val heading = entries.any { (name, b) -> b[1]<height*.2 && b[0]<width*.65 &&
            Regex("[^\\u4e00-\\u9fffA-Za-z0-9]*(?:我的)?购物车(?:\\(\\d+\\))?").matches(name) }
        val total = entries.any { (name,b) -> b[1]>=height*.73 && Regex("^(?:合计|台计|总计)[:：]?[¥￥]?\\d").containsMatchIn(name.trimStart('|','丨','¦')) }
        val checkoutRow = entries.filter { (name,b) -> b[1]>=height*.73 && checkout.matches(name) && !notControl.containsMatchIn(name) }
            .singleOrNull() ?: return null
        val check = checkoutRow.second
        if (check[0]<width*.55 || check[3]>height*.985) return null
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
            entries.filter { (name,b) -> Regex("[¥￥*]?(?:\\d{1,8}\\.\\d{2}|\\d{3,10})").matches(name) &&
                b[1]>=height*.85 && b[3]<=height*.985 && b[0]>=width*.3 && b[2]<=check[0]-width*.04 &&
                b[3]-b[1]<=height*.045 && kotlin.math.abs((b[1]+b[3]-check[1]-check[3])/2.0)<=height*.065 }
                .singleOrNull()?.second
        } else null
        if ((!heading || !total) && jdTotal==null) return null
        return entries.mapNotNull { (name,b) ->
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
        }.singleOrNull()
    }
}
