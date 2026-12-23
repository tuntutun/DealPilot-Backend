package com.dealpilot.mobile

import org.json.JSONArray
import org.json.JSONObject

/** These are the only actions the planner can request. It has no tap, arbitrary
 * text, package launch, permission or shopping mutation primitive. */
internal enum class PlatformTool {
    WAIT, HOME, DISMISS_AD, RETURN, LEAVE_DETAIL, OPEN_SEARCH, INSPECT_SEARCH, OPEN_VISUAL,
    FOCUS, TYPE, SUBMIT, IME, READ_RESULTS, SCROLL, RANK, STOP
}

internal enum class ToolOutcome {
    SENT, REJECTED, CHANGED, UNCHANGED, UNAVAILABLE, VERIFIED, MISMATCH, TIMEOUT,
    BLOCKED, READ, NO_PROGRESS, VISUAL_BOUND, VISUAL_UNCERTAIN, EMPTY, STRONG_CARD, MORE, NEW_CARDS
}

/** Per-run receipts survive a pause. Plans, screenshots and node handles do not. */
internal class PlatformMemory {
    var turns=0
    var screens=0
    var scrolls=0
    var awaitingBatch=false
    var homeSent=false
    var backSent=false
    var focused=false
    var inspections=0
    var blockedScroll=false
    private val recent=ArrayDeque<Pair<PlatformTool,ToolOutcome>>()
    fun remember(tool:PlatformTool,outcome:ToolOutcome) {
        if (recent.size>=8) recent.removeFirst()
        recent.addLast(tool to outcome)
    }
    fun history()=JSONArray(recent.map { (tool,outcome) ->
        JSONObject().put("tool",tool.name).put("outcome",outcome.name)
    })
}

internal class PlatformObservation(val page:ComparePage) {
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

/** Each prefix is provisional. The first tool must be available now, and
 * the executor rechecks every later tool against a new independent frame. */
internal class PlatformPlanner(private val session:ComparisonSession) {
    private val run=session.run
    private val memory=run.platformMemory
    val exhausted get()=memory.turns>=5 || run.calls>=10

    suspend fun plan(observation:PlatformObservation,visual:SearchVisual?):List<PlatformTool> {
        if (exhausted) throw CompareExit("本轮搜索已达识别上限，已停止，请重新比价")
        val images=JSONArray()
        if (visual!=null) images.put(session.ui.encode(visual.crop))
        val before=run.calls
        val revision=run.revision
        val step=run.step
        val started=System.nanoTime()
        memory.turns++
        val answer=session.request("compare_vision",run.token().put("stage","platform")
            .put("context",observation.context(memory)).put("crops",images))
        fun reject():Nothing=throw CompareHold("搜索计划与页面不符，已停止操作","invalid_plan")
        if (revision!=run.revision || step!=run.step || run.interrupted || run.pause.isNotEmpty() ||
            run.current!=run.target || !answer.optBoolean("ok") || answer.optString("task")!=run.id ||
            answer.optInt("revision",-1)!=revision || answer.optInt("protocol")!=2) reject()
        val calls=answer.optInt("calls",-1)
        if (calls!=before+1 || calls !in run.calls..11 || answer.optInt("platformCalls",-1)!=memory.turns) reject()
        run.calls=calls
        val assessment=answer.optString("assessment")
        if (assessment !in setOf("NAVIGATE","SEARCH","VERIFY","REOBSERVE","RECOVER","COLLECT","STOP")) reject()
        val list=answer.optJSONArray("plan") ?: reject()
        if (list.length() !in 1..5) reject()
        val plan=(0 until list.length()).map { index ->
            PlatformTool.entries.singleOrNull { it.name==list.opt(index) } ?: reject()
        }
        if (plan.first() !in observation.tools || plan.distinct().size!=plan.size ||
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
