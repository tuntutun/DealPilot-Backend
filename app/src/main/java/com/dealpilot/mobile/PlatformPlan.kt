package com.dealpilot.mobile

import org.json.JSONArray
import org.json.JSONObject

/** These are the only actions the planner can request. It has no tap, arbitrary
 * text, package launch, permission or shopping mutation primitive. */
internal enum class PlatformTool {
    WAIT, HOME, DISMISS_AD, RETURN, LEAVE_DETAIL, OPEN_SEARCH, INSPECT_SEARCH, OPEN_VISUAL,
    FOCUS, TYPE, SUBMIT, IME, READ_RESULTS, SCROLL, RANK, STOP, READ_SKU, CLAIM_COUPON
}

internal enum class ToolOutcome {
    SENT, REJECTED, CHANGED, UNCHANGED, UNAVAILABLE, VERIFIED, MISMATCH, TIMEOUT,
    BLOCKED, READ, NO_PROGRESS, VISUAL_BOUND, VISUAL_UNCERTAIN, EMPTY, STRONG_CARD, MORE, NEW_CARDS
}

/** Per-run receipts survive a pause. Plans, screenshots and node handles do not. */
internal class PlatformMemory {
    // Remember acceptance, not a plan or a node. SourceProduct is immutable and task-specific.
    var submission:SourceProduct?=null
    var headerMisses=0
    var turns=0
    var screens=0
    var scrolls=0
    var awaitingBatch=false
    // Only a scroll receipt survives a pause. Never reuse the previous header verdict.
    var taobaoScrollWindow:Int?=null
    var revealedTaobaoHeader=false
    var homeSent=false
    var backSent=false
    var focused=false
    var inspections=0
    var blockedScroll=false
    // A resume creates a new loop, but is still the same search. Never
    // replenish its pre-dispatch retries or retain any target handles.
    val rejections=mutableMapOf<PlatformTool,Int>()
    private val recent=ArrayDeque<Pair<PlatformTool,ToolOutcome>>()
    fun remember(tool:PlatformTool,outcome:ToolOutcome) {
        if (recent.size>=8) recent.removeFirst()
        recent.addLast(tool to outcome)
    }
    fun history()=JSONArray(recent.map { (tool,outcome) ->
        JSONObject().put("tool",tool.name).put("outcome",outcome.name)
    })
}

internal class PlatformObservation(val page:ComparePage,val popupCandidate:Int?=null) {
    var surface="UNKNOWN"
    val facts=linkedSetOf<String>()
    val tools=linkedSetOf<PlatformTool>()
    fun add(tool:PlatformTool, fact:String?=null) {
        tools.add(tool)
        if (fact!=null) facts.add(fact)
    }
    fun context(memory:PlatformMemory)=JSONObject().put("surface",surface)
        .put("facts",JSONArray(facts.toList())).put("tools",JSONArray(tools.map { it.name }))
        .put("history",memory.history())
}

/** Only server-validated enum values may be echoed to a new observation. */
internal enum class PlanIssue {
    FORMAT, ASSESSMENT, LENGTH, UNKNOWN_TOOL, DUPLICATE, FIRST_UNAVAILABLE,
    STOP_MISMATCH, VISUAL_ORDER, TERMINAL_ORDER, DOUBLE_OPEN, DOUBLE_SUBMIT
}

internal fun JSONObject.platformIssue():PlanIssue? {
    if (optBoolean("ok",true) || optString("error")!="model" || optString("issue")!="plan") return null
    return PlanIssue.entries.singleOrNull { it.name==optString("planError") }
}

/** Each prefix is provisional. The first tool must be available now, and
 * the executor rechecks every later tool against a new independent frame. */
internal class PlatformPlanner(private val session:ComparisonSession) {
    private val run=session.run
    private val memory=run.platformMemory
    val exhausted get()=memory.turns>=5 || run.calls>=run.stageLimit("platform")-1

    private var correction:PlanIssue?=null
    private var corrected=false

    /** A null result requests exactly one new observation. No failed plan survives. */
    suspend fun plan(observation:PlatformObservation,visual:SearchVisual?):List<PlatformTool>? {
        if (exhausted) throw CompareExit("本轮搜索已达识别上限，已停止，请重新比价")
        val images=JSONArray()
        if (visual!=null) images.put(session.ui.encode(visual.crop))
        val header="SEARCH_HEADER" in observation.facts
        if (header) check(visual!=null && !visual.canOpen && observation.surface in setOf("EDITOR","RESULTS"))
        val before=run.calls
        val revision=run.revision
        val step=run.step
        val started=System.nanoTime()
        memory.turns++
        val context=observation.context(memory)
        val popup=observation.popupCandidate!=null
        if (popup) {
            check(run.popupPlan && observation.surface=="POPUP" && visual==null)
            context.put("candidate",observation.popupCandidate)
        }
        correction?.let { context.put("planError",it.name) }
        val details="turn="+memory.turns+" surface="+observation.surface
        session.log("platform offer "+details+" tools="+observation.tools.joinToString(",")+" images="+images.length())
        session.log("platform facts turn="+memory.turns+" flags="+observation.facts.joinToString(",")+
            " retry="+(correction?.name ?: "none"))
        val answer=session.request("compare_vision",run.token().put("stage",if (popup) "popup" else "platform")
            .put("context",context).put("crops",images).apply { if (run.cartVision) put("cartVision",1) })
        fun reject():Nothing=throw CompareHold(if (popup) "弹窗已变化，未执行操作" else "搜索计划与页面不符，已停止操作","invalid_plan")
        if (revision!=run.revision || step!=run.step || run.interrupted || run.pause.isNotEmpty() ||
            run.current!=run.target || answer.optString("task")!=run.id ||
            answer.optInt("revision",-1)!=revision || answer.optInt("protocol")!=2) reject()
        val calls=answer.optInt("calls",-1)
        if (calls!=before+1 || calls !in run.calls..run.callLimit || answer.optInt("platformCalls",-1)!=memory.turns) reject()
        run.calls=calls
        if (!answer.optBoolean("ok")) {
            val issue=answer.platformIssue() ?: reject()
            val retry=!corrected && !exhausted && run.clock.remaining>8000
            session.log("platform denied "+details+" reason="+issue.name+" retry="+retry)
            if (!retry) {
                if (exhausted) throw CompareExit("本轮搜索已达识别上限，已停止，请重新比价")
                throw CompareHold(if (popup) "请核对京东弹窗后继续" else "搜索计划与当前页面不符，请核对后继续","plan_unavailable")
            }
            corrected=true
            correction=issue
            return null
        }
        correction=null
        val assessment=answer.optString("assessment")
        if (assessment !in setOf("NAVIGATE","SEARCH","VERIFY","REOBSERVE","RECOVER","COLLECT","STOP")) reject()
        if (popup && assessment !in setOf("VERIFY","REOBSERVE","RECOVER","STOP")) reject()
        val list=answer.optJSONArray("plan") ?: reject()
        if (list.length() !in 1..5 || (popup || header) && list.length()!=1) reject()
        val plan=(0 until list.length()).map { index ->
            PlatformTool.entries.singleOrNull { it.name==list.opt(index) } ?: reject()
        }
        if (!popup && (PlatformTool.READ_SKU in plan || PlatformTool.CLAIM_COUPON in plan) ||
            plan.first() !in observation.tools || plan.distinct().size!=plan.size ||
            PlatformTool.STOP in plan && plan.size!=1 ||
            (assessment=="STOP")!=(plan.first()==PlatformTool.STOP) ||
            plan.drop(1).contains(PlatformTool.OPEN_VISUAL) ||
            plan.dropLast(1).any { it in setOf(PlatformTool.STOP,PlatformTool.INSPECT_SEARCH,PlatformTool.RANK) } ||
            plan.count { it==PlatformTool.SUBMIT || it==PlatformTool.IME }>1 ||
            plan.count { it==PlatformTool.OPEN_SEARCH || it==PlatformTool.OPEN_VISUAL }>1) reject()
        session.log("platform turn="+memory.turns+" surface="+observation.surface+" assessment="+assessment+
            " plan="+plan.joinToString(",")+" ms="+(System.nanoTime()-started)/1_000_000)
        return plan
    }
}
