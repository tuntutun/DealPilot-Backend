package com.dealpilot.mobile

import kotlinx.coroutines.delay
import org.json.JSONArray
import org.json.JSONObject

/** The model sees the source and the current pass. Only the last frame may
 * supply a gesture. A new selection, expansion or resume starts a fresh pass. */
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
                                val selected:List<String> = emptyList())

    // Treat missing, malformed or contradictory receipts as an instruction
    // to look again, never as a confirmation of a pending tap.
    private fun parse(result:JSONObject):Decision? {
        val action=result.opt("action") as? String ?: return null
        val confirmed=result.opt("confirmed") as? Boolean ?: return null
        val target=result.opt("target") as? String ?: return null
        val raw=result.optJSONArray("box") ?: return null
        if (raw.length()!=4) return null
        val values=(0..3).map { raw.opt(it) as? Int ?: return null }
        val touch=if (action=="PICK" || action=="EXPAND") {
            if (target.length !in 1..48 || target.isBlank() || target.any(Char::isISOControl) ||
                values.any { it !in 0..1000 } || values[0]>=values[2] || values[1]>=values[3]) return null
            PickerTouch(target,Box(values[0],values[1],values[2],values[3]),action=="EXPAND")
        } else {
            if (target.isNotEmpty() || values.any { it!=0 } ||
                action !in setOf("SCROLL","BACKWARD","READY","OUT","OTHER","REOBSERVE")) return null
            null
        }
        val selection=result.optJSONArray("selected") ?: return null
        if (selection.length()>12 || action=="READY" && selection.length()==0) return null
        val selected=(0 until selection.length()).map {
            val label=selection.opt(it) as? String ?: return null
            if (label.length !in 1..48 || label.isBlank() || label.any(Char::isISOControl)) return null
            label
        }
        return Decision(action,confirmed,touch,selected)
    }

    private suspend fun decide(pages:List<PickerFrame>,previous:String,stalled:Boolean):Decision {
        guard()
        val context=JSONObject().put("id",id).put("visible",JSONArray()).put("options",JSONArray())
            .put("picked",JSONArray()).put("panelPages",pages.size).put("atBottom",false)
            .put("visionPicker",1).put("previousTap",previous).put("stalled",stalled)
        status(if (previous.isEmpty()) target.title+" · 正在查看规格" else target.title+" · 正在核对刚才的选择")
        val answer=run.observeCurrent(pages.last().page) {
            model("sku_view",context,listOf(sourceItem.reference)+pages.map { ui.encode(it.crop) })
        }
        guard()
        if (answer==null) throw CompareHold("规格还在滚动，请等页面停稳后继续","panel_moving")
        val decision=parse(answer) ?: Decision("REOBSERVE",false)
        log("sku_view id=$id vision=true pages="+pages.size+" action="+decision.action+
            " pending="+previous.isNotEmpty()+" confirmed="+decision.confirmed+" stalled=$stalled")
        return decision
    }

    private suspend fun dispatch(picker:PickerSession,live:PickerFrame,decision:Decision):Boolean {
        guard()
        val touch=decision.touch
        val move=if (touch!=null) {
            // A locally vetoed proposal is an unsent action. Preserve the
            // prior confirmation and report stalled on the next fresh read.
            if (!PickerTouch.validTarget(touch.target)) return false
            if (touch.target in picker.visionTaps)
                throw CompareHold("这个选项已点过，请核对当前选择","picker_unchanged")
            PickerMove(live,null,touch=touch)
        } else PickerMove(live,null,motion=PanelMotion(forward=decision.action=="SCROLL"),visualMotion=true)
        var sent=false
        try {
            sent=ui.movePicker(target,move)
        } finally {
            // Even cancellation between Android's dispatch and callback must
            // leave the next model turn awaiting verification, not replay.
            if (touch!=null && (sent || move.dispatched!=false)) {
                picker.previousTap=touch.target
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
        var retry=false
        var stalled=false
        var lastScroll=""
        var noMovement=0
        var verified=false
        while (true) {
            val decision=decide(pages,picker.previousTap,stalled)
            val action=decision.action
            if (action=="OTHER") {
                if (replay.pickerPending) engine.inspectPickerOutcome()
                changed()
            }
            if (decision.confirmed) picker.previousTap=""
            if (!decision.confirmed || action=="REOBSERVE") {
                if (retry || !run.canReadPicker)
                    throw CompareHold("尚未确认当前选择，请核对规格后继续","picker_unresolved")
                retry=true
                delay(300)
                live=read(live)
                pages[pages.lastIndex]=live
                continue
            }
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
                "OUT" -> {
                    val current=read(live)
                    if (!run.canSkip || !live.sameVisionContent(current)) changed()
                    ui.back(target)
                    throw CompareNext("目标规格当前无货或不可选")
                }
                "SCROLL","BACKWARD" -> {
                    if (pages.size>=10 || noMovement>=2 || stalled && action==lastScroll)
                        throw CompareHold("未能继续查看规格，请核对当前面板","panel_incomplete")
                }
                "PICK","EXPAND" -> Unit
                else -> changed()
            }
            if (!run.canReadPicker) throw CompareHold("剩余次数不足以核对操作结果，未继续操作","picker_unresolved")
            if (!dispatch(picker,live,decision)) {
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
                stalled=false
                lastScroll=""
                noMovement=0
            } else {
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
