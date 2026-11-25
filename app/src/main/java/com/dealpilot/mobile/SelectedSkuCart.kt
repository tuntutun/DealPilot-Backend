package com.dealpilot.mobile

import org.json.JSONObject

/** Bind the add control to the saved user selection; parsed SKU facts are optional until cart review. */
internal data class SelectedSku(val targetRef: String, val spec: String?, val quantity: Int?, val operation: String = "add") {
    fun json() = JSONObject().put("targetRef", targetRef).put("spec", spec).put("quantity", quantity).put("operation", operation)
    companion object {
        fun from(state: JSONObject?) = state?.optJSONObject("selectedSkuAdd")?.let {
            SelectedSku(it.optString("targetRef"), it.optString("spec").takeIf { value -> value.isNotBlank() }, it.optInt("quantity").takeIf { value -> value > 0 }, it.optString("operation", "add"))
        }
    }
}

internal object SelectedSkuCart {
    const val intent = "ADD_SELECTED_SKU"
    fun requestMatches(id: String, task: String, handoff: String) =
        listOf("SOURCE", "TARGET").any { side ->
            val base = "$task:$side:$intent:$handoff"
            val retry=id.substringAfterLast(":retry:","")
            val identity=if(Regex("[a-f0-9]{32}").matches(retry)) id.substringBeforeLast(":retry:") else id
            identity == base || (1..3).any { identity == "$base:$it" } ||
                (1..4).any { step -> (1..3).any { attempt -> identity == "$base:step$step:$attempt" } }
        }
    private val addLabels = setOf("加入购物车", "添加到购物车", "确认加入购物车", "确定加入购物车")
    val confirmLabels = setOf("确定", "确认", "确认规格", "选好了", "完成选择")
    private val modeHeadings = addLabels + setOf("加购商品", "选择加购规格")
    private val skuHeading = Regex("^(?:更多版本|机身颜色|颜色分类|存储容量|机身内存|购买数量|商品规格|选择规格|选择颜色|颜色|外观|尺码|鞋码|尺寸|型号|版本|套餐)(?:[（(]\\d+[)）])?$")
    fun isSkuHeading(text: CharSequence?) = skuHeading.matches(GuidedSurface.navigationLabel(text).replace(Regex("\\s+"), ""))
    private val addButtonId = Regex("(?:sku_)?(?:confirm_add_(?:to_)?cart|add_(?:to_)?cart_(?:confirm|button|btn))", RegexOption.IGNORE_CASE)
    private val summary = Regex("^(?:已选择?|当前已选)(?:规格)?[：:\\s]*(.{1,120})$")
    private val optionId = Regex("(?:sku|spec|prop).*(?:item|option|value)|(?:item|option).*(?:sku|spec|prop)", RegexOption.IGNORE_CASE)
    private val undecided = Regex("请选择|请先选择|尚未选择|未选|缺货|无货|已售罄|补货|到货通知")
    private val quantity = Regex("^(?:购买数量|商品数量|数量)\\s*[：:]?\\s*(\\d{1,4})\\s*件?$")
    private val quantityCaption = setOf("数量", "购买数量", "商品数量")
    private val quantityValue = Regex("^(\\d{1,4})\\s*件?$")
    private val amountOnly = Regex("^(?:[×xX]\\s*\\d+|\\d+\\s*(?:件|个|款))$")
    private val quantityId = Regex("(?:^|_)(?:qty|quantity|count|amount|num)(?:ber)?(?:_?(?:input|edit|value|text))?$", RegexOption.IGNORE_CASE)
    private val purchase = Regex("购买|下单|结算|支付|付款|领券|领取|收下|换购|订阅|开通")
    val receipt = Regex("^(?:商品|宝贝)?(?:已成功加入购物车|成功加入购物车|已加入购物车|加入购物车成功|已成功加购|加购成功)[！!。]?$")

    private fun caption(node: JSONObject) = GuidedSurface.navigationLabel(node.optString("text"))
    fun isAdd(text: CharSequence?) = GuidedSurface.navigationLabel(text) in addLabels
    private fun id(node: JSONObject) = node.optString("resourceId").substringAfterLast('/')
    private fun cy(node: JSONObject): Int {
        val r = node.optJSONObject("bounds") ?: return -1
        return (r.optInt("top") + r.optInt("bottom")) / 2
    }

    fun find(state: JSONObject): SelectedSku? {
        if (!state.optBoolean("screenReady") || state.optBoolean("protectedShop") || state.optBoolean("truncated") ||
            state.has("cartPageEvidence") || GuidedSurface.protectedShop(state)) return null
        val targets = state.optJSONArray("targets") ?: return null
        val nodes = (0 until targets.length()).map { targets.getJSONObject(it) }
        val height = state.optInt("height")
        if (height <= 0 || nodes.none { caption(it) in addLabels || caption(it) in confirmLabels }) return null
        val options = nodes.map(::caption)
        if (options.any { receipt.matches(it) || it in setOf("确认订单", "收银台", "立即支付", "核对订单", "登录") }) return null
        val specs = options.filter { it.trimEnd('：', ':', ' ') !in setOf("已选", "已选择", "当前已选") }
            .mapNotNull { summary.matchEntire(it)?.groupValues?.get(1)?.trim() }.distinct()
        val selected = nodes.filter { (it.optBoolean("selected") || it.optBoolean("checked")) &&
            (optionId.containsMatchIn(id(it)) || cy(it) in (height * .2).toInt()..(height * .85).toInt() &&
             caption(it).length in 2..60 && caption(it) !in setOf("单品购买", "以旧换新", "详情", "评价", "推荐")) }
            .map(::caption).filter { it.isNotEmpty() && !purchase.containsMatchIn(it) && !undecided.containsMatchIn(it) }.distinct()
        var spec = specs.singleOrNull()?.takeUnless { undecided.containsMatchIn(it) || amountOnly.matches(it) }
            ?: selected.joinToString("、").ifEmpty { null }
        val normalize = { s: String -> s.lowercase().filter(Char::isLetterOrDigit) }
        if (spec != null && specs.isNotEmpty() && selected.any { normalize(it).isNotEmpty() && normalize(it) !in normalize(spec.orEmpty()) }) spec = null
        val units = selectedQuantity(nodes, height)
        // The detail toolbar links to the selector. It is never the selector's submit control.
        val footer = nodes.filter { cy(it) > height * .8 }.map(::caption)
        val detail = footer.count { it in setOf("客服", "购物车", "店铺", "收藏") } >= 2
        val buttons = nodes.filter { it.optBoolean("clickable") && it.optBoolean("enabled") && !it.optBoolean("editable") &&
            cy(it) > height * .75 && it.optJSONObject("bounds")?.let { r ->
                r.optInt("bottom") - r.optInt("top") <= height * .16 &&
                    r.optInt("right") - r.optInt("left") >= state.optInt("width") * .25
            } == true }
        val byRef = nodes.associateBy { it.optString("ref") }
        val modeHeading = nodes.any { n ->
            !n.optBoolean("clickable") && cy(n) in 0..(height * .68).toInt() && caption(n) in modeHeadings &&
                generateSequence(byRef[n.optString("parentRef")]) { byRef[it.optString("parentRef")] }
                    .take(40).none { it.optBoolean("clickable") }
        }
        val sheet = options.any(::isSkuHeading)
        val controls = buttons.filter { n ->
            val name = caption(n)
            name in addLabels || (name in confirmLabels && !state.optBoolean("skuOpenedForPurchase") && (modeHeading || state.optBoolean("skuOpenedForAdd") || addButtonId.matches(id(n)) || sheet) &&
                buttons.none { it !== n && purchase.containsMatchIn(caption(it)) })
        }
        val button = controls.singleOrNull() ?: return null
        val ref = button.optString("ref").ifBlank { return null }
        val operation = if (isAdd(caption(button))) { if (detail) "entry" else "add" }
            else if (modeHeading || state.optBoolean("skuOpenedForAdd") || addButtonId.matches(id(button))) "add" else "confirm"
        return SelectedSku(ref, spec, units, operation)
    }

    private fun selectedQuantity(nodes: List<JSONObject>, height: Int): Int? {
        val quantities = nodes.mapNotNull { quantity.matchEntire(caption(it))?.groupValues?.get(1)?.toIntOrNull() }.toMutableSet()
        val labels = nodes.filter { caption(it).trimEnd('：', ':') in quantityCaption }
        for (node in nodes) {
            val number = quantityValue.matchEntire(caption(node))?.groupValues?.get(1)?.toIntOrNull() ?: continue
            if (labels.any { kotlin.math.abs(cy(it) - cy(node)) <= height * .03 } ||
                quantityId.containsMatchIn(id(node)) && (node.optBoolean("editable") || labels.isNotEmpty()))
                quantities.add(number)
        }
        return quantities.singleOrNull()?.takeIf { it > 0 }
    }
}

/** A real pre-click capture is required even when the caller supplies a valid-looking request ID. */
internal data class SkuFrame(val task: String, val ref: String, val pkg: String, val window: Int, val choice: SelectedSku) {
    fun matches(taskId: String, request: JSONObject, selection: SelectedSku, current: JSONObject): Boolean {
        val args = request.optJSONObject("args") ?: return false
        val handoff = args.optString("selected_sku_handoff")
        if (handoff.length != 32 || !handoff.all { it in 'a'..'f' || it in '0'..'9' }) return false
        val id = request.optString("request_id")
        return task == taskId && ref == args.optString("selected_sku_frame") && choice == selection &&
            pkg == current.optString("packageName") && window == current.optInt("windowId", -1) &&
            args.opt("selected_sku_authorized") == true && SelectedSkuCart.requestMatches(id,task,handoff)
    }
}

internal data class SkuClick(val task: String, val handoff: String, val pkg: String, val sequence: Long, val atMs: Long) {
    fun active(taskId: String?, packageName: String?, nowMs: Long) =
        taskId == task && packageName == pkg && nowMs - atMs in 0..5_000

    fun receipt(taskId: String?, packageName: String?, nowMs: Long, log: TransientTextLog): JSONObject? {
        if (!active(taskId, packageName, nowMs)) return null
        val entry = log.addReceiptAfter(sequence, pkg, nowMs) ?: return null
        return JSONObject().put("handoff", handoff).put("text", entry.text).put("sequence", entry.seq).put("source", entry.source)
    }
}

/** A generic SKU confirmation is add-only only after an observed Add-to-cart entry. */
internal class SkuAddMode {
    private var pkg: String? = null
    private var at = 0L
    private var purchase = false
    fun clicked(packageName: String, labels: List<String>, now: Long) {
        if (labels.any { Regex("立即购买|领券购买|去购买|下单|结算|支付|以旧换新").containsMatchIn(it) }) { pkg = packageName; at = now; purchase = true }
        else if (labels.any { SelectedSkuCart.isAdd(it) }) { pkg = packageName; at = now; purchase = false }
        else if (labels.any { it in setOf("确定", "确认", "关闭", "返回") }) clear()
    }
    fun active(packageName: String?, now: Long) = !purchase && pkg == packageName && now - at in 0..600_000
    fun purchasing(packageName: String?, now: Long) = purchase && pkg == packageName && now - at in 0..600_000
    fun clear() { pkg = null; at = 0; purchase = false }
}
