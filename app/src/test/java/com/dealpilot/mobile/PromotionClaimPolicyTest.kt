package com.dealpilot.mobile

import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class PromotionClaimPolicyTest {
    @Test fun currentVerifiedClaimMayReceivePacketsAndCoupons() {
        for (label in listOf("开心收下", "领取红包", "领取优惠券", "一键领取"))
            assertTrue(PromotionClaimPolicy.permits(label, "CLAIM_PROMOTION", true, false))
    }
    @Test fun missingEvidenceOrWrongIntentCannotClaim() {
        assertFalse(PromotionClaimPolicy.permits("开心收下", "CLAIM_PROMOTION", false, false))
        assertFalse(PromotionClaimPolicy.permits("开心收下", "NAVIGATE", true, false))
    }
    @Test fun claimAuthorizationCannotCoverPaymentMembershipOrCart() {
        for (label in listOf("支付领取", "开通会员", "加入购物车", "立即购买", "订阅"))
            assertFalse(PromotionClaimPolicy.permits(label, "CLAIM_PROMOTION", true, true))
    }
}
