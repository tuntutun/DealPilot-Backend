package com.dealpilot.mobile

object CommerceControlPolicy {
    private val salesProof = Regex("\\d+(?:\\.\\d+)?\\s*[万千亿]?\\s*\\+?\\s*人\\s*(?:已)?付款")
    private val unsafe = Regex("结算|提交订单|立即购买|去购买|支付|付款|加入购物车|加购|领取|领券|开心收下|开通|订阅|以旧换新|checkout|payment|buy now", RegexOption.IGNORE_CASE)

    fun blocked(label: String): Boolean = unsafe.containsMatchIn(salesProof.replace(label, ""))
}
