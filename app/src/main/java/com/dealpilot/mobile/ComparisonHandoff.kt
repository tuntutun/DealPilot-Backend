package com.dealpilot.mobile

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
                s.specs().toList(),run.unit,s.optBoolean("modelKnown") && !s.optBoolean("needsEvidence"),
                run.first,run.id,run.source,run.revision,run.reference)
        }
    }
}

/** Persists across user pauses. A dispatched tap is never an instruction to tap again. */
internal class CandidateVisit {
    var detailSent=false
        private set
    var panelSent=false
        private set
    var blocked=false
        private set
    var moves=0
    fun block() { blocked=true }
    fun reset() {
        detailSent=false
        panelSent=false
        blocked=false
        moves=0
    }
    fun accepted(op:ReadAction) {
        when(op) {
            ReadAction.DETAIL -> detailSent=true
            ReadAction.PANEL -> panelSent=true
            else -> error("Not a candidate visit")
        }
    }
    fun guard() {
        if (blocked) throw CompareHold("已停止打开此候选，请核对平台提示后跳过或结束任务","visit_blocked")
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
    override suspend fun launch(store:Store) {
        requireSite(store)
        port.launch(store)
    }
    override suspend fun back(site:Store) {
        requireSite(site)
        port.back(site)
    }
    override suspend fun act(site:Store,old:ComparePage,op:ReadAction,n:JSONObject?,q:String):Boolean {
        requireSite(site)
        if (op==ReadAction.DETAIL || op==ReadAction.PANEL && run.step==CompareStep.NEXT)
            error("Candidate taps require a receipt")
        return port.act(site,old,op,n,q)
    }
    override suspend fun dispatchVisit(site:Store,old:ComparePage,op:ReadAction,node:JSONObject,accepted:()->Unit):Boolean {
        requireSite(site)
        val v=run.visit
        if (site!=run.target || run.step!=CompareStep.NEXT || run.candidate==null ||
            when (op) {
                ReadAction.DETAIL -> v.detailSent
                ReadAction.PANEL -> !v.detailSent || v.panelSent
                else -> true
            }) throw CompareHold("候选已打开或不再有效，请核对当前页面","visit_sent")
        return port.dispatchVisit(site,old,op,node) {
            v.accepted(op)
            accepted()
        }
    }
    override suspend fun addOne(site:Store,target:CartTarget,sheet:ReplaySheet):Boolean {
        requireSite(site)
        val r=run.replay ?: return false
        if (site!=run.target || !r.canAdd || r.pending.isBlank() || r.kind!="add") return false
        return port.addOne(site,target,sheet)
    }
    override suspend fun checkOne(site:Store,target:CartTarget,mark:CartMark):Boolean {
        requireSite(site)
        val r=run.replay ?: return false
        if (site!=run.target || !r.check || !r.verified || r.pending.isBlank() || r.kind!="check") return false
        return port.checkOne(site,target,mark)
    }
}
