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
    @Test fun closingAVerifiedClaimPopupIsNotAClaim() {
        for (label in listOf("关闭领取异常弹窗", "关闭领取结果弹窗", "关闭红包结果弹窗", "关闭广告"))
            assertFalse(CommerceControlPolicy.blockedAction("tap", label, "CLOSE_AD"))
        assertFalse(CommerceControlPolicy.blockedAction("back", "退出领取异常弹窗", "DISMISS_FAILED_PROMOTION"))
        // The exemption covers only the kernel's close labels on a close intent.
        assertTrue(CommerceControlPolicy.blockedAction("tap", "关闭领取异常弹窗", "OPEN_SEARCH"))
        assertTrue(CommerceControlPolicy.blockedAction("tap", "领取红包", "CLOSE_AD"))
        assertTrue(CommerceControlPolicy.blockedAction("tap", "立即购买", "OPEN_SELECTED_CANDIDATE"))
    }
    @Test fun liveControlsUnderTheTapAreGatedLikeThePcKernel() {
        assertTrue(CommerceControlPolicy.blockedControls(listOf("商品卡片", "立即购买")))
        assertTrue(CommerceControlPolicy.blockedControls(listOf("加入购物车")))
        assertFalse(CommerceControlPolicy.blockedControls(listOf("样例手机 8499元 4000+人付款", "查看优惠")))
    }
}
