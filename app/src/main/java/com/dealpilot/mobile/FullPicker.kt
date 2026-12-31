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
    private var rejectedSwipe=false
    private val article=PickerEvidence.article(requireNotNull(run.brief))
    private val picker=run.visit.picker
    private val progress=picker?.progress ?: JdPickerProgress()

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
                if (window!=null && page.window!=window) {
                    val session=run.visit.picker
                    // Run 12-30 17:06: the product page itself (window 1039) was taken for a reopened
                    // sheet and scrolled. Only a sheet in a window other than the product page counts.
                    if (session?.closed==true && page.sheet && page.window!=session.detail.window &&
                        ui.readPicker(target,page)?.panel==true) {
                        // The user reopened the sheet after we reported it closed. Read it; never tap.
                        log("sku_window reopened old=$window new="+page.window)
                        window=page.window
                        session.window=page.window
                        session.closed=false
                    } else if (page.pkg==target.pkg && page.detail && !page.sheet && !page.protected && !page.blocked) {
                        // Run 12-30 16:15: the sheet was closed during a pause; every resume said
                        // 规格窗已切换. Say what happened. Reopening it is the user's tap, not ours.
                        session?.closed=true
                        log("sku_window closed window=$window detail="+page.window)
                        throw CompareHold("规格窗已关闭。请手动点开「加入购物车」规格窗后点继续，或跳过这件","picker_closed")
                    } else throw CompareHold("规格窗已切换，请回到原商品","window_switch")
                }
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
            .put("options",JSONArray(f.options.map { it.label }))
            .put("picked",JSONArray(moves.filter { it.dispatched==true }.mapNotNull { it.label }))
            .put("panelPages",pages.size).put("atBottom",bottom)
        val coverage=if (run.groupChecks && !bottom) PickerEvidence.complete(pages) else null
        if (coverage!=null) context.put("groupCount",coverage)
        // Run 12-30 16:15: the phone could not count JD's groups (规格 + 自定义, then 优选服务), so it
        // scrolled although the model had already seen everything. Let the model judge the end.
        else if (run.groupChecks && !bottom) context.put("endCheck",true)
        if (run.groupChecks && article!=null) context.put("targetArticle",article)
        if (conflict) context.put("stockConflict",true)
        status(target.title+" · "+if (bottom) "已到底，正在核对全部规格和库存" else
            "正在读第 "+pages.size+" 屏规格\n目标 "+goal)
        val answer=run.observeCurrent(f.page) {
            val views=pages.map { ui.encode(it.crop) }
            model("sku_view",context,if (run.imageMatch) listOf(requireNotNull(run.brief).reference)+views else views)
        }
        guard()
        val result=answer ?: throw CompareHold("规格还在滚动，未使用旧截图","panel_moving")
        log("sku_view id=$id pages="+pages.size+" bottom=$bottom action="+result.optString("action"))
        val action=result.optString("action")
        log("sku_evidence options="+f.options.size+" selected="+f.selected.size+
            " count="+coverage+" end="+f.group.ended+" accepted="+result.optBoolean("groupVerified"))
        if (action=="OTHER") throw CompareHold("当前画面不是原规格窗，未继续操作","picker_changed")
        // Only a legacy stock answer needs the old article corroboration.
        // With image matching the model evaluates both identity and stock.
        if (bottom && !run.imageMatch && article!=null && action=="OUT") {
            val matched=PickerEvidence.series(pages,article)
            if (matched==false || matched==null && result.optString("verifiedArticle")!=article)
                return JSONObject().put("action","REOBSERVE")
        }
        return result
    }

    // REOBSERVE is not permission to move. Re-read in place once, including
    // when the provider's option table could not be validated. Bind every
    // subsequent action to the last image actually inspected by the model.
    private suspend fun observeVisible(pages:List<PickerFrame>):Pair<PickerFrame,JSONObject> {
        val old=pages.last()
        val first=decide(pages,false)
        if (first.optString("action")!="REOBSERVE") return old to first
        fun unresolved():Nothing=throw CompareHold("当前规格仍未看清，请核对后继续","picker_unresolved")
        if (!run.canReadPicker) unresolved()
        log("sku_reobserve current=true pages="+pages.size)
        delay(240)
        val fresh=read()
        if (!old.sameChoice(fresh)) unbound(old.rebindMismatch(fresh) ?: "selection")
        val result=decide(pages.dropLast(1)+fresh,false)
        if (result.optString("action")=="REOBSERVE") unresolved()
        return fresh to result
    }

    private suspend fun pick(frame:PickerFrame,answer:JSONObject) {
        val label=frame.option(answer.optInt("option"))?.label ?: PanelView.incomplete()
        if (moves.size>=6 || moves.any { it.label==label })
            throw CompareHold("选中状态未更新，未重复点击","picker_unchanged")
        status("正在选择"+label+"，随后重新核对联动规格")
        var live=frame
        repeat(2) { attempt ->
            guard()
            val option=live.options.singleOrNull { it.label==label }
                ?: throw CompareHold("当前规格选项不唯一，未点击","picker_changed")
            if (option.selected || option.checked==true || live.page.chosen(label))
                throw CompareHold("该规格已选中，未重复点击","picker_unchanged")
            val move=PickerMove(live,label)
            // Keep the dispatch receipt even when the callback times out. An
            // uncertain tap blocks replay but is not evidence of a selection.
            val sent=try {
                ui.movePicker(target,move).also { if (move.dispatched!=true) move.dispatched=it }
            } finally {
                if (move.dispatched!=false) {
                    moves+=move
                    progress.clear()
                }
            }
            if (sent) {
                log("sku_pick id=$id sent=true attempt="+(attempt+1))
                delay(680)
                return
            }
            if (move.dispatched==true)
                throw CompareHold("选项点击结果尚未确认，未重复点击","picker_changed")
            log("sku_pick id=$id sent=false attempt="+(attempt+1))
            if (attempt>0 || !run.canReadPicker)
                throw CompareHold("选项位置仍在变化，请核对后继续","picker_changed")
            delay(240)
            live=read()
            frame.rebindMismatch(live)?.let(::unbound)
            if (frame.sku==null && !frame.sameChoice(live)) unbound("selection")
            // A fresh image and option table must independently name the same
            // label. The old index and coordinates are no longer meaningful.
            val (current,fresh)=observeVisible(listOf(live))
            live=current
            if (fresh.optString("action")!="PICK" || live.option(fresh.optInt("option"))?.label!=label)
                throw CompareHold("当前选项已变化，未重复点击","picker_changed")
        }
        throw CompareHold("选项位置仍在变化，请核对后继续","picker_changed")
    }

    private fun unbound(reason:String):Nothing {
        log("panel_scan rebind_failed=$reason")
        throw CompareHold("未能核对原规格窗，请确认当前商品与件数后继续","picker_changed")
    }

    private suspend fun dispatch(old:PickerFrame,action:PanelMotion):Boolean {
        guard()
        progress.refusedForward=null
        val motion=PickerMove(old,null,motion=action)
        if (ui.movePicker(target,motion)) return true
        if (motion.dispatched==true || run.imageMatch && motion.dispatched==null) {
            rejectedSwipe=true
            log("panel_scan dispatch_unconfirmed sent="+motion.dispatched)
            throw CompareHold("未确认规格操作结果，未重复操作","panel_incomplete")
        }
        if (run.imageMatch && action.forward && action.expand==null)
            progress.refusedForward=RefusedForward(old)
        return false
    }

    private suspend fun move(old:PickerFrame,action:PanelMotion):PickerFrame {
        if (!dispatch(old,action)) {
            val step=if (action.expand!=null) "expand" else if (action.forward) "forward" else "rewind"
            log("panel_scan incomplete=gesture_rejected step=$step")
            if (action.expand!=null || target!=Store.JD && !(run.imageMatch && action.forward)) PanelView.incomplete()
            if (!action.forward) {
                // Run 12-30 16:42: the sheet was already at its top; the rewind kept being refused and
                // every resume held with 没看全. Read from what is visible; the model's end check
                // (endCheck) must still see the top of the groups before it can call them complete.
                delay(200)
                val live=read()
                guard()
                old.rebindMismatch(live)?.let(::unbound)
                log("panel_scan rewind=skipped reason=gesture_rejected")
                run.visit.picker?.rewindRefused=true
                return live
            }
            // A rejected gesture says nothing about either edge. Rebind the
            // same page once before proceeding. Never reverse on a rejection.
            rejectedSwipe=true
            val session=run.visit.picker ?: PanelView.incomplete()
            if (session.rescans>=2 || !run.canReadPicker) PanelView.incomplete()
            session.rescans++
            delay(320)
            val live=read()
            guard()
            old.rebindMismatch(live)?.let(::unbound)
            old.scrollRejection(live)?.let {
                log("panel_scan retry=refused reason=$it")
                PanelView.incomplete()
            }
            log("panel_scan retry=forward attempt="+session.rescans)
            status(target.title+" · 正在继续查看下方规格")
            if (!dispatch(live,action.copy(alternate=!action.alternate)))
                PanelView.incomplete()
            rejectedSwipe=false
        }
        delay(640)
        return read()
    }

    // Give the live screen the first chance to supply a tap. A partial pass
    // cannot reject a candidate, authorize an add or supply earlier evidence.
    private suspend fun resumeVisible(start:PickerFrame,fromCurrent:Boolean):PickerFrame {
        var live=start
        val fresh=mutableListOf(start)
        val forward=fromCurrent || progress.resume(start,run.qty)
        log("sku_resume current=true forward=$forward")
        if (fromCurrent && !run.canReadPicker) PanelView.incomplete()
        while (run.canReadPicker && live.viewport.fold()==null) {
            val (current,result)=observeVisible(fresh)
            live=current
            fresh[fresh.lastIndex]=live
            if (result.optString("action")=="PICK") {
                pick(live,result)
                return read()
            }
            if (!forward || result.optString("action")!="SCROLL") break
            if (fresh.size>=4 || !run.canReadPicker) {
                if (fromCurrent) PanelView.incomplete()
                break
            }
            val next=move(live,PanelMotion())
            live.rebindMismatch(next)?.let(::unbound)
            if (!fromCurrent && !progress.consistent(next,run.qty)) {
                progress.clear()
                unbound("landmark")
            }
            if (live.viewport.unmoved(next.viewport)) {
                if (fromCurrent) throw CompareHold("未确认下方规格已显示，请核对后继续","panel_incomplete")
                break
            }
            live=next
            fresh+=live
        }
        return live
    }

    suspend fun inspect(detail:ComparePage) {
        if (run.visionPicker) return VisionPicker(session,engine).inspect(detail)
        // Compatibility for sessions established without the image-region protocol.
        var opening=window==null
        var rewind=window!=null && picker?.rewindRefused!=true
        var initial=read()
        window=initial.page.window
        replay.sheetSeen()
        run.visit.cancelLanding()
        val session=picker ?: PickerSession(detail,initial.page.window,moves,progress)
        run.visit.picker=session
        log("sku_opened id=$id picker=true visual=true window="+initial.page.window)
        val scan=PanelScan<PickerFrame>({ it.viewport },::move,log,progress::atStart,{ session.rewindRefused })
        if (target!=Store.JD && !run.imageMatch) session.rescans=0
        while (true) {
            val refused=progress.refusedForward
            // A new sheet can report scrollBackward before the first swipe.
            // An unsent forward request also says nothing about our position.
            // In either case let the fresh image direct the read before rewinding.
            val fromCurrent=refused!=null || opening && run.imageMatch
            opening=false
            if (refused!=null || (rewind || initial.viewport.canGoUp) && !session.rewindRefused && !progress.atStart(initial)) {
                refused?.mismatch(initial)?.let(::unbound)
                progress.refusedForward=null
                if (refused!=null) log("panel_scan resume=forward reason=not_dispatched")
                val prior=moves.size
                initial=resumeVisible(initial,fromCurrent)
                if (moves.size!=prior) continue
            }
            var restartAtTop=false
            val seen=mutableListOf<String>()
            var accepted:List<PickerFrame>?=null
            var early:JSONObject?=null
            val before=moves.size
            val scanned=try {
                scan.inspect(initial,rewind) { batch ->
                    if (batch.size==1) seen.clear()
                    val (f,result)=observeVisible(batch)
                    if (target==Store.JD && batch.size==1) progress.rememberFirst(f)
                    f.jd?.let { g ->
                        log("sku_groups series="+(g.series!=null)+" article="+(g.article==article && article!=null)+
                            " sizes="+g.sizes.size+" sizeSelected="+(g.selectedSize!=null)+
                            " quantity="+(g.quantity==run.qty)+" services="+f.group.ended)
                    }
                    when (result.optString("action")) {
                        "PICK" -> {
                            pick(f,result)
                            restartAtTop=batch.size>1
                            null
                        }
                        "READY" -> {
                            // groupVerified comes from the server only after the model's own end check
                            // (or the phone's group count) agrees with quantity, selection and no extras.
                            if (run.groupChecks && result.optBoolean("groupVerified") &&
                                result.optInt("option")-1 in f.highlights) {
                                val current=batch.dropLast(1)+f
                                log("sku_ready early pages="+current.size+" counted="+(PickerEvidence.complete(current)!=null))
                                accepted=current
                                early=result
                                null
                            } else {
                                f.option(result.optInt("option"))?.let { seen+=it.label }
                                f
                            }
                        }
                        // Partial or off-variant stock evidence cannot skip this candidate.
                        else -> f
                    }
                }
            } catch (hold:CompareHold) {
                guard()
                if (rejectedSwipe || hold.restart || moves.size!=before || hold.observation !in
                    setOf("panel_incomplete","panel_moving") || session.rescans>=2 || !run.canReadPicker) throw hold
                session.rescans++
                log("sku_rescan reason="+hold.observation+" attempt="+session.rescans)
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
                if (!f.sameScrollPosition(latest)) PanelView.incomplete()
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
            if (result.optString("action")=="REOBSERVE" && session.rescans<2 && run.canReadPicker) {
                guard()
                session.rescans++
                log("sku_rescan reason=unresolved attempt="+session.rescans)
                delay(320)
                initial=read()
                rewind=true
                continue
            }
            when (result.optString("action")) {
                "MISSING" -> throw CompareExit("来源商品缺少"+result.getString("missingSpec")+"，请确认后重比，未加购")
                "OUT" -> {
                    val latest=read()
                    if (!f.sameScrollPosition(latest) ||
                        !f.unavailable && action!="OUT") PanelView.incomplete()
                    ui.back(target)
                    throw CompareNext("$goal 当前无货或不可选")
                }
                "READY" -> {
                    if (!PickerEvidence.reviewable(pages,run.qty))
                        throw CompareHold("件数或附加服务尚未核实，未加购","picker_conflict")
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
