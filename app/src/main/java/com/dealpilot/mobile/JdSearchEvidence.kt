package com.dealpilot.mobile

import kotlin.math.abs

/** Never serialized. The OCR label is evidence for the right button, not a tap target. */
internal data class JdSearchAnchor(
    val bar:JdHomeSearch.FeedBar,val actions:List<Pair<String,Box>>,val point:Box
)

internal object JdSearchEvidence {
    private val modal=Regex("poplayer|popupwindow|dialog|modal",RegexOption.IGNORE_CASE)
    private val danger=Regex("验证|登录|授权|用户协议|订单详情|订单确认|确认订单|提交订单|付款|支付密码|收银台|去结算|选择规格|关闭广告|跳过广告|直播间|进入直播|正在直播|返回直播")
    private val ad=Regex("广告|广告推广|开屏广告|跳过|关闭|关闭弹窗|关闭浮层")
    private val buy=Regex("加入购物车|加购物车|加购|选规格|立即购买|购买|马上购买|加入购物袋")
    private val price=Regex("[¥￥]\\s*\\d|\\d+(?:\\.\\d+)?元")
    private val nav=listOf(Regex("首页"),Regex("购物车(?:\\d+\\+?)?"),Regex("我的(?:京东)?"))

    private fun safe(p:ComparePage,words:List<Cell>):Boolean {
        val header=words.filter { it.y<p.height*.28 }.map { it.label }
        if ("商品" in header && ("详情" in header || "评价" in header)) return false
        return words.none {
            val label=it.label
            danger.containsMatchIn(label) || ad.matches(label) || ComparePage.gate.containsMatchIn(label) ||
                ComparePage.limits.containsMatchIn(label) ||
                it.y<p.height*.28 && ComparePage.localSearch.containsMatchIn(label)
        }
    }

    // Read permission deliberately does not depend on the activity or accessible tabs.
    fun canRead(p:ComparePage):Boolean = p.window>=0 && JdSearchLanding.canInspect(p) &&
        !GuidedSurface.isCart(p.state) && !CartSurface.hasHeading(p.state) && safe(p,p.cells) &&
        p.nodes.none { it.optBoolean("password") || it.optBoolean("editable") ||
            modal.containsMatchIn(it.optString("className")+" "+it.optString("resourceId")) }

    private fun actions(p:ComparePage,words:List<Cell>)=words.filter { it.y>p.height*.65 && buy.matches(it.label) }

    private fun anchor(p:ComparePage,reject:(String)->Unit={}):JdSearchAnchor? {
        fun denied(reason:String):JdSearchAnchor? { reject(reason); return null }
        if (!canRead(p)) return denied("unsafe_surface")
        val bar=JdHomeSearch.feedBar(p,reject) ?: return null
        val bottom=bar.tabs.minOf { it.top }
        val actions=actions(p,p.cells)
        if (actions.isEmpty() || actions.any { a ->
                val b=a.rect
                b.bottom>bottom-p.height/60 || b.height !in 1..p.height/13 || b.width !in 1..p.width/2 ||
                    b.left<0 || b.right>p.width || b.left<p.width/2 && b.right>p.width/2 ||
                    actions.any { it.label!=a.label && abs(it.y-a.y)<p.height/40 }
            }) return denied("purchase_geometry")
        // The native gap excludes the scanner, hot-word controls, camera and submit.
        // Pick a fixed point towards its right edge. OCR may veto but never move it.
        val (left,right)=bar.gap
        val x=minOf(p.width*7/10,right-minOf((right-left)/2,p.width/14))
        val y=bar.region.y
        if (bar.region.top<p.height*.025 || bar.region.height<p.width/22 ||
            x<maxOf(left+p.width/35,bar.region.left+p.width/8) ||
            x>minOf(right,bar.submit.left)-p.width/35) return denied("entry_geometry")
        return JdSearchAnchor(bar,actions.map { it.label to it.rect },Box(x,y,x+1,y+1))
    }

    private fun validLabel(b:Box,bar:JdHomeSearch.FeedBar,w:Int)=
        bar.submit.contains(b) && b.width in w/25..w/7 && b.height in w/65..w/16 &&
            b.width in b.height..b.height*4 && abs(b.y-bar.region.y)<w/40

    fun locate(p:ComparePage,lines:List<Cell>,mask:CompareMask,
               rejected:(String)->Unit={}):VisualBinding? {
        fun deny(reason:String):VisualBinding? { rejected(reason); return null }
        val a=anchor(p) { rejected("native_anchor_"+it) } ?: return null
        val bar=a.bar
        if ((bar.tabs+bar.selected+bar.region).any { !mask.pane.contains(it) || mask.covers(it) } ||
            !safe(p,lines)) return deny("mask_or_surface")
        // Require three individually recognized and aligned tab labels, independent
        // of the native selected state. A cart counter may be part of the caption.
        val footer=lines.filter { it.y>p.height*.78 }
        val tabs=nav.mapIndexed { i,re ->
            val word=footer.singleOrNull { re.matches(it.label.keyText()) } ?: return deny("footer_label")
            if (!bar.tabs[i].contains(word.rect) || word.rect.width<=0 || word.rect.height<=0) return deny("footer_position")
            word
        }
        if (tabs.any { abs(it.y-tabs.first().y)>p.height/55 }) return deny("footer_alignment")
        // A full-width or paired action must never be explained away as a feed card.
        // Require an independently visible price on the same side for each suspect
        // control and veto unaccounted-for purchase actions in the screenshot.
        if (actions(p,lines).any { word -> a.actions.none { (name,b) ->
                name==word.label && b.overlaps(word.rect)
            } }) return deny("conflicting_action")
        if (a.actions.any { (_,b) -> lines.none { word ->
                price.containsMatchIn(word.label) && word.y in b.top-p.height/8..b.y &&
                    (if (b.left>=p.width/2) word.rect.left>=p.width/2 else word.rect.right<=p.width/2) &&
                    !mask.covers(word.rect)
            } }) return deny("card_price")
        val row=lines.filter { bar.region.overlaps(it.rect) }
        val label=row.singleOrNull { it.text.trim()=="搜索" } ?: return deny("search_label")
        if (!validLabel(label.rect,bar,p.width)) return deny("search_position")
        val r=p.width/35
        val blank=Box(a.point.x-r,a.point.y-r,a.point.x+r,a.point.y+r)
        if (row.any { it!==label && (it.rect.overlaps(blank) || it.rect.overlaps(bar.submit) ||
                it.label.contains("直播") || ComparePage.unsafe.containsMatchIn(it.label)) }) return deny("tap_area")
        // SearchVision.crop copies only hint and submit. Keep only the exact OCR
        // rectangle of “搜索”, never a rotating hint, user's query, price or tab.
        return VisualBinding(Store.JD,p.window,p.width,p.height,bar.tabs.first(),bar.region,
            label.rect,"搜索",null,true,a)
    }

    fun matches(p:ComparePage,bound:VisualBinding):Boolean {
        val a=bound.jd ?: return false
        return bound.canOpen && bound.site==Store.JD && bound.window==p.window &&
            bound.width==p.width && bound.height==p.height && bound.homeTab==a.bar.tabs.first() &&
            bound.region==a.bar.region && bound.label=="搜索" && bound.submit==null &&
            validLabel(bound.hint,a.bar,p.width) && anchor(p)==a
    }

    fun same(before:VisualBinding,after:VisualBinding?):Boolean {
        if (before.jd==null || after==null) return before==after
        if (before.copy(hint=after.hint)!=after) return false
        val a=before.hint
        val b=after.hint
        return maxOf(abs(a.left-b.left),abs(a.right-b.right),abs(a.top-b.top),abs(a.bottom-b.bottom))<=before.width/100
    }
}
