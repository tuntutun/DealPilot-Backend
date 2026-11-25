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
    @Test fun popularityBehindBoundCartIsNotAnAddControlButMixedActionsStillBlock() {
        for (label in listOf("超600人加购", "已有1.2万人加购", "4,000+人已加购 >")) {
            assertFalse(CommerceControlPolicy.blocksBoundClick(label,false,false,readOnlyCart=true))
            assertTrue(CommerceControlPolicy.blocksBoundClick(label,false,false))
        }
        for (label in listOf("立即加购", "加入购物车", "超600人加购 立即购买", "超600人加购 支付", "超600人加购 领券", "去购物车结算"))
            assertTrue(CommerceControlPolicy.blocksBoundClick(label,false,false,readOnlyCart=true))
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
    @Test fun legacyClaimIntentsCannotAuthorizeAnyTap() {
        for (intent in listOf("CLAIM_PROMOTION", "CLAIM_FREE_RED_PACKET"))
            for (label in listOf("领取", "领取免费红包", "查看优惠", ""))
                assertTrue(CommerceControlPolicy.blockedAction("tap", label, intent))
    }
    @Test fun receiptAndPacketButtonsRemainBlockedWithoutAnIntent() {
        for (label in listOf("领取", "立即领取", "收下", "收下红包", "拆红包", "全部领取")) {
            assertTrue(CommerceControlPolicy.blockedAction("tap", label, "NAVIGATE"))
            assertTrue(CommerceControlPolicy.blockedControls(listOf(label)))
        }
    }
    @Test fun offerEntryAndExplicitPopupCloseRemainUsable() {
        assertFalse(CommerceControlPolicy.blockedAction("tap", "优惠明细", "OPEN_DISCOUNT_PANEL"))
        assertFalse(CommerceControlPolicy.blockedAction("tap", "关闭红包弹窗", "CLOSE_AD"))
        assertFalse(CommerceControlPolicy.blockedControls(listOf("关闭")))
        assertFalse(CommerceControlPolicy.blockedControls(listOf("关闭领取结果弹窗")))
    }
}
