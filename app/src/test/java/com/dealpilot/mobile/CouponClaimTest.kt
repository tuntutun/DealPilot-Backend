package com.dealpilot.mobile

import org.json.JSONObject
import org.junit.Assert.*
import org.junit.Test

/** The user asked JD product-page coupons to be claimed: one free claim control, nothing else. */
class CouponClaimTest {
    private fun detail(vararg popup:JSONObject)=screen(Store.JD,1,
        node("小佩宠物无线饮水机MAX2",60,300,520),node("小佩京东自营旗舰店",50,520,420),
        node("选规格",120,650,780,90,true),node("加入购物车",240,1750,340,80,true),
        node("",50,700,900,800).put("className","android.app.Dialog"),*popup)
    private fun inGroup(n:JSONObject)=n.put("parentRef","n4")
    private fun coupon(button:String="立即领取",vararg extra:JSONObject)=detail(
        inGroup(node("店铺优惠券",120,760,400)),inGroup(node("满300减30",120,860,400)),
        inGroup(node(button,560,860,240,70,true)),inGroup(node("关闭",880,720,60,60,true)),*extra)

    @Test fun oneFreeCouponClaimIsBound() {
        for (label in listOf("立即领取","领取","一键领取","领券","全部领取")) {
            val p=coupon(label)
            assertTrue(p.detail)
            val claim=requireNotNull(ComparePopup.claim(p)) { label }
            assertEquals(label,p.label(claim))
            assertSame(claim,p.find(ReadAction.CLAIM_COUPON))
        }
    }

    @Test fun anythingBeyondAPlainCouponIsNeverClaimed() {
        // Membership, payment, red packets or login are not coupons.
        for (extra in listOf("开通PLUS会员再领","支付后可用","领红包","登录后领取","授权手机号")) {
            assertNull(extra,runCatching { ComparePopup.claim(coupon("立即领取",inGroup(node(extra,120,960,500)))) }.getOrNull())
        }
        // Not a coupon at all, two claim buttons, or a disabled one.
        assertNull(ComparePopup.claim(detail(inGroup(node("新人福利",120,760,400)),inGroup(node("立即领取",560,860,240,70,true)))))
        assertNull(ComparePopup.claim(coupon("立即领取",inGroup(node("领取",560,1000,240,70,true)))))
        assertNull(ComparePopup.claim(coupon("立即领取").also { p -> p.nodes.single { p.label(it)=="立即领取" }.put("enabled",false) }))
        // Words that only look like claiming.
        assertNull(ComparePopup.claim(coupon("去使用")))
        assertNull(ComparePopup.claim(coupon("立即购买")))
    }

    @Test fun onlyOnAProductPage() {
        val list=screen(Store.JD,1,node("综合",30,100),node("",50,700,900,800).put("className","Dialog"),
            node("优惠券",120,760,400).put("parentRef","n1"),node("立即领取",560,860,240,70,true).put("parentRef","n1"))
        assertFalse(list.detail)
        assertNull(ComparePopup.claim(list))
        val tb=screen(Store.TB,1,*coupon().nodes.map { JSONObject(it.toString()) }.toTypedArray())
        assertNull(ComparePopup.claim(tb))
    }
}
