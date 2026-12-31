package com.dealpilot.mobile

import org.json.JSONArray
import org.json.JSONObject

internal val comparisonId = Regex("[0-9a-f]{32}")
internal fun storeOf(code:String) = Store.entries.firstOrNull { it.code == code }
internal val CompareStep.stage: Int get() = when (this) {
    CompareStep.START, CompareStep.READ, CompareStep.SOURCE_CART, CompareStep.CART_SOURCE,
    CompareStep.CART_SOURCE_TOTAL, CompareStep.CONFIRM_SOURCE -> 0
    CompareStep.OPEN, CompareStep.SEARCH, CompareStep.COLLECT, CompareStep.RANK -> 1
    CompareStep.NEXT, CompareStep.PANEL -> 2
    CompareStep.INVENTORY, CompareStep.RESTORE, CompareStep.RECONCILE -> 3
    else -> 4
}

private fun Quote.row() = JSONObject().put("cents",cents).put("time",time).put("name",target.item)
    .put("shop",target.shop).put("specs",JSONArray(target.specs)).put("qty",target.qty)

internal fun JSONObject.savedQuote(key:String): Quote? {
    val q = optJSONObject(key) ?: return null
    if (q.optLong("cents")<=0 || q.optLong("time")<=0 || q.optInt("qty")<=0) return null
    return Quote(CartTarget(q.optString("shop"),q.optString("name"),q.specs(),q.getInt("qty")),
        q.getLong("cents"),q.getLong("time"))
}

// Compare the same cart row after a restart. Never use this equality check across stores.
internal fun sameSelection(saved:JSONObject, item:JSONObject):Boolean {
    if (saved.optInt("qty") != item.optInt("qty")) return false
    val stamp=saved.optString("rowStamp")
    if (stamp.isNotEmpty() && stamp!=item.optString("rowStamp")) return false
    val key=saved.optString("item").ifBlank { saved.optString("name") }.keyText()
    return (stamp.isNotEmpty() || key.isNotBlank() && key==item.optString("item").ifBlank { item.optString("name") }.keyText()) &&
        saved.specs().isNotEmpty() && saved.specs().map { it.keyText() }.sorted()==item.specs().map { it.keyText() }.sorted()
}

internal fun CompareRun.event(kind:String, title:String, note:String="", at:Long=System.currentTimeMillis()) {
    if (title.isBlank()) return
    val prev = events.lastOrNull()
    if (prev?.optString("title")==title && prev.optString("note")==note && prev.optString("site")==current.code) return
    if (events.size>=80) events.removeFirst()
    val label=when (kind) {
        "model" -> "模型识别"
        "price" -> "核价"
        "candidate" -> "候选"
        "waiting" -> "等待"
        "pause" -> "暂停"
        "resume" -> "继续"
        "interrupt" -> "中断"
        "action","receipt" -> "操作"
        "end" -> "结束"
        "start" -> "开始"
        else -> "进度"
    }
    events.addLast(JSONObject().put("time",at).put("site",current.code).put("kind",label)
        .put("title",title.take(160)).put("note",note.take(240)))
}

// The candidate list and its page identity do not survive a cold restart.
// Persist only whether reopening it could repeat a dispatch. A live run can
// still inspect the existing landing, or clear the visit by skipping it.
internal fun CompareRun.dispatchedVisitPending():Boolean =
    !written && (replay?.pickerPending==true || visit.blocked || ((step==CompareStep.NEXT || step==CompareStep.PANEL) &&
        (visit.detailSent || visit.panelSent) && panel==null && replay?.plan==null))

internal fun CompareRun.checkpoint(): JSONObject {
    val item=selection ?: resumeSelection
    val payload=JSONObject().put("step",step.name).put("seq",++seq)
        .put("reason",pause.ifBlank { status }.take(180)).put("candidate",candidate?.optInt("id") ?: 0)
        .put("visitPending",dispatchedVisitPending())
    if (item!=null) {
        for (key in listOf("name","item","specs","qty","unit","shop")) payload.put(key,item.opt(key))
    }
    first?.let { payload.put("firstCents",it.cents).put("firstAt",it.time) }
    second?.let { payload.put("secondCents",it.cents).put("secondAt",it.time) }
    return payload
}

// Use only the model's explicit correspondence. Missing attributes and different values
// must survive the transition from the picker to the final, shorter cart summary.
private fun CompareRun.specReports() = listOfNotNull(selection,replay?.plan,panel)

internal fun CompareRun.hasSpecGap() = specReports().any { it.optString("specGap").isNotBlank() }

internal fun CompareRun.specNotes(): List<String> = buildList {
    for (report in specReports()) {
        report.optString("specGap").trim().takeIf(String::isNotEmpty)?.let { add(it) }
    }
    for (report in listOfNotNull(panel,replay?.plan)) {
        val pairs=report.optJSONArray("dimensions") ?: continue
        for (i in 0 until pairs.length()) {
            val pair=pairs.optJSONObject(i) ?: continue
            if (pair.optString("verdict")!="different") continue
            val left=pair.optString("source").trim()
            val right=pair.optString("target").trim()
            if (left.isNotBlank() && right.isNotBlank()) add("${source.title} $left · ${target.title} $right")
        }
    }
}.distinct()

internal fun CompareRun.record(state:String, reason:String="", now:Long=System.currentTimeMillis()): JSONObject {
    val item=selection ?: resumeSelection
    val evidence=panel ?: replay?.plan
    val detail=(specNotes()+listOfNotNull("任务 "+id.take(10),evidence?.optString("reason"),evidence?.optString("evidence"),
        secondOpinion?.note,lastSkip,firstNote.takeUnless { it=="待核" },secondNote.takeUnless { it=="待核" }))
        .filter(String::isNotBlank).distinct().joinToString(" · ")
    val effect = replay?.status() ?: if (written) "请核对目标购物车" else "未加购或改勾选"
    return JSONObject().put("id",id).put("started",started).put("updated",now)
        .put("source",source.code).put("target",target.code).put("cartMode",cartMode)
        .put("revision",revision).put("instance",instance).put("seq",seq).put("archived",false)
        .put("written",written).put("status",state).put("step",step.stage).put("phase",step.name)
        .put("visitPending",state in listOf("running","paused","interrupted") && dispatchedVisitPending())
        .put("progress",status).put("reason",reason).put("name",item?.optString("name").orEmpty())
        .put("item",item?.optString("item").orEmpty()).put("rowStamp",rowStamp).put("specs",item?.optJSONArray("specs") ?: JSONArray())
        .put("qty",item?.optInt("qty") ?: 0).put("unit",item?.optString("unit").orEmpty().ifBlank { "件" })
        .put("modelKnown",item?.optBoolean("modelKnown")==true)
        .put("styleConfirmed",item?.opt("styleConfirmed")==true && item.hasSourceIdentity())
        .put("summary",if (state=="done") headline(now) else reason.ifBlank { status })
        .put("detail",detail).put("exact",state=="done" && exact(now)).put("calls",calls).put("effect",effect)
        .put("first",first?.row()).put("second",second?.row()).put("events",JSONArray(events.toList()))
        .put("previousId",previousId)
}

// The WebView only highlights a saving on a completed, verified comparison.
internal fun JSONObject.verifiedSaving():Long? {
    if (optString("status")!="done" || !optBoolean("exact") || !(optBoolean("modelKnown") || optBoolean("styleConfirmed"))) return null
    val a=optJSONObject("first") ?: return null
    val b=optJSONObject("second") ?: return null
    val qty=optInt("qty")
    if (qty<=0 || a.optInt("qty")!=qty || b.optInt("qty")!=qty) return null
    val left=a.optLong("cents")
    val right=b.optLong("cents")
    if (left<=0 || right<=0 || left==right) return null
    return kotlin.math.abs(left-right)
}

internal fun CompareRun.finalState(stopped:Boolean) = when {
    stopped -> "stopped"
    first != null && second != null -> "done"
    first != null || second != null -> "partial"
    else -> "failed"
}

internal fun rejectionMessage(reply:JSONObject):String {
    val task=reply.optString("ownerTask").takeIf { comparisonId.matches(it) }?.take(8).orEmpty()
    return when (reply.optString("error")) {
        "limit" -> reply.optLong("retryAfterMs").takeIf { it>0 }?.let { "已达本机比价次数上限，约 ${(it+59999)/60000} 分钟后再试" }
            ?: "比价服务暂时无法接受本轮任务，请稍后再试"
        "pending" -> "上次操作待确认，请先核对目标购物车"
        else -> when (reply.optString("owner")) {
            "chat" -> "对话选购正在使用手机，请先回 DP 暂停对话"
            "queued" -> "对话选购正在排队，请先回 DP 查看任务列表"
            "offline" -> "手机与服务断开了，连接后再试"
            "pending" -> "上次操作待确认，请核对目标购物车"
            "running","paused","interrupted" -> "上次比价 $task 还没结束，请继续或结束上次比价"
            else -> "暂未确认上次任务状态，请回 DP 查看当前任务"
        }
    }
}

// Older traces have no images or selected specifications. Import only confirmed facts.
internal fun legacyComparison(id:String, lines:Sequence<String>):JSONObject? {
    if (!comparisonId.matches(id)) return null
    val entries=lines.mapNotNull { runCatching { JSONObject(it) }.getOrNull() }
        .filter { it.optString("task")==id && it.optLong("ts")>0 }.take(1200).toList()
    val start=entries.firstOrNull() ?: return null
    val source=storeOf(start.optString("site")) ?: return null
    if (entries.none { it.optString("step") !in listOf("","START") }) return null
    val target=entries.mapNotNull { storeOf(it.optString("site")) }.firstOrNull { it!=source }
    val last=entries.last()
    val event=last.optString("event")
    val finished=event.startsWith("end ")
    val reason=if (finished) event.drop(4) else "原任务已中断，旧记录不能继续"
    val row=JSONObject().put("id",id).put("legacy",true).put("archived",false)
        .put("source",source.code).put("target",target?.code ?: if (source!=Store.JD) "jd" else "")
        .put("started",start.getLong("ts")).put("updated",last.getLong("ts")).put("exact",false)
        .put("name","旧版记录 · 尚未识别商品").put("specs",JSONArray()).put("qty",0).put("unit","件")
        .put("reason",reason).put("progress",reason).put("summary","旧版记录 · 仅保留已核金额")
        .put("detail","旧版记录，商品规格和授权未知").put("effect","未知").put("modelKnown",false)
        .put("step",CompareStep.entries.firstOrNull { it.name==last.optString("step") }?.stage ?: 0)
    val history=JSONArray()
    val quote=Regex("""quote (tb|tm|jd) (\d+) qty=(\d+)""")
    var calls=0
    for (e in entries) {
        val msg=e.optString("event")
        if (msg.startsWith("model ")) calls=maxOf(calls,msg.substringAfter("calls=","").toIntOrNull() ?: 0)
        val result=quote.find(msg)
        val title=when {
            result!=null -> {
                val (site,cents,count)=result.destructured
                val value=cents.toLongOrNull()?.takeIf { it>0 } ?: continue
                val qty=count.toIntOrNull()?.takeIf { it>0 } ?: continue
                row.put(if (site==source.code) "first" else "second",
                    Quote(CartTarget("","",emptyList(),qty),value,e.getLong("ts")).row())
                if (site==source.code) row.put("qty",qty)
                "已核 ¥"+CompareResult.money(value)
            }
            msg.startsWith("pause ") -> msg.drop(6)
            msg.startsWith("end ") -> msg.drop(4)
            else -> continue
        }
        history.put(JSONObject().put("time",e.getLong("ts")).put("site",e.optString("site"))
            .put("title",title).put("kind","legacy").put("note","旧版记录"))
    }
    return row.put("calls",calls).put("events",history).put("status",when {
        !finished -> "interrupted"
        reason=="已结束" -> "stopped"
        row.has("first") && row.has("second") -> "done"
        row.has("first") || row.has("second") -> "partial"
        else -> "failed"
    })
}

internal fun restoreComparison(local:JSONObject?, remote:JSONObject?, clock:CompareClock): CompareRun? {
    val id=(remote?.optString("task") ?: local?.optString("id"))?.takeIf { comparisonId.matches(it) } ?: return null
    val saved=local?.takeIf { it.optString("id")==id }
    val src=storeOf(remote?.optString("source") ?: saved?.optString("source").orEmpty()) ?: return null
    val dst=storeOf(remote?.optString("target") ?: saved?.optString("target").orEmpty()) ?: return null
    if ((src==Store.JD)==(dst==Store.JD)) return null
    val checkpoint=remote?.optJSONObject("checkpoint") ?: JSONObject()
    val cart=remote?.let { it.optString("mode")!="detail" } ?: saved?.optBoolean("cartMode",true) ?: true
    val run=CompareRun(src,dst,clock,emptyList(),0,cart,id,saved?.optLong("started") ?: System.currentTimeMillis())
    run.accepted=true
    run.interrupted=true
    run.revision=remote?.optInt("revision") ?: saved?.optInt("revision") ?: 0
    run.seq=maxOf(saved?.optLong("seq") ?: 0,checkpoint.optLong("seq"))
    run.calls=maxOf(saved?.optInt("calls") ?: 0,remote?.optInt("calls") ?: 0)
    run.step=CompareStep.entries.firstOrNull { it.name==(saved?.optString("phase") ?: checkpoint.optString("step")) }
        ?: if (cart) CompareStep.CART_SOURCE else CompareStep.READ
    run.written=saved?.optBoolean("written")==true || remote?.optBoolean("written")==true
    // Local dispatch/skip receipts are saved between heartbeats, so local
    // wins ties. Older servers do not carry this flag at all.
    val visitState=if (checkpoint.has("visitPending") &&
        (saved==null || !saved.has("visitPending") || checkpoint.optLong("seq")>saved.optLong("seq")))
        checkpoint else saved
    if (!run.written && visitState?.optBoolean("visitPending")==true) run.visit.block()
    run.pause=when {
        run.written -> "上次可能已操作购物车，请先到"+dst.title+"核对后结束，不会重试"
        run.dispatchedVisitPending() -> "上次打开候选后中断，不能重复点击，请结束本次比价"
        else -> "上次比价中断，继续会回"+src.title+"重新核对，自动加购和勾选均已关闭"
    }
    run.status=saved?.optString("progress") ?: checkpoint.optString("reason")
    run.previousId=saved?.optString("previousId").orEmpty()
    saved?.optJSONArray("events")?.objects()?.takeLast(80)?.forEach { run.events.addLast(it) }
    fun usable(o:JSONObject)=o.optInt("qty")>0 && (o.optJSONArray("specs")?.length() ?: 0)>0
    run.resumeSelection=saved?.takeIf(::usable) ?: checkpoint.takeIf(::usable)
    run.rowStamp=saved?.optString("rowStamp").orEmpty()
    fun amount(key:String):Quote? {
        saved?.savedQuote(key)?.let { return it }
        val cents=checkpoint.optLong(key+"Cents")
        val at=checkpoint.optLong(key+"At")
        if (cents<=0 || at<=0) return null
        return Quote(CartTarget("","",emptyList(),checkpoint.optInt("qty")),cents,at)
    }
    run.first=amount("first")
    run.second=amount("second")
    clock.pause()
    return run
}
