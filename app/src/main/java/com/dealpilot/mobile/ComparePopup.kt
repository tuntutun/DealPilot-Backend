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

    fun close(p:ComparePage):JSONObject? {
        val jdProduct=p.pkg==Store.JD.pkg && (p.resultsHeader || p.detail)
        if (!p.state.optBoolean("screenReady") || p.state.optBoolean("truncated") ||
            p.state.optBoolean("protectedShop") || p.protected || p.blocked ||
            p.isCartSurface() || p.sheet || !jdProduct && (p.detail || p.resultsHeader || p.searchField!=null) ||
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

/** Handle the foreground first. Never wait for the obscured list to settle,
 * press Back or dispatch a second close to a changing popup. */
internal suspend fun ComparisonSession.resolveJdPopup(first:ComparePage):ComparePage {
    if (run.target!=Store.JD || run.replay==null || first.pkg!=Store.JD.pkg || !ComparePopup.blocking(first)) return first
    fun guard(p:ComparePage) {
        if (p.identity!=first.identity || p.protected || p.blocked || !p.state.optBoolean("screenReady") ||
            p.state.optBoolean("protectedShop") || p.isCartSurface() || run.written || run.replay?.locked!=false ||
            run.replay?.pending?.isNotEmpty()==true || run.current!=Store.JD || run.pause.isNotEmpty() || run.interrupted ||
            run.step !in setOf(CompareStep.SEARCH,CompareStep.COLLECT,CompareStep.NEXT,CompareStep.PANEL))
            throw CompareHold("请核对京东当前窗口或验证提示后继续","jd_popup_changed")
    }
    guard(first)
    val close=first.find(ReadAction.DISMISS_AD)
    val sent=if (close!=null && run.dismissedAds.size<2 && run.dismissedAds.add(first.window)) {
        status("正在关闭京东广告")
        ui.act(Store.JD,first,ReadAction.DISMISS_AD,close)
    } else false
    log("jd_popup window=${first.window} close=${close!=null} sent=$sent")
    repeat(if (sent) 3 else 1) {
        val fresh=ui.next(Store.JD)
        guard(fresh)
        if (!ComparePopup.blocking(fresh)) return fresh
    }
    throw CompareHold("京东弹窗仍在，请处理弹窗后继续","jd_popup_pending")
}
