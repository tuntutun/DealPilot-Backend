package com.dealpilot.mobile

import org.json.JSONObject

/** Strictly for the shopping app's own labelled ads. External windows
 * remain touch blockers. Never use a generic BACK action or an OCR coordinate. */
internal object ComparePopup {
    private val modal=Regex("poplayer|popupwindow|dialog|modal",RegexOption.IGNORE_CASE)
    private val ad=Regex("^(广告|限时福利|新人福利|限时福利砸中你|开屏广告|广告推广)$")
    private val sensitive=Regex("同意|用户协议|隐私|授权|登录|验证|开通|付款|支付|下单|结算|选择规格|修改规格|已选|确认订单")
    private val names=setOf("关闭广告","跳过广告","关闭","关闭弹窗","关闭浮层","×","✕","✖")
    private fun body(p:ComparePage,n:JSONObject):Boolean {
        val box=n.box()
        return box.width>=p.width*.48 && box.height>=p.height*.17 &&
            modal.containsMatchIn(n.optString("resourceId")+" "+n.optString("className"))
    }
    fun modal(p:ComparePage)=p.nodes.any { body(p,it) }

    // Labels are used only for a local comparison across the model turn.
    // The planner receives flags, never text or nodes from an interruption.
    data class Evidence(val labels:List<String>,val flags:Set<String>,val sku:Boolean)
    private val restricted=Regex("同意|协议|隐私|授权|登录|验证|开通|付款|支付|下单|结算|确认订单|密码")
    fun evidence(p:ComparePage):Evidence? {
        val groups=p.nodes.filter { body(p,it) }
        if (groups.isEmpty()) return null
        val nodes=groups.flatMap { listOf(it)+members(p,it) }
        val labels=nodes.map(p::label).filter { it.isNotBlank() }
        if (nodes.any { it.optBoolean("editable") } || labels.any { restricted.containsMatchIn(it) })
            throw CompareHold("请自行处理登录、授权或交易提示后继续","jd_popup_protected")
        val flags=buildSet {
            add(when { p.resultsHeader -> "RESULTS"; p.detail -> "PRODUCT"; else -> "SEARCH" })
            if (groups.size>1) add("MULTIPLE")
            if (labels.any { ad.matches(it) || it in setOf("关闭广告","跳过广告") }) add("AD_LABEL")
            if (labels.any { it in names }) add("CLOSE_LABEL")
        }
        return Evidence(labels,flags,!blocking(p) && "AD_LABEL" !in flags)
    }

    // A native SKU dialog is the requested page. A second dialog above it is not.
    fun blocking(p:ComparePage):Boolean {
        val groups=p.nodes.filter { body(p,it) }
        if (groups.isEmpty()) return false
        if (groups.size!=1 || !p.sheet || p.resultsHeader) return true
        val group=groups.single()
        val inside=members(p,group)
        return inside.none { p.label(it) in setOf("尺码","颜色","颜色分类","商品规格","型号","已选","选择规格","数量","购买数量") } ||
            inside.any { ad.matches(p.label(it)) || p.label(it) in setOf("关闭广告","跳过广告") ||
                Regex("用户协议|隐私|授权|验证|登录|确认订单|支付").containsMatchIn(p.label(it)) }
    }

    private fun members(p:ComparePage,group:JSONObject)=p.nodes.filter { n ->
        var parent=n
        repeat(20) {
            parent=p.node(parent.optString("parentRef")) ?: return@filter false
            if (parent===group) return@filter true
        }
        false
    }

    private val claimLabel=Regex("^(?:立即|马上|一键|全部)?(?:领取|领券)(?:全部|优惠券)?$|^领取优惠券$|^立即领取优惠券$")
    private val couponOnly=Regex("会员|开通|付款|支付|下单|结算|订阅|分期|借款|贷|保险|授权|登录|验证|手机号|地址|PLUS|plus|签约|充值|红包")

    /** Run d82fade8 follow-up: the user asked JD product-page coupons to be claimed automatically.
     * Only one free claim control inside a single coupon popup on a product page. Never a red
     * packet, membership, payment, login or anything else; the caller claims a window once. */
    fun claim(p:ComparePage):JSONObject? {
        if (p.pkg!=Store.JD.pkg || !p.detail || p.resultsHeader || p.sheet || p.isCartSurface() ||
            !p.state.optBoolean("screenReady") || p.state.optBoolean("truncated") ||
            p.state.optBoolean("protectedShop") || p.protected || p.blocked) return null
        val group=p.nodes.singleOrNull { body(p,it) } ?: return null
        val members=members(p,group)
        val labels=(listOf(group)+members).map(p::label).filter { it.isNotBlank() }
        if (members.any { it.optBoolean("editable") } || labels.none { it.contains("券") } ||
            labels.any { sensitive.containsMatchIn(it) || couponOnly.containsMatchIn(it) || ad.matches(it) }) return null
        val claim=members.singleOrNull { p.label(it).replace(" ","").let(claimLabel::matches) && it.optBoolean("clickable") } ?: return null
        val b=claim.box()
        if (!claim.optBoolean("enabled") || !claim.isNull("checked") || claim.optBoolean("selected") ||
            claim.optBoolean("scrollable") || b.width !in 1..p.width*80/100 || b.height !in 1..p.height*12/100 ||
            !group.box().contains(b) || !Box(0,0,p.width,p.height).contains(b)) return null
        if (members.any { it!==claim && it.optBoolean("clickable") && it.box().overlaps(b) }) return null
        return claim
    }

    fun close(p:ComparePage):JSONObject? {
        val product=p.pkg in setOf(Store.JD.pkg,Store.TB.pkg,Store.TM.pkg) && (p.resultsHeader || p.detail)
        if (!p.state.optBoolean("screenReady") || p.state.optBoolean("truncated") ||
            p.state.optBoolean("protectedShop") || p.protected || p.blocked ||
            p.isCartSurface() || p.sheet || !product && (p.detail || p.resultsHeader || p.searchField!=null) ||
            !p.globalSearch || GuidedSurface.offerSurface(p.state)) return null
        val group=p.nodes.singleOrNull { body(p,it) } ?: return null
        val members=members(p,group)
        if (sensitive.containsMatchIn(p.label(group)) || members.any { it.optBoolean("editable") || sensitive.containsMatchIn(p.label(it)) }) return null
        val close=members.singleOrNull { p.label(it) in names && it.optBoolean("clickable") } ?: return null
        val b=close.box()
        if (!close.optBoolean("enabled") || !close.isNull("checked") || close.optBoolean("selected") ||
            close.optBoolean("scrollable") ||
            b.width !in 1..p.width*16/100 || b.height !in 1..p.height*9/100 ||
            !group.box().contains(b) || !Box(0,0,p.width,p.height).contains(b)) return null
        if (members.any { it!==close && it.optBoolean("clickable") && it.box().overlaps(b) }) return null
        return close.takeIf { p.label(it) in setOf("关闭广告","跳过广告") || members.any { n -> ad.matches(p.label(n)) } }
    }
}
