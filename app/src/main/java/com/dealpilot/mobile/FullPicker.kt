package com.dealpilot.mobile

import kotlinx.coroutines.delay
import org.json.JSONArray
import org.json.JSONObject

/** Only the current image can supply a tap. Earlier images in this pass are read-only. */
internal class FullPicker(session:ComparisonSession,private val engine:ReplayEngine):ComparisonAgent(session) {
    private val replay=requireNotNull(run.replay)
    private val revision=run.revision
    private val id=requireNotNull(run.candidate).getInt("id")
    private val goal=requireNotNull(run.brief).specs.joinToString(" ")
    private var window=run.visit.picker?.window
    private val moves=run.visit.picker?.moves ?: mutableListOf()
    private var retryWindow=true
    private val article=PickerEvidence.article(requireNotNull(run.brief))
    private var retries=0

    private fun guard() {
        run.visit.guard()
        if (revision!=run.revision || run.interrupted || run.pause.isNotBlank() ||
            run.step!=CompareStep.NEXT || replay.locked || run.written || replay.pending.isNotEmpty() ||
            run.candidate?.optInt("id")!=id) throw CompareHold("规格核对状态已改变","picker_changed")
    }

    private suspend fun read():PickerFrame {
        repeat(3) { attempt ->
            guard()
            try {
                val page=ui.next(target)
                run.visit.verifyLanding(page)
                if (SkuEntry.directResult(page) && replay.pickerPending) engine.inspectPickerOutcome()
                if (window!=null && page.window!=window)
                    throw CompareHold("规格窗已切换，请回到原商品","window_switch")
                val frame=ui.readPicker(target,page)
                if (frame?.panel==true) return frame
            } catch (e:CompareHold) {
                if (!retryWindow || e.restart || e.observation !in
                    setOf("window_switch","window_moving","frame_changed")) throw e
                retryWindow=false
                log("sku_window issue="+e.observation+" reobserve=true")
            }
            if (attempt<2) delay(320)
        }
        if (replay.pickerPending) engine.inspectPickerOutcome()
        throw CompareHold("未确认原商品的规格窗，未重复点击","picker_changed")
    }

    private suspend fun decide(pages:List<PickerFrame>,bottom:Boolean,conflict:Boolean=false):JSONObject {
        val f=pages.last()
        val context=JSONObject().put("id",id).put("visible",JSONArray(f.words))
            .put("options",JSONArray(f.options.map { it.label })).put("picked",JSONArray(moves.mapNotNull { it.label }))
            .put("panelPages",pages.size).put("atBottom",bottom)
        val coverage=if (run.groupChecks && !bottom) PickerEvidence.complete(pages) else null
        if (coverage!=null) context.put("groupCount",coverage)
        if (run.groupChecks && article!=null) context.put("targetArticle",article)
        if (conflict) context.put("stockConflict",true)
        status(target.title+" · "+if (bottom) "已到底，正在核对全部规格和库存" else
            "正在读第 "+pages.size+" 屏规格\n目标 "+goal)
        val answer=run.observeCurrent(f.page) { model("sku_view",context,pages.map { ui.encode(it.crop) }) }
        guard()
        val result=answer ?: throw CompareHold("规格还在滚动，未使用旧截图","panel_moving")
        log("sku_view id=$id pages="+pages.size+" bottom=$bottom action="+result.optString("action"))
        val action=result.optString("action")
        log("sku_evidence options="+f.options.size+" selected="+f.selected.size+
            " count="+coverage+" end="+f.group.ended+" accepted="+result.optBoolean("groupVerified"))
        if (action=="OTHER") throw CompareHold("当前画面不是原规格窗，未继续操作","picker_changed")
        if (article!=null) {
            val matched=PickerEvidence.series(pages,article)
            // Resolve a visible source article before accepting any dependent size or stock.
            val target=f.options.withIndex().singleOrNull { PickerEvidence.codes(it.value.label)==listOf(article) }
            if ((action in setOf("PICK","READY","OUT") || result.optBoolean("articleConflict")) &&
                matched==false && target!=null && article !in f.selected.flatMap { PickerEvidence.codes(it) }) {
                return JSONObject().put("action","PICK").put("option",target.index+1)
            }
            if (action=="PICK") {
                val choice=f.option(result.optInt("option"))?.label.orEmpty()
                if (PickerEvidence.codes(choice).any { it!=article } || matched==false)
                    throw CompareHold("目标款号尚未选中，未切换其他规格","article_unresolved")
            }
            if (action in setOf("READY","OUT") && (matched==false ||
                    matched==null && (!run.groupChecks || result.optString("verifiedArticle")!=article)))
                return JSONObject().put("action","REOBSERVE")
        }
        return result
    }

    private suspend fun pick(frame:PickerFrame,answer:JSONObject) {
        val label=frame.option(answer.optInt("option"))?.label ?: PanelView.incomplete()
        if (moves.size>=6 || moves.any { it.label==label })
            throw CompareHold("选中状态未更新，未重复点击","picker_unchanged")
        val move=PickerMove(frame,label)
        status("正在选择"+label+"，随后重新核对联动规格")
        if (!ui.movePicker(target,move))
            throw CompareHold("选项位置发生变化，未确认点击","picker_changed")
        moves+=move
        log("sku_pick id=$id sent=true option="+answer.optInt("option"))
        delay(680)
    }

    suspend fun inspect(detail:ComparePage) {
        var rewind=window!=null
        var initial=read()
        window=initial.page.window
        replay.sheetSeen()
        run.visit.cancelLanding()
        run.visit.picker=PickerSession(detail,initial.page.window,moves)
        log("sku_opened id=$id picker=true visual=true window="+initial.page.window)
        val scan=PanelScan<PickerFrame>({ it.viewport },{ old,action ->
            guard()
            if (!ui.movePicker(target,PickerMove(old,null,motion=action))) PanelView.incomplete()
            delay(640)
            read()
        },log)
        while (true) {
            var restartAtTop=false
            val seen=mutableListOf<String>()
            var accepted:List<PickerFrame>?=null
            var early:JSONObject?=null
            val before=moves.size
            val scanned=try {
                scan.read(initial,rewind) { batch ->
                    if (batch.size==1) seen.clear()
                    val f=batch.last()
                    val result=decide(batch,false)
                    when (result.optString("action")) {
                        "PICK" -> {
                            pick(f,result)
                            restartAtTop=batch.size>1
                            false
                        }
                        "READY" -> {
                            if (run.groupChecks && result.optBoolean("groupVerified") &&
                                PickerEvidence.complete(batch)!=null && result.optInt("option")-1 in f.highlights) {
                                accepted=batch
                                early=result
                                false
                            } else {
                                f.option(result.optInt("option"))?.let { seen+=it.label }
                                true
                            }
                        }
                        // Partial or off-variant stock evidence cannot skip this candidate.
                        else -> true
                    }
                }
            } catch (hold:CompareHold) {
                guard()
                if (hold.restart || moves.size!=before || hold.observation !in
                    setOf("panel_incomplete","panel_moving") || retries>=2 || !run.canReadPicker) throw hold
                retries++
                log("sku_rescan reason="+hold.observation+" attempt="+retries)
                delay(320)
                initial=read()
                rewind=true
                continue
            }
            val pages=scanned ?: accepted
            if (pages==null) {
                initial=read()
                rewind=restartAtTop
                continue
            }
            var f=pages.last()
            var result=early ?: decide(pages,true)
            val action=result.optString("action")
            if (action=="REOBSERVE" || action=="READY" && f.unavailable || action=="OUT" && !f.unavailable) {
                val latest=read()
                if (!f.sameView(latest) || !f.viewport.samePlace(latest.viewport)) PanelView.incomplete()
                f=latest
                result=decide(pages.dropLast(1)+f,true,action!="REOBSERVE")
            }
            // A second, live observation can resolve a conflict with a newly visible option.
            if (result.optString("action")=="PICK") {
                pick(f,result)
                initial=read()
                rewind=pages.size>1
                continue
            }
            if (result.optString("action")=="REOBSERVE" && retries<2 && run.canReadPicker) {
                guard()
                retries++
                log("sku_rescan reason=unresolved attempt="+retries)
                delay(320)
                initial=read()
                rewind=true
                continue
            }
            when (result.optString("action")) {
                "MISSING" -> throw CompareExit("来源商品缺少"+result.getString("missingSpec")+"，请确认后重比，未加购")
                "OUT" -> {
                    val latest=read()
                    if (!f.sameView(latest) || !f.viewport.samePlace(latest.viewport) ||
                        !f.unavailable && action!="OUT") PanelView.incomplete()
                    ui.back(target)
                    throw CompareNext("$goal 当前无货或不可选")
                }
                "READY" -> {
                    if (f.unavailable) throw CompareHold("库存提示有冲突，未加购","stock_unresolved")
                    val previous=(pages.dropLast(1).flatMap { it.evidence() }+seen).distinct()
                    val chosen=f.copy(modelSelection=f.option(result.optInt("option"))?.label,earlierSelections=previous)
                    replay.visual=PickerRoute(detail,moves.toList(),chosen,pages,revision)
                    replay.window=f.page.window
                    log("sku_ready id=$id pages="+pages.size+" picks="+moves.size)
                    return
                }
                else -> throw CompareHold("已查看全部规格，仍未确认目标选中项，未加购","panel_unresolved")
            }
        }
    }
}
