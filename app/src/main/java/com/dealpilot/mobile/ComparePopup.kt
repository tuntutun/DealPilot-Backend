package com.dealpilot.mobile

import org.json.JSONObject

/** Strictly for a shopping app's own search landing page. External windows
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

    fun close(p:ComparePage):JSONObject? {
        if (!p.state.optBoolean("screenReady") || p.state.optBoolean("truncated") ||
            p.state.optBoolean("protectedShop") || p.protected || p.blocked ||
            p.isCartSurface() || p.sheet || p.detail || p.resultsHeader || p.searchField!=null ||
            !p.globalSearch || GuidedSurface.offerSurface(p.state)) return null
        val group=p.nodes.singleOrNull { body(p,it) } ?: return null
        val members=p.nodes.filter { n ->
            var parent=n
            repeat(20) {
                parent=p.node(parent.optString("parentRef")) ?: return@filter false
                if (parent===group) return@filter true
            }
            false
        }
        if (sensitive.containsMatchIn(p.label(group)) || members.any { it.optBoolean("editable") || sensitive.containsMatchIn(p.label(it)) }) return null
        val close=members.singleOrNull { p.label(it) in names && it.optBoolean("clickable") } ?: return null
        val b=close.box()
        if (!close.optBoolean("enabled") || !close.isNull("checked") || close.optBoolean("selected") ||
            b.width !in 1..p.width*16/100 || b.height !in 1..p.height*9/100 ||
            !group.box().contains(b) || !Box(0,0,p.width,p.height).contains(b)) return null
        if (members.any { it!==close && it.optBoolean("clickable") && it.box().overlaps(b) }) return null
        return close.takeIf { p.label(it) in setOf("关闭广告","跳过广告") || members.any { n -> ad.matches(p.label(n)) } }
    }
}
