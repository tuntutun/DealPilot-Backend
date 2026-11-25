package com.dealpilot.mobile

object CommerceControlPolicy {
    private val salesProof = Regex("\\d+(?:\\.\\d+)?\\s*[万千亿]?\\s*\\+?\\s*人\\s*(?:已)?付款")
    private val unsafe = Regex("结算|提交订单|立即购买|去购买|支付|付款|加入购物车|加购|领取|领券|开心收下|开通|订阅|以旧换新|checkout|payment|buy now", RegexOption.IGNORE_CASE)

    /** Labels the PC kernel itself assigns to the close control of a verified popup. */
    private val dismissals = setOf("关闭领取异常弹窗", "关闭领取结果弹窗", "关闭红包结果弹窗", "关闭红包弹窗",
        "关闭优惠券弹窗", "关闭会员弹窗", "关闭补贴弹窗", "关闭广告")

    /** The same control text gate as the PC kernel, applied to the live node under a tap. */
    private val unsafeControl = Regex(
        "结算|提交订单|确认订单|立即下单|去下单|立即购买|现在购买|去购买|收银|支付|付款|" +
            "加入购物车|添加到购物车|加购|以旧换新|开通.{0,8}会员|购买.{0,8}会员|" +
            "自动领券|领券|领取优惠券|搭配购|换购|" +
            "checkout|place\\s*(?:an?\\s*)?order|buy\\s*now|pay\\s*now|payment|add\\s*to\\s*cart|subscribe",
        RegexOption.IGNORE_CASE)

    fun blocked(label: String): Boolean = unsafe.containsMatchIn(salesProof.replace(label, "")) || isClaimLabel(label)

    /**
     * A global Back presses no control, and closing a kernel-verified popup only
     * names what it dismisses ("关闭领取结果弹窗"); neither can buy, claim or pay.
     */
    fun blockedAction(kind: String, label: String, intent: String): Boolean = when {
        intent in setOf("CLAIM_PROMOTION", "CLAIM_FREE_RED_PACKET", SelectedSkuCart.intent) -> true
        kind == "back" -> false
        intent == "CLOSE_AD" && label in dismissals -> false
        else -> blocked(label)
    }

    /** Texts of the actual nodes at the tap point, independent of the proposal's own label. */
    fun blockedControls(texts: List<String>): Boolean = texts.any {
        it !in dismissals && (unsafeControl.containsMatchIn(salesProof.replace(it, "")) || isClaimLabel(it))
    }

    private val toolbarTitles = Regex("店铺|客服|收藏|加入购物车|立即购买|购物车|领券|结算")
    private val cartPopularity = Regex("(?:超|已有)?\\d+(?:\\.\\d+)?[万千亿]?\\+?人(?:已)?加购[>›]?")
    fun isCartPopularity(label: String) = cartPopularity.matches(label.replace(Regex("[,，\\s]"), ""))
    /** A non-actionable layout can concatenate its children's labels across the entire toolbar. */
    fun blocksBoundClick(label: String, inertParent: Boolean, authorizedAddLabel: Boolean, readOnlyCart: Boolean = false): Boolean {
        if (authorizedAddLabel && SelectedSkuCart.isAdd(label)) return false
        // A detail card behind the fixed cart icon may expose a popularity count
        // at the same coordinate. Only the already-bound cart navigation permits it.
        if (readOnlyCart && isCartPopularity(label)) return false
        if (inertParent && toolbarTitles.findAll(label).map { it.value }.distinct().take(2).count() == 2) return false
        return blockedControls(listOf(label))
    }

    private fun isClaimLabel(label: String): Boolean = label.trim() in setOf("收下", "立即收下", "收下红包", "拆红包") ||
        Regex("领取|领红包|领券|开心收下").containsMatchIn(label)
}
