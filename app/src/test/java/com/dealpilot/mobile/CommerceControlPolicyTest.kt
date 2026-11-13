package com.dealpilot.mobile

import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class CommerceControlPolicyTest {
    @Test fun fullNativeCardSalesProofIsNotAPaymentControl() {
        for (sales in listOf("4000+人付款", "1.2万人付款", "2万+人已付款", "4,000人付款", "4000 + 人付款"))
            assertFalse(CommerceControlPolicy.blocked("样例手机 官方旗舰店 8499元 全网$sales"))
    }
    @Test fun actualPaymentBesideSalesProofStillBlocks() {
        for (label in listOf("立即付款", "支付8499元", "确认支付 4000+人付款", "付款4000元", "加入购物车"))
            assertTrue(CommerceControlPolicy.blocked(label))
    }
    @Test fun claimAndMembershipRulesRemainSeparate() {
        for (label in listOf("开心收下", "领取优惠券", "开通会员", "订阅"))
            assertTrue(CommerceControlPolicy.blocked(label))
    }
}
