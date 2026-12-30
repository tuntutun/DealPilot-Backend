package com.dealpilot.mobile

import com.dealpilot.mobile.PlatformTool.*
import com.dealpilot.mobile.ToolOutcome.*

/** A read-only classification, never a cached action or proof of product identity. */
internal data class SkuDialogKey(val revision:Int,val candidate:Int,val window:Int,
    val product:List<String>,val selected:List<String>,val qty:Int)

/** Interrupt the current plan. Every model choice expires on the next observation.
 * Only a freshly bound ad close can produce a gesture. */
internal suspend fun ComparisonSession.resolveJdPopup(first:ComparePage):ComparePage {
    val site=run.target
    if (site!=Store.JD && !run.cartVision || run.replay==null || first.pkg!=site.pkg) return first
    if (!ComparePopup.modal(first)) {
        run.observedSku=null
        return first
    }
    val revision=run.revision
    val step=run.step
    val candidate=run.candidate?.optInt("id") ?: 0
    val planner=PlatformPlanner(this)
    fun guard(p:ComparePage) {
        run.visit.guard()
        val rankRefresh=run.checkRankOcclusion && run.rankObscured
        val linkLanding=step==CompareStep.OPEN && run.searchState.pendingLink &&
            run.searchState.awaitingForeground && candidate==0 && run.order.isEmpty()
        if (run.revision!=revision || run.step!=step || (run.candidate?.optInt("id") ?: 0)!=candidate ||
            p.identity!=first.identity || p.window<0 || p.protected || p.blocked || !p.state.optBoolean("screenReady") ||
            p.state.optBoolean("protectedShop") || p.state.optBoolean("truncated") || p.isCartSurface() ||
            run.written || run.replay?.locked!=false || !run.replay?.pending.isNullOrEmpty() ||
            run.current!=site || run.pause.isNotEmpty() || run.interrupted ||
            !linkLanding && !rankRefresh && step !in setOf(CompareStep.SEARCH,CompareStep.COLLECT,CompareStep.NEXT,CompareStep.PANEL))
            throw CompareHold("请核对"+site.title+"当前窗口或验证提示后继续","jd_popup_changed")
    }
    fun pending():Nothing=throw CompareHold(site.title+"弹窗仍在，请处理弹窗后继续","jd_popup_pending")
    fun record(tool:PlatformTool,result:ToolOutcome) {
        run.platformMemory.remember(tool,result)
        log(site.code+"_popup window=${first.window} candidate=$candidate tool=$tool outcome=$result")
    }
    suspend fun observe()=ui.next(site).also(::guard)
    fun key(p:ComparePage)=SkuDialogKey(revision,candidate,p.window,CandidateBinding.productLabels(p),p.selected,p.qty)
    guard(first)
    var page=first
    var waited=false
    repeat(3) {
        val before=page
        val evidence=ComparePopup.evidence(before) ?: return before
        // After a skip this can be the prior candidate's sheet. Only the
        // existing return-to-list step can leave it, never bind it to the next ID.
        if (evidence.sku && step==CompareStep.NEXT && run.index>0 && !run.visit.detailSent) return before
        val sku=if (evidence.sku && candidate>0 && run.visit.detailSent) key(before) else null
        if (sku!=null && run.observedSku==sku) return before
        run.observedSku=null
        if (!run.popupPlan || planner.exhausted) {
            // A legacy server cannot authorize an ad close. A normal SKU can
            // still enter the existing product and specification checks.
            if (sku!=null) return before
            val fresh=observe()
            if (!ComparePopup.modal(fresh)) return fresh
            pending()
        }
        val o=PlatformObservation(before,candidate)
        o.surface="POPUP"
        o.facts.addAll(evidence.flags)
        o.add(STOP)
        if (!waited) o.add(WAIT)
        val close=before.find(ReadAction.DISMISS_AD)
        if (before.window in run.dismissedAds) o.facts.add("CLOSE_ATTEMPTED")
        else if (close!=null && run.dismissedAds.size<2) o.add(DISMISS_AD,"AD_CLOSE")
        if (sku!=null) o.add(READ_SKU,"SKU_OPTIONS")
        val coupon=if (run.couponClaim && candidate>0 && run.visit.detailSent && sku==null) before.find(ReadAction.CLAIM_COUPON) else null
        if (run.couponClaim && before.window in run.claimedCoupons) o.facts.add("CLAIM_ATTEMPTED")
        else if (coupon!=null) o.add(CLAIM_COUPON,"COUPON_CLAIM")
        // Local only: what the popup says, so a later run log shows which popup this was.
        log(site.code+"_popup labels="+evidence.labels.take(12).joinToString("|") { it.take(16) }.take(170)+
            " coupon="+(coupon!=null))
        status("正在判断"+site.title+"弹窗")
        val tool=planner.plan(o,null)?.singleOrNull()
        val fresh=observe()
        page=fresh
        val after=ComparePopup.evidence(fresh)
        if (tool==WAIT) waited=true
        if (tool==null || after!=evidence || sku!=null && sku!=key(fresh)) {
            if (tool!=null) record(tool,CHANGED)
            if (after==null) return fresh
            return@repeat
        }
        when (tool) {
            WAIT -> record(WAIT,UNCHANGED)
            STOP -> {
                record(STOP,BLOCKED)
                pending()
            }
            READ_SKU -> {
                run.observedSku=sku ?: pending()
                record(READ_SKU,READ)
                return fresh
            }
            DISMISS_AD -> {
                val live=close?.let { fresh.rebind(before,it,ReadAction.DISMISS_AD,"") }
                if (live==null) {
                    record(tool,CHANGED)
                    return@repeat
                }
                if (run.dismissedAds.size>=2 || !run.dismissedAds.add(fresh.window)) pending()
                status("正在关闭"+site.title+"广告")
                val sent=ui.act(site,fresh,ReadAction.DISMISS_AD,live)
                record(tool,if (sent) SENT else REJECTED)
                page=observe()
                val result=ComparePopup.evidence(page)
                if (result==null) {
                    record(tool,VERIFIED)
                    return page
                }
                record(tool,if (result==after) UNCHANGED else CHANGED)
            }
            CLAIM_COUPON -> {
                val live=coupon?.let { fresh.rebind(before,it,ReadAction.CLAIM_COUPON,"") }
                if (live==null) {
                    record(tool,CHANGED)
                    return@repeat
                }
                if (fresh.window in run.claimedCoupons) pending()
                status("正在领取"+site.title+"优惠券")
                // At most one claim per window, even if the dispatch is interrupted.
                val sent=try { ui.act(site,fresh,ReadAction.CLAIM_COUPON,live) } finally { run.claimedCoupons.add(fresh.window) }
                record(tool,if (sent) SENT else REJECTED)
                page=observe()
                val result=ComparePopup.evidence(page)
                if (result==null) {
                    record(tool,VERIFIED)
                    return page
                }
                record(tool,if (result==after) UNCHANGED else CHANGED)
            }
            else -> pending()
        }
    }
    pending()
}
