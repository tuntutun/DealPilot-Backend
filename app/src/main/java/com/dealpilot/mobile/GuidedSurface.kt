package com.dealpilot.mobile

import org.json.JSONObject

internal object GuidedSurface {
    private val offerChevron = Regex("^[^\\u4e00-\\u9fffA-Za-z0-9]*(?:查看优惠|优惠详情|优惠明细|价格明细|优惠管理|查看优惠明细)(?:[,，、\\s]*按钮)?$")
    fun namedOfferChevron(label: CharSequence?) = label != null && offerChevron.matches(label.toString().trim())
    private val sensitive = Regex("验证码|密码登录|手机号登录|安全验证|滑动验证|拖动滑块|操作.{0,4}频繁|访问受限|账号异常|提交订单|确认订单|收银台|支付密码")
    private fun words(state: JSONObject): List<String> {
        val nodes = state.optJSONArray("targets") ?: return emptyList()
        return (0 until nodes.length()).map { nodes.getJSONObject(it).optString("text") }.filter { it.isNotBlank() }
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
        val labels = words(state)
        return labels.any { "全选" in it } && labels.any { "结算" in it } && labels.none(sensitive::containsMatchIn)
    }
    fun cartKey(state: JSONObject): String {
        val evidence = words(state).filter { it.contains("选中") || it.contains("数量") || it.contains("合计") ||
            it.contains("结算") || it.contains("还差") || it.startsWith("¥") || it.startsWith("￥") }
        return java.security.MessageDigest.getInstance("SHA-256").digest(evidence.joinToString("\n").toByteArray())
            .joinToString("") { "%02x".format(it) }
    }
    fun canCapture(state: JSONObject): Boolean {
        val labels = words(state)
        if (!state.optBoolean("screenReady") || labels.any(sensitive::containsMatchIn)) return false
        val windows = state.optJSONArray("windows")
        if (windows != null) {
            val layers = (0 until windows.length()).map { windows.getJSONObject(it) }
            val layer = layers.singleOrNull { it.optInt("id")==state.optInt("windowId") }?.optInt("layer") ?: return false
            val size = state.optLong("width")*state.optLong("height")
            if (layers.any { window ->
                val rect = window.optJSONObject("bounds")
                val area = if (rect==null) 0L else (rect.optLong("right")-rect.optLong("left"))*(rect.optLong("bottom")-rect.optLong("top"))
                window.optInt("layer")>layer && area>size/6 && (window.optInt("type")!=1 || window.optString("package")!=state.optString("packageName"))
            }) return false
        }
        val receipt = Regex("^(?:商品|宝贝)?(?:已成功加入购物车|已加入购物车|加入购物车成功|已成功加购|加购成功)[！!。]?$")
        val sku = labels.any { it.startsWith("已选：") || it.startsWith("规格：") || it.startsWith("型号：") } &&
            labels.any { it in setOf("确定", "确认规格", "完成选择") }
        val offers = labels.any { it.trim() in setOf("优惠", "领券中心", "可用优惠") } &&
            labels.any { it.trim() in setOf("关闭", "收起", "关闭优惠", "关闭弹窗", "关闭面板") }
        return isCart(state) || sku || offers || labels.any { receipt.matches(it.trim()) || it.contains("加入购物车") || it.contains("优惠明细") || it.contains("优惠详情") ||
            it.contains("优惠管理") || it.contains("价格明细") || it.contains("可用优惠") }
    }
    fun permits(kind: String, intent: String, current: JSONObject, expected: JSONObject, app: String, shop: Boolean,
                otherSupportedShop: Boolean = false, boundSearchTarget: Boolean = false): Boolean {
        if (!current.optBoolean("screenReady") || current.optBoolean("protectedShop") || protectedShop(current)) return false
        if (kind in setOf("open_app", "open_link")) return shop || otherSupportedShop || current.optString("packageName") == app
        if (!shop) return false
        if (!sameContent(expected, current)) {
            if (!boundSearchTarget || intent !in setOf("OPEN_SEARCH", "TYPE_SEARCH", "SUBMIT_SEARCH")) return false
            val previous = searchHeader(expected)
            if (previous.isEmpty() || previous != searchHeader(current)) return false
        }
        return (kind == "type_text" && intent == "TYPE_SEARCH") ||
            (kind == "tap" && intent in setOf("OPEN_SEARCH", "SUBMIT_SEARCH", "OPEN_DISCOUNT_PANEL", "OPEN_CART"))
    }
}
