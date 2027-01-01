package com.dealpilot.mobile

import kotlinx.coroutines.delay
import org.json.JSONObject

/** One immutable handoff per confirmed selection. Never carry a live node to another store. */
internal class SourceProduct private constructor(
    private val snapshot:String, val name:String, val item:String, val qty:Int, val specs:List<String>,
    val unit:String, val known:Boolean, val quote:Quote?, val task:String, val site:Store,
    val revision:Int, val reference:String
) {
    fun evidence()=JSONObject(snapshot)
    companion object {
        fun from(run:CompareRun):SourceProduct {
            val s=requireNotNull(run.selection)
            return SourceProduct(s.toString(),s.optString("name"),s.getString("item"),run.qty,
                s.specs().toList(),run.unit,s.hasSourceIdentity(),
                run.first,run.id,run.source,run.revision,run.reference)
        }
    }
}

/** Persists across user pauses. A dispatched tap is never an instruction to tap again. */
internal class CandidateVisit {
    // Use the same monotonic clock as AccessibilityEvent.eventTime. Arm the
    // transition only after Android has actually accepted a candidate tap.
    var uptime:(()->Long)?=null
    private class Landing(val site:Store, val op:ReadAction, val start:Long, var window:Int) {
        var destination=false
        var last=start
        var left=3
        var stale=false
        // One short tail, anchored at the first zero delta in the confirmed
        // destination. Neither repeated activity signals nor later scrolls renew it.
        var refreshAt:Long?=null
        var shifts=0
        var trailingZero=false
        var extraLayouts=0
        var recognized=false
        var deferred=false
        var pendingDetail=false
        fun initial(at:Long)=at-start in 0L..900L
        fun allows(at:Long)=initial(at) || refreshAt?.let { at-it in 0L..650L }==true
    }
    private var landing:Landing?=null
    var sentRevision=-1
        private set
    var detailSent=false
        private set
    var panelSent=false
        private set
    // A listing can open a picker directly. Remember the observed surface
    // without creating a fictitious dispatch or a pending cart write.
    private var observedPanel:ComparePage?=null
    val hasPanel get()=panelSent || observedPanel!=null
    fun adoptPanel(page:ComparePage) {
        check(detailSent && !hasPanel && !blocked && SkuEntry.reviewSheet(page))
        observedPanel=page
        cancelLanding()
    }
    fun canReadPanel(page:ComparePage,vision:Boolean=false)=panelSent || observedPanel?.let {
        if (vision) it.identity==page.identity && PickerTouch.readable(page)
        else picker!=null || SkuEntry.reviewSheet(page) && CandidateBinding.sameEntryProduct(it,page)
    }==true
    var blocked=false
        private set
    var moves=0
    var picker:PickerSession?=null
    var soughtSpecs=false
    var soughtShop=false
    var shopEvidence:Pair<ComparePage,String>?=null
    var optionTap:OptionTap?=null
    /** Set only when a platform check (JD 安全验证) interrupted this candidate's own tap. */
    var checkBlocked=false
        private set
    fun block() {
        cancelLanding()
        blocked=true
        checkBlocked=false
    }
    fun blockForCheck() {
        block()
        checkBlocked=true
    }
    /** After the user passed the check: allow a read-only continuation of the tap already sent.
     * Never a permission to tap again; a block for any other reason stays. */
    fun passedCheck():Boolean {
        if (!blocked || !checkBlocked || !detailSent || hasPanel) return false
        blocked=false
        checkBlocked=false
        return true
    }
    fun reset() {
        cancelLanding()
        sentRevision=-1
        detailSent=false
        panelSent=false
        observedPanel=null
        blocked=false
        checkBlocked=false
        moves=0
        picker=null
        soughtSpecs=false
        soughtShop=false
        shopEvidence=null
    }
    fun accepted(op:ReadAction,site:Store?=null,window:Int=-1,revision:Int=-1) {
        when(op) {
            ReadAction.DETAIL -> detailSent=true
            ReadAction.PANEL -> panelSent=true
            else -> error("Not a candidate visit")
        }
        sentRevision=revision
        landing=if (site!=null && window>=0 && !blocked)
            uptime?.invoke()?.let { Landing(site,op,it,window) } else null
    }
    fun cancelLanding() { landing=null; optionTap=null }

    fun readingDetail(page:ComparePage) {
        val t=landing ?: return
        if (t.pendingDetail) verifyLanding(page)
        if (t.op!=ReadAction.DETAIL || t.stale || page.pkg!=t.site.pkg || t.window!=page.window ||
            !t.destination || page.sheet || page.isCartSurface()) return cancelLanding()
        t.recognized=true
    }

    // Some detail views emit another zero after the final layout pixel.
    // Only extend a confirmed, passive detail read. Never renew its deadline.
    fun extraLayout(window:Int,dy:Int,eventAt:Long,now:Long):Boolean {
        val t=landing ?: return false
        if (t.op!=ReadAction.DETAIL || !t.destination || t.stale || t.window!=window ||
            now-t.start !in 0..3200L || now-eventAt !in 0..300L || eventAt<t.last ||
            t.extraLayouts>=3 || !t.recognized && t.refreshAt==null) return false
        if (dy!=0 && (dy !in -1..1 || t.shifts!=0 || eventAt-t.last<250)) return false
        if (dy!=0) t.shifts++
        t.extraLayouts++
        t.last=eventAt
        t.deferred=true
        return true
    }

    // A new window ID alone is no evidence that a product was opened.
    fun destination(site:Store?,window:Int,name:String?,eventAt:Long) {
        optionTap?.let { if (site!=Store.JD || it.window!=window) it.stale=true }
        val t=landing ?: return
        if (eventAt<t.start) return
        val activity=name?.substringAfterLast('.')
        val matches=when (t.op) {
            ReadAction.DETAIL -> when (t.site) {
                Store.JD -> activity=="ProductDetailActivity"
                Store.TB,Store.TM -> activity=="DetailActivity" || activity=="DetailCoreActivity"
            }
            ReadAction.PANEL -> activity=="SkuActivity" || activity=="SkuDialog" ||
                t.site!=Store.JD && activity=="TBXSkuActivity"
            else -> false
        }
        if (t.stale || site!=t.site || window<0 || eventAt<t.last || t.pendingDetail && t.window!=window ||
            !t.destination && !t.initial(eventAt) || t.destination && window!=t.window ||
            !matches && (window!=t.window || activity?.endsWith("Activity")==true ||
                activity?.endsWith("Dialog")==true || activity=="PopupWindow")) {
            t.stale=true
        } else if (matches) {
            t.window=window
            t.destination=true
            t.last=eventAt
        }
    }

    // A JD item window may emit its first layout before the activity callback.
    // Defer only an initial zero from the foreground root. The pending detail
    // read must independently establish what actually opened in that window.
    fun pendingDetailLayout(window:Int,eventAt:Long,now:Long,foreground:()->Boolean):Boolean {
        val t=landing ?: return false
        if (t.site!=Store.JD || t.op!=ReadAction.DETAIL || t.stale || t.destination || t.pendingDetail ||
            window<0 || window==t.window || !t.initial(now) || eventAt<t.last || now-eventAt !in 0..250L ||
            !foreground()) return false
        t.pendingDetail=true
        t.window=window
        t.deferred=true
        return true
    }

    fun passive(site:Store,window:Int,eventAt:Long,now:Long,passiveInput:Boolean):Boolean {
        val t=landing ?: return false
        // Some detail activities report their first zero-distance layout after
        // the tap animation. Only grant this grace on the confirmed destination.
        val firstLayout=passiveInput && t.destination && t.op==ReadAction.DETAIL && t.refreshAt==null &&
            now-t.start in 0L..1500L && now-eventAt in 0L..300L
        if (t.stale || t.left==0 || site!=t.site || window!=t.window ||
            eventAt !in t.last..now || !t.allows(now) && !firstLayout) {
            cancelLanding()
            return false
        }
        if (t.destination && t.refreshAt==null) t.refreshAt=eventAt
        if (!t.initial(now)) t.deferred=true
        t.last=eventAt
        t.left--
        return true
    }

    // A second layout pass must follow a settled first pass. Both share
    // the initial dispatch deadline. A continuous scroll never qualifies.
    fun layoutShift(window:Int,dy:Int,eventAt:Long,now:Long):Boolean {
        val t=landing ?: return false
        if (t.site!=Store.JD || t.op!=ReadAction.DETAIL || !t.destination || t.window!=window ||
            t.stale || t.refreshAt==null || eventAt !in t.last..now ||
            now-t.start !in 0..2300L || now-eventAt>300) return false
        if (dy==0) {
            if (t.shifts==0 || t.trailingZero || eventAt-t.last>650) return false
            t.trailingZero=true
        } else {
            if (dy !in -2..2 || t.shifts>=2 || t.shifts==1 && !t.trailingZero) return false
            t.shifts++
            t.trailingZero=false
        }
        t.last=eventAt
        t.deferred=true
        return true
    }

    // A late refresh only permits the pending page read to finish. Its window
    // must still be the one validated by the platform's detail/sheet predicate.
    fun verifyLanding(page:ComparePage) {
        val t=landing ?: return
        if (t.deferred && (t.stale || page.window!=t.window || page.pkg!=t.site.pkg))
            throw CompareHold("商品窗口已变化，请核对当前页面后继续","candidate_window_changed")
        if (t.pendingDetail) {
            if (!page.detail || page.protected || page.blocked || page.resultsHeader || page.isCartSurface() ||
                page.jdMainFrame || page.jdSearchHome || page.state.optBoolean("protectedShop") ||
                !page.state.optBoolean("screenReady"))
                throw CompareHold("未确认刚打开的商品详情，请核对后继续","candidate_window_changed")
            t.destination=true
            t.pendingDetail=false
        }
    }
    fun guard() {
        if (blocked) throw CompareHold("已停止打开此候选，请核对平台提示后跳过或结束任务","visit_blocked")
    }
}

/** Called only for TYPE_VIEW_SCROLLED. Clicks, text edits and user takeover
 * still use the normal pause path, which cancels this transition. */
internal fun CompareRun.passiveCandidateRefresh(site:Store?,window:Int,dx:Int,dy:Int,eventAt:Long,now:Long,
                                               stop:ComparePlatformStop?,allowShift:Boolean=false,
                                               foreground:()->Boolean={false}):Boolean {
    if (step!=CompareStep.NEXT || candidate==null || current!=target || site!=target ||
        stop!=null || visit.blocked || interrupted || pause.isNotEmpty() || visit.sentRevision!=revision ||
        written || replay?.locked==true || !replay?.pending.isNullOrEmpty() ||
        dx!=0 || dy!=0 && !(allowShift && (site==Store.JD && dy in -2..2 || visionPicker && dy in -1..1))) {
        visit.cancelLanding()
        return false
    }
    if (allowShift && visit.layoutShift(window,dy,eventAt,now)) return true
    if (allowShift && visionPicker && visit.extraLayout(window,dy,eventAt,now)) return true
    if (allowShift && visionPicker && dy==0 && site==Store.JD && !visit.hasPanel)
        visit.pendingDetailLayout(window,eventAt,now,foreground)
    if (dy==0) return visit.passive(target,window,eventAt,now,allowShift)
    visit.cancelLanding()
    return false
}

/** A completed visual option tap may be followed by one automatic JD layout.
 * It only requests fresh evidence. It neither acknowledges the selection nor
 * forgives another scroll, input, or a different window. */
internal class OptionTap(val window:Int,val frame:Long,val candidate:Int,val revision:Int,val completed:Long) {
    var stale=false
    var shifted=false
        private set

    fun bound(run:CompareRun):Boolean {
        val picker=run.visit.picker ?: return false
        return !stale && run.tapReview && run.current==Store.JD && run.target==Store.JD &&
            run.step==CompareStep.NEXT && run.revision==revision && run.candidate?.optInt("id")==candidate &&
            run.visit.hasPanel && !run.visit.blocked && !run.written && !run.interrupted && run.pause.isEmpty() &&
            run.replay?.locked==false && run.replay?.pickerPending==false && run.replay?.pending.isNullOrEmpty() &&
            picker.window==window && picker.beforeTap?.page?.frame==frame && picker.previousTap.isNotEmpty() &&
            picker.retryableTap
    }

    fun reflow(run:CompareRun,window:Int,dx:Int,dy:Int,eventAt:Long,received:Long):Boolean {
        if (shifted || window!=this.window || !bound(run) || dx!=0 || dy>=0 ||
            eventAt-completed !in 0..340L || received-eventAt !in 0..200L || received-completed>480L) return false
        val before=run.visit.picker?.beforeTap ?: return false
        if (dy < -before.page.height/8) return false
        shifted=true
        return true
    }
}

/** The run mutex serializes owners. The platform is derived from the current
 * phase, not supplied by a model. App-level window checks and server receipts
 * remain mandatory at the actual dispatch point. */
internal class ComparisonDevice(private val run:CompareRun, private val port:ComparePort):ComparePort by port {
    private fun requireSite(site:Store) {
        if (run.current!=site || run.pause.isNotBlank() || run.interrupted)
            throw CompareHold("比价已暂停或操作平台已改变")
        if (run.candidate!=null) run.visit.guard()
    }
    // A response is usable only by the owner of the observation. No model tool
    // maps directly to taps, text input, an authorization or a write receipt.
    fun validateDecision(key:Pair<String,Int>,step:CompareStep,revision:Int,action:String,
                         offered:Boolean,retry:Boolean):Boolean {
        val (stage,id)=key
        requireSite(if (stage=="selection") run.source else run.target)
        val valid=run.step==step && run.revision==revision && run.replay?.locked==false &&
            run.replay?.pending.isNullOrEmpty() &&
            !run.written && (run.candidate?.getInt("id") ?: 0)==id
        val permitted=when (stage) {
            "selection" -> step==CompareStep.CART_SOURCE && if (retry)
                action.isEmpty() || offered && action=="READ_TITLE" else action=="CONFIRM"
            "rank" -> step in setOf(CompareStep.COLLECT,CompareStep.RANK) &&
                (action=="INSPECT" || offered && step==CompareStep.COLLECT && action=="MORE" ||
                    run.checkRankOcclusion && action=="RECAPTURE" && key !in run.observations)
            "panel" -> step==CompareStep.PANEL && id>0 &&
                (action=="EVALUATE" || offered && action=="READ_VISUAL")
            else -> false
        }
        if (!valid || !permitted) throw CompareHold("本次判断与当前步骤不符，已暂停","decision_changed")
        return action in setOf("READ_TITLE","MORE","READ_VISUAL","RECAPTURE")
    }

    override suspend fun launchSearchHome(store:Store) {
        requireSite(store)
        check(store==run.target && run.step==CompareStep.OPEN)
        port.launchSearchHome(store)
    }
    override suspend fun launchSearchLink(store:Store, url:String):Boolean {
        requireSite(store)
        check(store==run.target && run.step==CompareStep.OPEN)
        return port.launchSearchLink(store,url)
    }
    override suspend fun launch(store:Store) {
        requireSite(store)
        port.launch(store)
    }
    override suspend fun waitPage(store:Store,ready:(ComparePage)->Boolean):ComparePage {
        val page=port.waitPage(store,ready)
        if (run.step==CompareStep.NEXT) {
            requireSite(store)
            run.visit.verifyLanding(page)
        }
        return page
    }
    override suspend fun back(site:Store) {
        requireSite(site)
        port.back(site)
    }
    override suspend fun tapDetailAdd(site:Store,old:ComparePage,label:Cell,accepted:()->Unit):Boolean {
        requireSite(site)
        val v=run.visit
        if (!run.panelScan || !run.allowPlainPicker || !v.detailSent || v.hasPanel || run.candidate==null ||
            site!=run.target || run.step!=CompareStep.NEXT || run.written || run.replay?.locked!=false ||
            run.replay?.pickerPending!=false || !run.replay?.pending.isNullOrEmpty() ||
            !SkuEntry.safeImageTarget(old,label) || !SkuEntry.imageEntry(old) ||
            old.sheet && !old.inlineSpecs && !run.imageMatch) return false
        return port.tapDetailAdd(site,old,label) {
            v.accepted(ReadAction.PANEL,site,old.window,run.revision)
            accepted()
        }
    }

    override suspend fun readPicker(site:Store,p:ComparePage):PickerFrame? {
        requireSite(site)
        if (site!=run.target || !run.visualPicker || !run.visit.canReadPanel(p,run.visionPicker)) return null
        val receipt=run.visit.optionTap
        if (receipt?.shifted!=true) {
            run.visit.optionTap=null
            return port.readPicker(site,p)
        }
        fun moving():Nothing=throw CompareHold("规格画面仍在变化，请停稳后继续核对","panel_moving")
        fun checkPage(page:ComparePage) {
            requireSite(site)
            if (!receipt.bound(run) || page.window!=receipt.window || !PickerTouch.readable(page) ||
                page.pkg!=site.pkg || page.state.optBoolean("protectedShop")) moving()
        }
        checkPage(p)
        val first=port.readPicker(site,p) ?: moving()
        delay(150)
        val current=port.next(site)
        checkPage(current)
        val second=port.readPicker(site,current) ?: moving()
        if (run.visit.optionTap!==receipt || !receipt.bound(run) || p.identity!=first.page.identity ||
            current.identity!=second.page.identity ||
            !first.sameVisionContent(second) || !first.acceptsQuantity(run.qty) || !second.acceptsQuantity(run.qty))
            moving()
        run.visit.optionTap=null
        return second
    }
    override suspend fun movePicker(site:Store,move:PickerMove):Boolean {
        requireSite(site)
        if (site!=run.target || !run.visualPicker || !run.visit.panelSent && run.visit.picker==null ||
            run.step !in setOf(CompareStep.NEXT,CompareStep.RESTORE) ||
            run.replay?.locked!=false || run.written || run.replay?.pickerPending!=false) return false
        // Never let a model region become a generic tap tool, or replay it as a
        // legacy numbered option. Final writes go exclusively through addOne.
        val modelAction=move.touch!=null || move.visualMotion
        if (run.visionPicker!=modelAction) return false
        if (modelAction && (run.step!=CompareStep.NEXT || run.visit.picker?.window!=move.before.page.window ||
                run.candidate==null || run.pause.isNotBlank() || run.interrupted || run.visit.blocked ||
                !run.replay?.pending.isNullOrEmpty() || move.visualMotion!=(move.motion!=null) ||
                move.visualMotion==(move.touch!=null) || move.motion?.expand!=null)) return false
        run.visit.optionTap=null
        val revision=run.revision
        val candidate=run.candidate?.optInt("id")
        val sent=port.movePicker(site,move)
        if (sent && move.dispatched==true && move.touch?.expand==false && site==Store.JD &&
            run.tapReview && candidate!=null && run.revision==revision && run.pause.isEmpty() && !run.interrupted) {
            run.visit.uptime?.invoke()?.let { now ->
                run.visit.optionTap=OptionTap(move.before.page.window,move.before.page.frame,candidate,revision,now)
            }
        }
        return sent
    }
    override suspend fun closeAddResult(site:Store,old:ComparePage) {
        requireSite(site)
        check(site==Store.JD && site==run.target && run.step==CompareStep.RECONCILE &&
            run.replay?.let { it.pending.isNotEmpty() && it.kind=="add" && it.resultDismissed }==true)
        port.closeAddResult(site,old)
    }
    override suspend fun closeCartSheet(site:Store,old:ComparePage) {
        requireSite(site)
        check(site==run.target && run.step in setOf(CompareStep.INVENTORY,CompareStep.RECONCILE))
        port.closeCartSheet(site,old)
    }
    override suspend fun act(site:Store,old:ComparePage,op:ReadAction,n:JSONObject?,q:String):Boolean {
        requireSite(site)
        if (op==ReadAction.DETAIL || op==ReadAction.PANEL && run.step==CompareStep.NEXT)
            error("Candidate taps require a receipt")
        if (op==ReadAction.CLAIM_COUPON && (!run.couponClaim || site!=Store.JD || run.target!=Store.JD ||
                run.candidate==null || !run.visit.detailSent || run.written || old.window in run.claimedCoupons ||
                run.step !in setOf(CompareStep.NEXT,CompareStep.PANEL))) return false
        if (op==ReadAction.PANEL && n!=null && ComparePage.unsafe.containsMatchIn(SkuEntry.caption(old,n)) &&
            (!run.cartVision || site!=run.target || run.step!=CompareStep.RESTORE || run.replay?.viaPicker!=true ||
                run.replay?.locked!=false || run.written || SkuEntry.picker(old)!==n)) return false
        if (op==ReadAction.PANEL && n!=null && old.allowPlainPicker && SkuEntry.addControl(old,n)) {
            val replay=run.replay ?: return false
            if (!run.allowPlainPicker || !replay.plainPicker || replay.pickerPending ||
                run.step!=CompareStep.RESTORE || !replay.canAdd || SkuEntry.picker(old)!==n) return false
            return port.dispatchVisit(site,old,op,n) { replay.pickerSent() }
        }
        return port.act(site,old,op,n,q)
    }
    override suspend fun navigate(site:Store,p:ComparePage,op:ReadAction,node:JSONObject,accepted:()->Unit):Boolean {
        requireSite(site)
        val state=run.searchState
        if (site!=run.target || run.step!=CompareStep.SEARCH || !(run.navigationPlan || run.platformPlan) ||
            !state.recoveryDone ||
            !state.requireHome || state.entrySent || state.types>0 || state.submitted || state.readBack ||
            run.replay?.locked!=false || !run.replay?.pending.isNullOrEmpty() || run.written ||
            SearchBinding.node(p,op)!==node) return false
        return port.navigate(site,p,op,node,accepted)
    }
    override suspend fun jdLandingFrame(immediate:Boolean):ComparePage {
        requireVisualSearch(Store.JD,null)
        return port.jdLandingFrame(immediate)
    }

    override suspend fun readJdSearch(page:ComparePage?,window:Int):JdSearchRead? {
        requireVisualSearch(Store.JD,page)
        if (window<0 || page!=null && (window!=page.window || !JdSearchEvidence.canRead(page))) return null
        return port.readJdSearch(page,window).also { requireVisualSearch(Store.JD,page) }
    }

    private fun requireVisualSearch(site:Store,p:ComparePage?) {
        requireSite(site)
        val s=run.searchState
        if (!run.platformPlan || run.step!=CompareStep.SEARCH || site!=run.target || p!=null && p.pkg!=site.pkg ||
            !s.requireHome || s.entrySent || s.readBack || s.types>0 || s.submitted ||
            run.replay?.locked!=false || !run.replay?.pending.isNullOrEmpty() || run.written)
            throw CompareHold("搜索状态已变化，未使用截图定位","visual_stale")
    }

    override suspend fun searchHeader(site:Store,p:ComparePage,results:Boolean,q:String):ByteArray? {
        requireSite(site)
        val state=run.searchState
        if (site!=run.target || p.pkg!=site.pkg || !run.platformPlan || state.requireHome ||
            run.step !in setOf(CompareStep.SEARCH,CompareStep.COLLECT) || results!=state.submitted ||
            q!=run.activeQuery || run.written || run.replay?.locked!=false ||
            !run.replay?.pending.isNullOrEmpty()) throw CompareHold("搜索状态已变化","visual_stale")
        return port.searchHeader(site,p,results,q)
    }

    override suspend fun submitSearch(site:Store,page:ComparePage,op:ReadAction,q:String,accepted:()->Unit):Boolean {
        requireSite(site)
        check(site==run.target && run.step==CompareStep.SEARCH && run.searchState.readBack &&
            op in setOf(ReadAction.SUBMIT,ReadAction.IME) && q==run.activeQuery)
        return port.submitSearch(site,page,op,q,accepted)
    }

    override suspend fun inspectSearch(site:Store,p:ComparePage):SearchVisual? {
        requireVisualSearch(site,p)
        return port.inspectSearch(site,p)
    }

    override suspend fun openVisual(site:Store,p:ComparePage,visual:SearchVisual,accepted:()->Unit):Boolean {
        requireVisualSearch(site,p)
        return visual.canOpen && port.openVisual(site,p,visual,accepted)
    }

    override suspend fun openCart(site:Store,page:ComparePage,entry:JSONObject,accepted:()->Unit):Boolean {
        requireSite(site)
        check(site==run.target && run.step in setOf(CompareStep.INVENTORY,CompareStep.RECONCILE))
        return port.openCart(site,page,entry,accepted)
    }
    override suspend fun openSearch(site:Store,page:ComparePage,entry:JSONObject,q:String,accepted:()->Unit):Boolean {
        requireSite(site)
        check(site==run.target && run.step==CompareStep.SEARCH)
        return port.openSearch(site,page,entry,q,accepted)
    }
    override suspend fun dispatchVisit(site:Store,old:ComparePage,op:ReadAction,node:JSONObject,accepted:()->Unit):Boolean {
        requireSite(site)
        val v=run.visit
        if (site!=run.target || run.step!=CompareStep.NEXT || run.candidate==null ||
            when (op) {
                ReadAction.DETAIL -> v.detailSent
                ReadAction.PANEL -> !v.detailSent || v.hasPanel
                else -> true
            }) throw CompareHold("候选已打开或不再有效，请核对当前页面","visit_sent")
        if (op==ReadAction.PANEL && ComparePage.unsafe.containsMatchIn(SkuEntry.caption(old,node)) &&
            (!run.cartVision || run.replay?.locked!=false || run.written || SkuEntry.picker(old)!==node)) return false
        if (op==ReadAction.PANEL && old.allowPlainPicker && !run.allowPlainPicker) return false
        return port.dispatchVisit(site,old,op,node) {
            v.accepted(op,site,old.window,run.revision)
            accepted()
        }
    }
    override suspend fun addOne(site:Store,target:CartTarget,sheet:ReplaySheet):Boolean {
        requireSite(site)
        val r=run.replay ?: return false
        if (site!=run.target || !r.canAdd || r.pending.isBlank() || r.kind!="add") return false
        if (run.visionPicker && (sheet.visual?.visionSelection.isNullOrEmpty() ||
                sheet.visual?.visionSelection!=sheet.selected || r.visual?.revision!=run.revision ||
                !r.inPlace || !r.viaPicker || r.visual?.chosen?.visionSelection!=sheet.selected)) return false
        return port.addOne(site,target,sheet)
    }
    override suspend fun checkOne(site:Store,target:CartTarget,mark:CartMark):Boolean {
        requireSite(site)
        val r=run.replay ?: return false
        if (site!=run.target || !r.check || !r.verified || r.pending.isBlank() || r.kind!="check") return false
        return port.checkOne(site,target,mark)
    }
}
