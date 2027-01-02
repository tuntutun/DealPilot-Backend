package com.dealpilot.mobile

import kotlinx.coroutines.delay
import org.json.JSONArray
import org.json.JSONObject

/** The previous tap image is comparison-only. Only the last frame may supply
 * a gesture. A new selection, expansion or resume starts a fresh pass. */
internal class VisionPicker(session:ComparisonSession,private val engine:ReplayEngine):ComparisonAgent(session) {
    private val replay=requireNotNull(run.replay)
    private val revision=run.revision
    private val id=requireNotNull(run.candidate).getInt("id")
    private val sourceItem=requireNotNull(run.brief)

    private fun guard() {
        run.visit.guard()
        if (!run.visionPicker || !run.visit.hasPanel || run.current!=target || run.revision!=revision ||
            run.interrupted || run.pause.isNotBlank() || run.step!=CompareStep.NEXT || run.written ||
            replay.locked || replay.pending.isNotEmpty() || run.candidate?.optInt("id")!=id)
            throw CompareHold("规格核对状态已改变","picker_changed")
    }

    private fun changed():Nothing=throw CompareHold("未确认原商品的规格窗，请回到该规格窗后继续","picker_changed")

    private suspend fun read(prior:PickerFrame?):PickerFrame {
        repeat(3) { attempt ->
            guard()
            val page=ui.next(target)
            run.visit.verifyLanding(page)
            if (page.pkg!=target.pkg || page.protected || page.blocked || page.state.optBoolean("protectedShop")) changed()
            if (SkuEntry.directResult(page) && replay.pickerPending) engine.inspectPickerOutcome()
            if (!VisualPicker.readable(page)) changed()
            val picker=run.visit.picker
            if (picker!=null && picker.window!=page.window) changed()
            val live=ui.readPicker(target,page)
            guard()
            if (live!=null) {
                if (live.page.identity!=page.identity || !(prior ?: live).sameVisionSheet(live)) changed()
                return live
            }
            if (attempt<2) delay(300)
        }
        if (replay.pickerPending) engine.inspectPickerOutcome()
        changed()
    }

    private data class Decision(val action:String,val confirmed:Boolean,val touch:PickerTouch?=null,
                                val selected:List<String> = emptyList(),val retap:Boolean=false,
                                val reason:String="",val sheetOpen:Boolean=false)

    // Treat missing, malformed or contradictory receipts as an instruction
    // to look again, never as a confirmation of a pending tap.
    private fun parse(result:JSONObject):Decision? {
        val action=result.opt("action") as? String ?: return null
        val confirmed=result.opt("confirmed") as? Boolean ?: return null
        val tap=action=="PICK" || action=="EXPAND"
        if (!tap && action !in setOf("SCROLL","BACKWARD","READY","OUT","OTHER","REOBSERVE") &&
            !(run.pickerAlternatives && action=="ABSENT")) return null
        val retap=result.has("retap")
        if (retap && (result.opt("retap")!=true || action!="PICK" || confirmed)) return null
        if (run.splitPicker) {
            // Direction-only receipts have no coordinates or selected values.
            val fields=mutableSetOf("action","confirmed")
            when {
                tap -> {
                    fields.addAll(listOf("target","box"))
                    if (retap) fields.add("retap")
                }
                action=="READY" -> fields.add("selected")
            }
            if (result.keys().asSequence().toSet()!=fields) return null
            if (!tap && action!="READY") return Decision(action,confirmed)
        }
        var touch:PickerTouch?=null
        if (tap || !run.splitPicker) {
            val target=result.opt("target") as? String ?: return null
            val raw=result.optJSONArray("box") ?: return null
            if (raw.length()!=4) return null
            val values=(0..3).map { raw.opt(it) as? Int ?: return null }
            if (tap) {
                if (target.length !in 1..48 || target.isBlank() || target.any(Char::isISOControl) ||
                    values.any { it !in 0..1000 } || values[0]>=values[2] || values[1]>=values[3]) return null
                touch=PickerTouch(target,Box(values[0],values[1],values[2],values[3]),action=="EXPAND")
            } else if (target.isNotEmpty() || values.any { it!=0 }) return null
        }
        if (run.splitPicker && tap) return Decision(action,confirmed,touch,retap=retap)
        val selection=result.optJSONArray("selected") ?: return null
        if (selection.length()>12 || action=="READY" && selection.length()==0) return null
        val selected=(0 until selection.length()).map {
            val label=selection.opt(it) as? String ?: return null
            if (label.length !in 1..48 || label.isBlank() || label.any(Char::isISOControl)) return null
            label
        }
        return Decision(action,confirmed,touch,selected,retap)
    }

    private suspend fun decide(pages:List<PickerFrame>,picker:PickerSession,stalled:Boolean,blockedScroll:String):Decision {
        guard()
        val previous=picker.previousTap
        val context=JSONObject().put("id",id).put("visible",JSONArray()).put("options",JSONArray())
            .put("picked",JSONArray()).put("panelPages",pages.size).put("atBottom",false)
            .put("visionPicker",1).put("previousTap",previous).put("stalled",stalled)
        val images=mutableListOf(sourceItem.reference)
        if (run.tapReview) {
            context.put("tapReview",1).put("recheck",picker.recheck)
            if (run.splitPicker) context.put("splitPicker",1)
            if (run.pickerAlternatives) context.put("pickerAlternatives",1).put("blockedScroll",blockedScroll)
            if (previous.isNotEmpty()) {
                val before=picker.beforeTap ?: changed()
                if (pages.size!=1 || !before.sameVisionSheet(pages.last())) changed()
                images+=ui.encode(before.crop)
            }
        }
        images+=pages.map { ui.encode(it.crop) }
        status(if (previous.isEmpty()) target.title+" · 正在查看规格" else target.title+" · 正在核对刚才的选择")
        val answer=run.observeCurrent(pages.last().page) {
            turn("sku_view",context,images,null)
        }
        guard()
        if (answer==null) throw CompareHold("规格还在滚动，请等页面停稳后继续","panel_moving")
        val trace=answer.pickerTrace
        fun tag(key:String)=trace?.optString(key)?.takeIf { it.matches(Regex("[A-Za-z_]{1,24}")) }.orEmpty()
        val reason=tag("reason").takeIf { it in setOf("format","unclear","observe") }.orEmpty()
        val expectedState=if (previous.isEmpty()) "NONE" else "APPLIED"
        val parsed=parse(answer.result)?.takeIf {
            !run.splitPicker || !it.confirmed || it.action=="OTHER" ||
                (it.action=="REOBSERVE" && previous.isEmpty()) ||
                (trace?.opt("sheetOpen")==true && tag("rawAction")==it.action && tag("tapState")==expectedState)
        }
        val decision=parsed?.copy(reason=reason,sheetOpen=run.tapReview && trace?.opt("sheetOpen")==true)
            ?: Decision("REOBSERVE",false,reason="format")
        if (trace!=null) log("sku_decision frame="+pages.last().page.frame+" raw="+tag("rawAction")+
            " prior="+tag("tapState")+" reason="+tag("reason")+" field="+tag("field")+
            " opened="+decision.sheetOpen+" extraTouch="+trace.optBoolean("extraTouch")+
            " extraAssessment="+trace.optBoolean("extraAssessment"))
        if (decision.retap && (!run.tapReview || !decision.sheetOpen || tag("tapState")!="MISSED" || tag("rawAction")!="PICK" ||
                previous.isEmpty() || decision.touch?.target!=previous || !picker.retryableTap ||
                previous in picker.retried || picker.beforeTap?.sameVisionContent(pages.last())!=true))
            throw CompareHold("未确认上次点按未生效，未重复点击","picker_unchanged")
        log("sku_view id=$id vision=true pages="+pages.size+" action="+decision.action+
            " pending="+previous.isNotEmpty()+" confirmed="+decision.confirmed+" stalled=$stalled"+
            " blockedScroll="+blockedScroll.ifEmpty { "none" })
        return decision
    }

    private suspend fun dispatch(picker:PickerSession,live:PickerFrame,decision:Decision):Boolean {
        guard()
        val touch=decision.touch
        val move=if (touch!=null) {
            // A locally vetoed proposal is an unsent action. Preserve the
            // prior confirmation and report stalled on the next fresh read.
            if (!PickerTouch.validTarget(touch.target)) return false
            if (touch.target in picker.visionTaps && !decision.retap)
                throw CompareHold("这个选项已点过，请核对当前选择","picker_unchanged")
            if (decision.retap) {
                picker.retried+=touch.target
                picker.retryableTap=false
                log("sku_retry id=$id reason=confirmed_miss frame="+live.page.frame)
            }
            PickerMove(live,null,touch=touch)
        } else {
            val motion=when (decision.action) {
                "SCROLL" -> PanelMotion(forward=true)
                "BACKWARD" -> PanelMotion(forward=false)
                else -> changed()
            }
            PickerMove(live,null,motion=motion,visualMotion=true)
        }
        var sent=false
        try {
            sent=ui.movePicker(target,move)
        } finally {
            // Even cancellation between Android's dispatch and callback must
            // leave the next model turn awaiting verification, not replay.
            if (touch!=null && (sent || move.dispatched!=false)) {
                picker.previousTap=touch.target
                if (run.tapReview) {
                    picker.beforeTap=live
                    picker.retryableTap=sent && move.dispatched==true && !touch.expand && !decision.retap
                }
                picker.visionTaps+=touch.target
            }
        }
        log("sku_motion id=$id action="+decision.action+" dispatched="+move.dispatched+" completed=$sent")
        if (decision.action=="PICK" && (sent || move.dispatched==true)) log("sku_pick id=$id vision=true sent=true")
        return sent || move.dispatched!=false
    }

    suspend fun inspect(detail:ComparePage) {
        var live=read(null)
        val picker=run.visit.picker ?: PickerSession(detail,live.page.window,mutableListOf()).also { run.visit.picker=it }
        run.visit.cancelLanding()
        val pages=mutableListOf(live)
        // A -> B -> A means the motion out of A has already been tried.
        // It says nothing about the stock or completeness of a variant group.
        val scrolls=mutableListOf<Pair<PickerFrame,String>>()
        var retry=false
        var stalled=false
        var lastScroll=""
        var noMovement=0
        var verified=false
        while (true) {
            if (picker.unresolvedFrame?.sameVisionContent(live)!=true) {
                picker.unresolvedReads=0
                picker.recheck=""
                picker.unresolvedFrame=null
            }
            if (picker.unresolvedReads>=3)
                throw CompareHold("规格画面没有变化，请手动核对或切换选项后继续","picker_unresolved")
            val tried=scrolls.filter { (before,_) ->
                before.crop.contentEquals(live.crop) || before.sameVisionContent(live)
            }.map { it.second }.distinct()
            // Once a loop is confirmed, avoid another exploratory scroll if
            // only two full model turns (24 s each) remain for this and the next listing.
            val reserveNext=tried.isNotEmpty() && pages.size>=3 && run.clock.remaining<=48_000L &&
                run.order.drop(run.index+1).any { it.optString("match") in setOf("same","near") }
            val blockedScroll=when {
                reserveNext || tried.size>1 -> "BOTH"
                else -> tried.singleOrNull().orEmpty()
            }
            val decision=decide(pages,picker,stalled,blockedScroll)
            val action=decision.action
            if (action=="OTHER") {
                if (replay.pickerPending) engine.inspectPickerOutcome()
                changed()
            }
            if (decision.confirmed) {
                picker.previousTap=""
                picker.beforeTap=null
                picker.retryableTap=false
            }
            // A valid sheet can be open while its options are still unclear.
            // Require an independent local sheet marker before allowing a skip.
            if (action=="REOBSERVE" && replay.pickerPending && decision.sheetOpen &&
                live.page.sheetCanClose && SkuEntry.reviewSheet(live.page) && !SkuEntry.directResult(live.page)) {
                replay.sheetSeen()
                log("sku_opened id=$id picker=true pendingSelection=true window="+picker.window)
                verified=true
            }
            if ((!decision.confirmed && !decision.retap) || action=="REOBSERVE") {
                picker.unresolvedReads++
                picker.unresolvedFrame=live
                picker.recheck=decision.reason.ifEmpty { if (decision.confirmed) "observe" else "unclear" }
                if (retry || picker.unresolvedReads>=3 || !run.canReadPicker)
                    throw CompareHold(when (picker.recheck) {
                        "format" -> "规格判断格式有误，未执行新动作"
                        "unclear" -> "未确认刚才的选项是否生效，请核对选中状态"
                        else -> "还没看清可选规格，请展开或调整规格区域后继续"
                    },"picker_unresolved")
                retry=true
                delay(300)
                live=read(live)
                pages[pages.lastIndex]=live
                continue
            }
            picker.unresolvedFrame=null
            picker.recheck=""
            picker.unresolvedReads=0
            if (!verified) {
                replay.sheetSeen()
                log("sku_opened id=$id picker=true vision=true window="+picker.window)
                verified=true
            }
            when (action) {
                "READY" -> {
                    val chosen=live.copy(visionSelection=decision.selected)
                    replay.visual=PickerRoute(detail,emptyList(),chosen,pages.toList(),revision)
                    replay.window=live.page.window
                    log("sku_ready id=$id vision=true pages="+pages.size+" selected="+decision.selected.size)
                    return
                }
                "OUT","ABSENT" -> {
                    val current=read(live)
                    if (!run.canSkip || !live.sameVisionContent(current) ||
                        SkuEntry.directResult(live.page) || SkuEntry.directResult(current.page)) changed()
                    ui.back(target)
                    if (action=="ABSENT") throw CompareNext("这件商品的完整规格组未列出目标选项")
                    throw CompareNext("目标规格当前无货或不可选")
                }
                "SCROLL","BACKWARD" -> {
                    if (action==blockedScroll || blockedScroll=="BOTH")
                        throw CompareHold("已看过这个区域，未能确认目标规格，请核对当前面板","panel_incomplete")
                    if (pages.size>=10 || noMovement>=2 || stalled && action==lastScroll)
                        throw CompareHold("未能继续查看规格，请核对当前面板","panel_incomplete")
                }
                "PICK","EXPAND" -> Unit
                else -> changed()
            }
            if (!run.canReadPicker) throw CompareHold("剩余次数不足以核对操作结果，未继续操作","picker_unresolved")
            if (!dispatch(picker,live,decision)) {
                if (decision.retap) throw CompareHold("复点位置未通过校验，请手动核对","picker_changed")
                if (retry) throw CompareHold("规格位置尚未确认，未继续操作","picker_changed")
                retry=true
                stalled=true
                lastScroll=""
                delay(240)
                live=read(live)
                pages.clear()
                pages+=live
                continue
            }
            retry=false
            delay(640)
            val next=read(live)
            if (decision.touch!=null) {
                pages.clear()
                scrolls.clear()
                stalled=false
                lastScroll=""
                noMovement=0
            } else {
                if (run.pickerAlternatives) scrolls+=live to action
                stalled=live.crop.contentEquals(next.crop) || live.sameVisionContent(next)
                noMovement=if (stalled) noMovement+1 else 0
                lastScroll=action
                if (stalled) pages.removeAt(pages.lastIndex)
            }
            live=next
            pages+=live
        }
    }
}
