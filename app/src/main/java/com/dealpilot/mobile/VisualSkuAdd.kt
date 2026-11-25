package com.dealpilot.mobile

import org.json.JSONArray
import org.json.JSONObject

/** An image-bound Add button for shopping sheets whose accessibility tree is empty. */
internal data class VisualSkuAdd(val label: String, val left: Int, val top: Int, val right: Int, val bottom: Int, val operation: String = "add") {
    val x get() = (left + right) / 2
    val y get() = (top + bottom) / 2
    fun json() = JSONObject().put("targetRef", "visual:selected-add").put("visual", true).put("text", label).put("operation", operation)
        .put("bounds", JSONArray(listOf(left, top, right, bottom)))
    companion object {
        private val protected = Regex("验证码|密码登录|手机号登录|安全验证|滑动验证|拖动滑块|操作.{0,4}频繁|访问受限|账号异常|提交订单|确认订单|核对订单|收银台|支付密码")
        private val headings = Regex("^(?:更多版本|机身颜色|颜色分类|存储容量|机身内存|购买数量|商品规格|选择规格|选择颜色|颜色|外观|尺码|尺寸|型号|版本|套餐)(?:[（(]\\d+[)）])?$")
        private fun label(row: JSONObject) = row.optString("text").replace(Regex("\\s+"), "")
        // OCR adds stray brackets and digits around sheet headings and misreads a
        // glyph ("存储客量"). A heading is a short CJK caption starting with a known word.
        private val headingWords = listOf("更多版本","机身颜色","颜色分类","存储容量","存储","机身内存","购买数量","商品规格",
            "选择规格","选择颜色","颜色","外观","尺码","尺寸","型号","版本","套餐")
        private fun heading(text: String): Boolean {
            if (headings.matches(text)) return true
            val core = text.replace(Regex("[^\\u4e00-\\u9fff]"), "")
            return headingWords.any { core.startsWith(it) && core.length <= it.length + 2 }
        }
        fun find(rows: JSONArray, width: Int, height: Int, openedForAdd: Boolean = false, openedForPurchase: Boolean = false): VisualSkuAdd? {
            if (width <= 0 || height <= 0) return null
            val entries = (0 until rows.length()).map { rows.getJSONObject(it) }
            if (entries.any { protected.containsMatchIn(label(it)) }) return null
            val sheet = entries.any { heading(label(it)) }
            val footer = entries.filter { (it.optJSONArray("bounds")?.optInt(1) ?: 0) > height*.85 }.map(::label)
            val detail = listOf("店铺", "客服", "购物车", "收藏").count { word -> footer.any { word in it } } >= 2
            if (!sheet && !detail) return null
            return entries.mapNotNull { row ->
                // The caption is normalized once, so the Python request and a
                // re-read before the tap compare the same text ("|加入购物车").
                val name = GuidedSurface.navigationLabel(label(row))
                val b = row.optJSONArray("bounds") ?: return@mapNotNull null
                val confirm = name in SelectedSkuCart.confirmLabels
                if ((!SelectedSkuCart.isAdd(name) && !(confirm && sheet && !detail && !openedForPurchase)) || b.length() != 4)
                    return@mapNotNull null
                if (confirm && footer.any { Regex("立即购买|领券购买|领取补贴购买|去结算|支付|下单").containsMatchIn(it) }) return@mapNotNull null
                val l=b.optInt(0); val t=b.optInt(1); val r=b.optInt(2); val d=b.optInt(3)
                if (l < 0 || r > width || l >= r || t < height*.75 || d > height*.985 || d <= t ||
                    d-t > height*.08 || r-l < width*(if (confirm) .045 else .12)) return@mapNotNull null
                VisualSkuAdd(name,l,t,r,d,if (confirm) { if (openedForAdd) "add" else "confirm" } else if (detail) "entry" else "add")
            }.distinct().singleOrNull()
        }
        fun contentTop(rows: JSONArray, width: Int, height: Int): Int {
            val closes=(0 until rows.length()).map { rows.getJSONObject(it) }.filter { label(it) in setOf("X","x","×","✕","关闭") }
                .mapNotNull { it.optJSONArray("bounds")?.takeIf { b -> b.optInt(0)>width*.7 && b.optInt(1) in (height*.12).toInt()..(height*.65).toInt() } }
            return closes.singleOrNull()?.optInt(1)?.minus((height*.02).toInt()) ?: (height*.10).toInt()
        }
        fun contentKey(rows: JSONArray, height: Int): List<String> {
            val timer = Regex("\\d{1,2}[:：]\\d{2}[:：]\\d{2}")
            val entries = (0 until rows.length()).map { rows.getJSONObject(it) }
            val closes = entries.filter { label(it) in setOf("X","x","×","✕","关闭") }.mapNotNull {
                it.optJSONArray("bounds")?.takeIf { b -> b.optInt(0)>height*.3 && b.optInt(1) in (height*.12).toInt()..(height*.65).toInt() }
            }
            val top = closes.singleOrNull()?.optInt(1)?.minus((height*.04).toInt()) ?: (height*.10).toInt()
            return entries.filter { (it.optJSONArray("bounds")?.optInt(1) ?: 0) > top }
                .map { label(it).replace(timer,"<timer>") }
        }
    }
}

internal data class VisualSkuFrame(val task: String, val ref: String, val pkg: String, val window: Int,
                                   val button: VisualSkuAdd, val content: List<String>, val contentTop: Int = 0) {
    fun matches(taskId: String, request: JSONObject, state: JSONObject): Boolean {
        val args = request.optJSONObject("args") ?: return false
        val handoff = args.optString("selected_sku_handoff")
        return task == taskId && ref == args.optString("selected_sku_frame") &&
            Regex("[a-f0-9]{32}").matches(handoff) && args.optBoolean("selected_sku_authorized") &&
            args.optBoolean("selected_sku_visual") && args.optString("target_id") == "visual:selected-add" &&
            args.optString("target_text") == button.label && args.optInt("x",-1) == button.x && args.optInt("y",-1) == button.y &&
            pkg == state.optString("packageName") && window == state.optInt("windowId",-1) &&
            SelectedSkuCart.requestMatches(request.optString("request_id"),task,handoff)
    }
}
