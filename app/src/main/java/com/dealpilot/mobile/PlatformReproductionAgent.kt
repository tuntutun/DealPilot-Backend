package com.dealpilot.mobile

import kotlinx.coroutines.*
import org.json.JSONArray
import org.json.JSONObject

/** A batch only enters the task after the complete, guarded read succeeded. */
internal suspend fun ComparisonSession.readBatch(page:ComparePage,screen:Int):List<Candidate> {
    val batch=page.listings().filter { it.key !in run.cards && it.node.box().bottom<=page.height*.96 }
        .take(8-run.cards.size)
    if (batch.isEmpty()) return emptyList()
    val cards=ui.cards(run.target,page,batch)
    cards.forEach {
        run.cards[it.listing.key]=it
        log(PlatformCandidates.collected(run.target,run.cards.size,screen,it.listing))
    }
    return cards
}

/** Parameterize only the platform-specific decisions. Both agents use the
 * same cart evidence rules, write receipts and verification boundary. */
internal sealed class PlatformReproductionAgent(session:ComparisonSession):ComparisonAgent(session) {
    private val engine=ReplayEngine(run,ui,request,status,log)
    protected val product get()=requireNotNull(run.brief)
    protected abstract fun canInspectDetail(p:ComparePage):Boolean

    suspend fun start() {
        if (run.cartMode && run.replay==null) {
            status("正在打开"+target.title+"购物车")
            ui.launch(target)
            run.step=CompareStep.CART_TARGET
            return
        }
        status("正在打开"+target.title+"首页")
        run.searchState.requireHome=true
        if (!run.searchState.launchSent) {
            ui.launchSearchHome(target)
            // The phone also records this at dispatch, before waiting for foreground.
            run.searchState.launchSent=true
        }
        else log("launch already dispatched, observing foreground")
        run.step=CompareStep.SEARCH
    }

    suspend fun executeStep():String? {
        check(run.clock.onTarget && product.task==run.id && product.site==source)
        try {
            if (run.platformPlan && run.step in setOf(CompareStep.SEARCH,CompareStep.COLLECT)) {
                val loop=PlatformLoop(session)
                loop.execute()
                if (run.cards.isEmpty()) return "没有找到可核对的商品"
                run.step=CompareStep.RANK
                return null
            }
            when (run.step) {
            CompareStep.CART_TARGET -> {
                val evidence = cartSelection(target)
                run.replay?.let {
                    if (!it.target(run.qty).owns(evidence.row) || evidence.row.qty!=run.qty)
                        throw CompareHold("请只勾选刚才找到的商品，核对规格和件数后继续")
                }
                status("按${source.title}的选择核对${target.title}规格\n${run.itemText}")
                val context = cartContext(evidence).put("source",product.evidence())
                val item = model("cart_match",context,
                    listOf(product.reference,ui.encode(evidence.rowPhoto),ui.encode(evidence.sheetPhoto))+detailImages(evidence))
                verifySelection(item,evidence)
                if (item.getString("match")!="skip" &&
                    (CompareResult.conflicts(run.selection!!.specs(),item.specs()) || item.getInt("qty") != run.qty))
                    item.put("equivalent",false).put("match","near").put("reason","两边规格或件数不同")
                if (run.replay?.near==true && item.optString("match")=="same")
                    item.put("match","near").put("equivalent",false).put("reason",run.replay!!.plan!!.getString("reason"))
                log("candidate_result id="+(run.candidate?.optInt("id") ?: 0)+" result="+item.optString("match"))
                run.panel = item
                run.cartRow = evidence.row
                log("matched "+item.getString("match")+" specs="+item.specs().size+" qty="+evidence.row.qty)
                if (item.getString("match")=="skip") {
                    run.secondNote = item.getString("reason")
                    return "另一边勾选的商品不匹配"
                }
                run.step = CompareStep.CART_TARGET_TOTAL
            }
            CompareStep.CART_TARGET_TOTAL -> {
                status("${target.title}已选 "+run.panel!!.specs().joinToString(" ")+" · 正在核对合计")
                run.second = cartPrice(target,run.panel!!)
                if (run.second!=null && run.replay?.note=="已加购，合计待核") run.replay?.note="已加购"
                run.secondNote = if (run.second==null) "未读到稳定合计" else ""
                return if (run.first==null || run.second==null) "两边规格已核对，价格未核全" else "两边购物车已核对"
            }
            CompareStep.SEARCH -> {
                val q = product.evidence().getString("query")
                status("${target.title}全站搜索“$q”")
                ObservedSearch(target,ui,run.searchState,status,log,SearchRecovery(session)).execute(q)
                run.step = CompareStep.COLLECT
            }
            CompareStep.COLLECT -> {
                status("正在看${target.title}的搜索结果")
                collect()
                if (run.cards.isEmpty()) return "没有找到可核对的商品"
                run.step = if (run.order.isEmpty()) CompareStep.RANK else CompareStep.NEXT
            }
            CompareStep.RANK -> {
                rank(false)
                run.step = CompareStep.NEXT
            }
            CompareStep.NEXT -> {
                val decision = run.order.getOrNull(run.index) ?: return "已看完候选，未核到另一边价格"
                run.candidate = decision
                if (decision.getString("match") == "skip") throw CompareNext(decision.getString("reason"))
                status("${target.title} · 正在核对第 ${run.index+1}/${run.order.size} 件")
                openCandidate(current().listing)
                run.step = CompareStep.PANEL
            }
            CompareStep.PANEL -> {
                if (target==Store.JD && run.replay!=null) {
                    val goal=(listOf(product.item)+product.specs+"${product.qty}${product.unit}")
                        .filter { it.isNotBlank() }.distinct().joinToString(" ")
                    status("京东第 ${run.index+1} 件 · 正在核对规格\n目标 $goal")
                } else status("第 ${run.index+1} 件 · 核对款式、规格和 ${run.qty}${run.unit}")
                run.visit.guard()
                panel()
                run.step = if (run.replay!=null) CompareStep.INVENTORY else CompareStep.TARGET_CART
            }
            CompareStep.INVENTORY, CompareStep.RECONCILE -> engine.inspect()
            CompareStep.RESTORE -> engine.restore()
            CompareStep.TARGET_CART -> {
                val item = run.panel!!
                status("${target.title}核购物车 · "+item.getString("reason"))
                val (price,why) = quote(target,item,current().listing.shop)
                if (price == null) throw CompareNext(why)
                run.second = price
                return "比价完成"
            }
            else -> error("Not a destination step")
            }
        } catch (e:CompareNext) {
            if (!run.canSkip) throw CompareHold(e.hint)
            log("candidate_result id="+run.candidate?.optInt("id")+" result=skip")
            run.skip(e.hint)
            log("skip "+run.lastSkip)
            status(run.lastSkip)
            request("compare_control",run.token().put("action","skip"))
            delay(650)
        }
        return null
    }

    private fun current() = run.cards.values.elementAt(run.candidate!!.getInt("id")-1)

    private suspend fun rank(allowMore:Boolean):Boolean {
        status("正在对照主图和规格，共 ${run.cards.size} 件")
        val cards = run.cards.values.toList()
        val input = JSONArray(cards.mapIndexed { i,c -> JSONObject().put("id",i+1)
            .put("title",c.listing.title).put("shop",c.listing.shop) })
        val packing=System.nanoTime()
        val pairs = withContext(Dispatchers.Default) {
            // Two JPEG canvases at most. Preserve input IDs and ordering.
            cards.chunked(2).withIndex().chunked(2).flatMap { batch ->
                batch.map { (i,chunk) ->
                    async { ui.pair(chunk.map { it.photo },i*2+1) }
                }.awaitAll()
            }
        }
        log("rank packMs="+(System.nanoTime()-packing)/1_000_000+" cards="+cards.size+" pairs="+pairs.size)
        val decision=turn("rank",JSONObject().put("source",product.evidence()).put("cards",input),
            listOf(product.reference)+pairs,allowMore)
        if (decision.readAgain) return true
        run.order=decision.result.getJSONArray("items").objects()
        run.order.forEachIndexed { index, row ->
            log(PlatformCandidates.ranked(this.target,row.getInt("id"),index+1,row))
        }
        return false
    }

    private suspend fun collect() {
        val started=System.nanoTime()
        val selection=product.evidence()
        val query=selection.getString("query")
        for (i in 0..6) {
            val (p,cards)=observeResults(log) { attempt ->
                val page=if (i==0 && attempt==1) ui.page(target) else ui.next(target)
                if (ComparePopup.modal(page)) throw CompareHold("请处理当前弹窗后继续查看搜索结果")
                if (page.resultQueryMatches(query)==false)
                    throw CompareHold("搜索词已变，请回到本次搜索结果再继续")
                val empty=page.cells.any { it.label.contains("没有找到相关") || it.label.contains("无搜索结果") }
                val listings=page.listings()
                if (!empty && listings.isEmpty())
                    throw CompareHold("搜索结果还没稳定，请查看列表后继续","result_moving")
                page to session.readBatch(page,i+1)
            }
            // Keep the complete observed batch for ranking. A strong card only
            // ends pagination, it never changes the model's choice or permits a tap.
            val reason=when {
                cards.isEmpty() -> "no_new_cards"
                PlatformCandidates.enough(target,selection,cards.map { it.listing }) -> "strong_card"
                i==6 || run.cards.size>=8 -> "limit"
                p.scrollNode(true)==null -> "end"
                ("rank" to 0) in run.observations -> "observed_more"
                run.toolPlan && run.cards.size>=4 -> {
                    if (!rank(true)) "inspect" else {
                        // The model round-trip may outlive the results window.
                        val fresh=ui.next(target)
                        if (!p.sameResults(fresh,cards.map { it.listing },query))
                            throw CompareHold("搜索列表已变化，未继续滑动","result_changed")
                        status("正在补看一屏搜索结果")
                        if (!ui.act(target,fresh,ReadAction.FORWARD)) "scroll_rejected" else continue
                    }
                }
                !ui.act(target,p,ReadAction.FORWARD) -> "scroll_rejected"
                else -> continue
            }
            log("collect stop=$reason count="+run.cards.size+" screens="+(i+1)+" ms="+(System.nanoTime()-started)/1_000_000)
            break
        }
    }

    // Never persist pixels or carry this observation through a pause. The same
    // agent consumes it immediately in PANEL, before the model request.
    private data class Bound(val page:ComparePage,val photo:ProductRead?=null)
    private var resumedSheet:Bound?=null

    private fun pending(reason:String):Nothing {
        log("candidate_pending id="+run.candidate?.optInt("id")+" reason="+reason)
        run.secondNote=reason
        throw CompareExit("${target.title}候选待核，$reason")
    }

    private suspend fun readCandidate(page:ComparePage,recovering:Boolean,forceOcr:Boolean=false):ProductRead =
        try {
            if (forceOcr) ui.recoveryProduct(target,page) else ui.product(target,page)
        } catch (e:CompareHold) {
            if (!recovering || e.observation!="product_region") throw e
            pending("未识别到商品或规格区域")
        }

    private suspend fun recoverCandidate(wanted:Listing):Bound {
        val started=System.nanoTime()
        val id=run.candidate!!.getInt("id")
        fun assess(p:ComparePage,stage:String,lines:List<Cell> = emptyList()):CandidateBinding.Evidence {
            run.visit.guard()
            val result=if (canInspectDetail(p)) CandidateBinding.inspect(wanted,p,lines)
                else CandidateBinding.Evidence.PAGE
            log("candidate_resume id=$id stage=$stage reason=$result window=${p.window} sheet=${p.sheet} "+
                "panelSent=${run.visit.panelSent} ms="+(System.nanoTime()-started)/1_000_000)
            return result
        }
        fun changed():Nothing = throw CompareHold("商品页面已切换，请回到刚才的详情或跳过","candidate_window_changed")
        val first=ui.next(target)
        when (val result=assess(first,"tree")) {
            CandidateBinding.Evidence.MATCH -> return Bound(first)
            CandidateBinding.Evidence.PAGE, CandidateBinding.Evidence.MISSING -> Unit
            else -> pending(result.hint)
        }
        // One settling read. A switched app/window or conflicting identity must
        // never be overridden by the screenshot or the ranking model.
        val page=ui.next(target)
        if (page.identity!=first.identity) changed()
        when (val result=assess(page,"settled")) {
            CandidateBinding.Evidence.MATCH -> return Bound(page)
            CandidateBinding.Evidence.PAGE -> changed()
            CandidateBinding.Evidence.MISSING -> Unit
            else -> pending(result.hint)
        }
        val photo=readCandidate(page,recovering=true,forceOcr=true)
        val fresh=ui.next(target)
        if (!sameEvidence(page,fresh) || CandidateBinding.anchors(page)!=CandidateBinding.anchors(fresh)) changed()
        val verdict=assess(fresh,"visual",photo.localEvidence)
        if (verdict!=CandidateBinding.Evidence.MATCH) pending(verdict.hint)
        return Bound(fresh,photo)
    }

    private fun sameEvidence(before:ComparePage,after:ComparePage)=
        canInspectDetail(after) && before.identity==after.identity && before.sheet==after.sheet &&
            before.selected==after.selected && before.qty==after.qty &&
            before.options().map(before::label)==after.options().map(after::label)

    private suspend fun openCandidate(wanted:Listing) {
        val visit=run.visit
        val id=requireNotNull(run.candidate).getInt("id")
        val tag="id=$id rank="+(run.index+1)
        visit.guard()
        val resuming=visit.detailSent
        val detail=if (!resuming) {
            var page=ui.page(target)
            // Only leave a confirmed product when advancing to another candidate.
            // Never back out of an unexpected landing to replay a sent click.
            if (run.index>0) {
                for (i in 0..2) {
                    if (page.listings().isNotEmpty()) break
                    if (!page.isCartSurface() && !canInspectDetail(page)) break
                    ui.back(target)
                    page=ui.page(target)
                }
            }
            while (true) {
                val cards=page.listings()
                if (cards.isEmpty() || page.resultQueryMatches(product.evidence().getString("query"))==false)
                    throw CompareHold("请回到刚才的搜索列表再继续")
                val item=cards.singleOrNull { it.key==wanted.key }
                if (item!=null) {
                    if (!ui.dispatchVisit(target,page,ReadAction.DETAIL,item.node) {
                        log("candidate_dispatch $tag op=detail count=1")
                    }) throw CompareHold("商品卡片已变，未点击，请核对后继续")
                    break
                }
                if (visit.moves>=2 || page.scrollNode(false)==null) throw CompareNext("原商品卡片已变化")
                visit.moves++
                if (!ui.act(target,page,ReadAction.BACKWARD)) throw CompareNext("原商品卡片已变化")
                page=ui.next(target)
            }
            ui.waitPage(target,::canInspectDetail)
        } else {
            val bound=recoverCandidate(wanted)
            if (visit.panelSent && !bound.page.sheet)
                pending("规格入口已点过，未看到规格面板")
            if (bound.page.sheet) resumedSheet=bound
            bound.page
        }
        visit.cancelLanding()
        visit.guard()
        log("candidate_landing $tag kind="+if (detail.sheet) "panel" else "product")
        val button=detail.find(ReadAction.PANEL)
        if (!detail.sheet && button!=null && !visit.panelSent) {
            if (!ui.dispatchVisit(target,detail,ReadAction.PANEL,button) {
                log("candidate_dispatch $tag op=panel count=1")
            }) throw CompareHold("未能打开规格，请核对商品后手动展开")
            ui.waitPage(target) { it.sheet && canInspectDetail(it) }
            visit.cancelLanding()
        } else if (resuming && !detail.sheet && run.replay!=null) {
            pending("未找到安全的规格入口")
        }
        visit.guard()
    }

    private suspend fun panel(extra:Bound?=null) {
        val listing=current().listing
        val resumed=run.visit.detailSent && run.visit.sentRevision!=run.revision
        val bound=extra ?: if (resumed) resumedSheet ?: recoverCandidate(listing) else Bound(ui.page(target))
        resumedSheet=null
        val p=bound.page
        if (!canInspectDetail(p)) throw CompareHold("请回到候选商品详情再继续")
        if (run.replay!=null && !p.sheet) pending("未看到目标商品规格")
        val picture=bound.photo ?: readCandidate(p,resumed)
        val options = p.options()
        val controls = JSONArray(options.mapIndexed { i,n ->
            JSONObject().put("id",i+1).put("label",p.label(n)).put("selected",n.optBoolean("selected"))
        })
        val context = JSONObject().put("source",product.evidence()).put("candidate",run.candidate)
            .put("title",listing.title).put("shop",listing.shop).put("visible",JSONArray(picture.words))
            .put("controls",controls)
        val decision=turn("panel",context,listOf(product.reference,ui.encode(picture.crop)),
            extra==null && !resumed && p.sheet && picture.localEvidence.isEmpty())
        if (decision.readAgain) {
            run.visit.guard()
            val fresh=ui.next(target)
            if (!sameEvidence(p,fresh) || CandidateBinding.anchors(p)!=CandidateBinding.anchors(fresh))
                throw CompareHold("规格页已变化，未补读","candidate_window_changed")
            status("正在补读当前商品的规格")
            return panel(Bound(fresh,readCandidate(fresh,recovering=true,forceOcr=true)))
        }
        val item=decision.result
        run.event("candidate","第 ${run.index+1} 件 · "+listing.title,item.optString("reason"))
        if (item.getString("match") == "skip") throw CompareNext(item.getString("reason"))
        if (CompareResult.conflicts(run.selection!!.specs(),item.specs())) throw CompareNext("没有原选尺码")
        if (listing.shop.isNotBlank() && item.getString("shop").isNotBlank() &&
            CandidateBinding.shopKey(listing.shop) != CandidateBinding.shopKey(item.getString("shop"))) throw CompareNext("详情店铺已变")
        val refreshed = ui.page(target)
        if (!sameEvidence(p,refreshed)) throw CompareHold("商品详情已更新，请核对页面后继续","candidate_window_changed")
        if (resumed || extra!=null) {
            if (picture.localEvidence.isNotEmpty() && CandidateBinding.anchors(p)!=CandidateBinding.anchors(refreshed))
                pending("核对期间商品信息发生变化")
            val result=CandidateBinding.inspect(listing,refreshed,picture.localEvidence)
            if (result!=CandidateBinding.Evidence.MATCH) {
                log("candidate_resume stage=after_panel reason=$result")
                pending(result.hint)
            }
        }
        val ids = item.getJSONArray("optionIds")
        val labels = (0 until ids.length()).map { p.label(options[ids.getInt(it)-1]) }
        val replay=run.replay
        if (replay!=null) {
            if (item.optString("shop").isBlank()) item.put("shop",listing.shop)
            val expected=CartTarget(item.getString("shop"),item.getString("item"),item.specs(),run.qty)
            if (expected.item.keyText().length<2 || expected.specs.isEmpty())
                throw CompareNext("未能确认店铺、商品和规格")
            if (!item.optBoolean("needsEvidence") && labels.isEmpty() && !expected.specs.all { p.chosen(it) }) throw CompareNext("未找到对应规格控件")
            if (expected.shop.isBlank()) {
                run.panel = item
                throw CompareNext("店铺待确认，仅供参考，未加购或勾选")
            }
            replay.plan=item
            log("panel_result id=${run.candidate?.optInt("id")} match=${item.optString("match")} "+
                "needsEvidence=${item.optBoolean("needsEvidence")} specs=${expected.specs.size} options=${labels.size}")
            replay.labels=labels.ifEmpty { expected.specs }
            replay.window=p.window
            return
        }
        val completed = mutableListOf<String>()
        for (label in labels) {
            val page = ui.page(target)
            if (p.identity != page.identity) throw CompareNext("规格页已变化")
            val option = page.options().singleOrNull { page.label(it) == label }
                ?: throw CompareNext("规格不可选")
            if (!option.optBoolean("selected") && !ui.act(target,page,ReadAction.OPTION,option))
                throw CompareNext("规格已更新")
            completed += label
            val actual = ui.page(target)
            if (!actual.sheet || completed.any { chosen -> actual.selected.none { it.keyText().contains(chosen.keyText()) } })
                throw CompareNext("未确认所选规格")
        }
        run.panel = item
    }

}

internal class JdReproductionAgent(session:ComparisonSession):PlatformReproductionAgent(session) {
    override fun canInspectDetail(p:ComparePage)=p.pkg==Store.JD.pkg && p.detail &&
        !p.isCartSurface() && !p.protected && !p.blocked && !p.resultsHeader &&
        !p.jdSearchHome && !p.jdMainFrame
}

internal class TaobaoReproductionAgent(session:ComparisonSession):PlatformReproductionAgent(session) {
    override fun canInspectDetail(p:ComparePage)=p.pkg==target.pkg && p.detail &&
        !p.isCartSurface() && !p.protected && !p.blocked && !p.resultsHeader && !p.suggestions
}
