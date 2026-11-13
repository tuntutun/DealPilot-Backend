package com.dealpilot.mobile

/** Only the ordinary claim control receives the user's standing authorization. */
object PromotionClaimPolicy {
    private val labels = setOf("开心收下", "收下", "立即收下", "收下红包", "领取", "立即领取",
        "领取红包", "领红包", "领取优惠券", "领取数码券", "领券", "一键领取", "全部领取", "领取全部", "拆红包")

    fun permits(label: String, intent: String, verifiedClaim: Boolean, verifiedFreePacket: Boolean): Boolean =
        (intent == "CLAIM_PROMOTION" && verifiedClaim && label in labels) ||
        (intent == "CLAIM_FREE_RED_PACKET" && verifiedFreePacket && label == "领取免费红包")
}
