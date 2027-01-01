package com.dealpilot.mobile

import kotlinx.coroutines.*
import org.json.JSONArray
import org.json.JSONObject

/** Commit only the cards that were still visible at capture time. */
internal suspend fun ComparisonSession.readBatch(page:ComparePage,screen:Int,attempt:Int):List<Candidate> {
    val batch=page.listings().filter { it.key !in run.cards && it.node.box().bottom<=page.height*.96 }
        .take(8-run.cards.size)
    if (batch.isEmpty()) return emptyList()
    val cards=ui.cards(run.target,page,batch).filter { it.listing.title.isNotBlank() }
    if (attempt==1 && cards.any { it.placeholder }) {
        // Reacquire the visible listing and mask together, without scrolling.
        log("results incomplete_image count="+cards.count { it.placeholder })
        delay(350)
        throw CompareHold("商品主图正在加载","result_resample")
    }
    if (cards.isEmpty()) {
        // The entire viewport turned over mid-shot. Re-sample without another
        // scroll. If we already have candidates, rank those when retries run out.
        if (attempt<RESULT_READ_LIMIT) throw CompareHold("正在重读当前商品卡","result_resample")
        if (run.cards.isEmpty()) throw CompareExit("未读到完整商品卡，未打开商品")
    }
    cards.forEach {
        run.cards[it.listing.key]=it.copy(screen=screen,resultWindow=page.window)
        log(PlatformCandidates.collected(run.target,run.cards.size,screen,it.listing))
    }
    return cards
}

/** Parameterize only the platform-specific decisions. Both agents use the
 * same cart evidence rules, write receipts and verification boundary. */
internal sealed class PlatformReproductionAgent(session:ComparisonSession):ComparisonAgent(session) {
    private val engine=ReplayEngine(run,ui,request,status,log)
    private var pickerOrigin:ComparePage?=null
    protected val product get()=requireNotNull(run.brief)
    protected abstract fun canInspectDetail(p:ComparePage):Boolean

    protected open fun seekDirection(page:ComparePage, wanted:Listing, visible:List<Listing>) =
        ReadAction.BACKWARD

    suspend fun start() {
        if (run.cartMode && run.replay==null) {
            status("正在打开"+target.title+"购物车")
            ui.launch(target)
            run.step=CompareStep.CART_TARGET
            return
        }
        val state=run.searchState
        state.awaitingForeground=true
        try {
            if (!openResultsLink()) {
                // Commit to the fallback before dispatch. A pause during either
                // launch must not send the link or the home Intent a second time.
                state.requireHome=true
                if (state.dispatched!=SearchLaunch.HOME) {
                    status("正在打开"+target.title+"首页")
                    ui.launchSearchHome(target)
                    state.dispatched=SearchLaunch.HOME
                } else log("search_home resume observing foreground")
            }
        } finally { state.awaitingForeground=false }
        run.step=CompareStep.SEARCH
    }

    /** A dispatched link survives cancellation. Re-observe the shop on resume,
     * keeping the same task and query but never reusing a previous frame. */
    private suspend fun openResultsLink():Boolean {
        val state=run.searchState
        if (!run.searchLink || !run.platformPlan || state.requireHome || state.dispatched==SearchLaunch.HOME) return false
        val query=run.activeQuery
        if (state.dispatched==SearchLaunch.LINK) {
            status("正在核对"+target.title+"搜索结果")
            log("search_link resume observing foreground")
        } else {
            val url=SearchLink.url(target,query) ?: return false
            status("正在打开"+target.title+"搜索结果")
            if (!ui.launchSearchLink(target,url)) {
                log("search_link fallback reason=unresolved")
                return false
            }
            // The phone also records this immediately after startActivity.
            state.dispatched=SearchLaunch.LINK
        }
        val limit=6
        var otherWindow:Int?=null
        // Allow one extra read only when the first clear mismatch arrives
        // at the limit. A lone old detail tree cannot undo a dispatched link.
        for (attempt in 1..limit+1) {
            if (attempt>1) delay(400)
            val previousOther=otherWindow
            otherWindow=null
            val raw=try { ui.next(target) } catch (e:CompareHold) {
                if (attempt>=limit || e.restart || e.observation !in setOf("window_switch","tree_timeout","window_moving","frame_changed")) throw e
                log("search_link wait issue="+e.observation)
                continue
            }
            if (raw.pkg!=target.pkg || raw.protected || raw.blocked || raw.state.optBoolean("protectedShop"))
                throw CompareHold("请先核对"+target.title+"的页面或验证提示","plan_protected")
            if (raw.window<0 || !raw.state.optBoolean("screenReady")) {
                if (attempt>=limit) throw CompareHold("请回到"+target.title+"搜索结果后继续","window_switch")
                continue
            }
            val page=if (ComparePopup.modal(raw)) session.resolveJdPopup(raw) else raw
            val landing=SearchLink.landing(page,target,query)
            log("search_link landing=$landing attempt=$attempt window="+page.window)
            when (landing) {
                SearchLink.Landing.WAIT -> if (attempt>=limit) break
                SearchLink.Landing.OTHER -> {
                    if (attempt>=limit && previousOther==page.window) {
                        log("search_link fallback reason=stable_other results="+page.resultsHeader+
                            " match="+page.resultQueryMatches(query)+" window="+page.window)
                        return false
                    }
                    otherWindow=page.window
                }
                SearchLink.Landing.EXACT, SearchLink.Landing.VERIFY_HEADER -> {
                    // Record only the submission. PlatformLoop checks a fresh
                    // query or header crop before it can collect any cards.
                    state.submitted=true
                    run.platformMemory.submission=product
                    return true
                }
            }
        }
        throw CompareHold(target.title+"搜索结果仍在加载，请稍后继续","search_unstable")
    }

    suspend fun executeStep():String? {
        check(run.clock.onTarget && product.task==run.id && product.site==source)
        try {
            // A pending entry may have opened a WebView sheet. Re-read the
            // current landing, never redispatch the entry or assume it added.
            val inspectLanding=run.visionPicker && run.step==CompareStep.NEXT && run.visit.hasPanel &&
                run.visit.detailSent && !run.visit.blocked && run.candidate!=null
            if (run.replay?.pickerPending==true && !inspectLanding) engine.inspectPickerOutcome()
            run.refreshInterruptedPanel()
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
                    val wanted=it.target(run.qty)
                    if (evidence.row.qty!=run.qty || !wanted.owns(evidence.row) &&
                        it.targetFocus?.matchesCheckedSku(target,wanted,evidence.row)!=true)
                        throw CompareHold("请只勾选刚才找到的商品，核对规格和件数后继续")
                }
                status("按${source.title}的选择核对${target.title}规格\n${run.itemText}")
                val context = cartContext(evidence).put("source",product.evidence())
                val item = model("cart_match",context,
                    listOf(product.reference,ui.encode(evidence.rowPhoto))+panelImages(evidence)+detailImages(evidence))
                verifySelection(item,evidence)
                if (item.getString("match")!="skip" &&
                    (run.legacySpecConflict(run.selection!!.specs(),item.specs()) || item.getInt("qty") != run.qty))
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
                val q = run.activeQuery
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
                if (run.step==CompareStep.RANK) run.step = CompareStep.NEXT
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
                if (target!=Store.JD || run.replay==null)
                    status("第 ${run.index+1} 件 · 核对款式、规格和 ${run.qty}${run.unit}")
                run.visit.guard()
                panel()
                run.step = afterPanel()
            }
            CompareStep.INVENTORY, CompareStep.RECONCILE -> engine.inspect()
            CompareStep.RESTORE -> try {
                engine.restore()
            } catch (_:ReplayEngine.OptionsChanged) {
                // An option can replace the rest of the matrix. Re-read it once,
                // never reuse a position or re-click a previously selected value.
                val replay=requireNotNull(run.replay)
                val before=replay.target(run.qty)
                val page=ui.next(target)
                if (page.window!=replay.window || !page.sheet || !page.belongs(before) ||
                    ComparePopup.blocking(page)) throw CompareHold("商品或规格窗口已切换，未继续选择")
                replay.replanOptions=true
                run.step=CompareStep.PANEL
                status("可选规格发生联动，正在重新核对已选项")
                log("panel_replan reason=options_changed")
                panel(Bound(page,readCandidate(page,true,true),true))
                run.step=if (run.cartFlow) afterPanel() else if (before==replay.target(run.qty) && replay.verified)
                    CompareStep.RESTORE else CompareStep.INVENTORY
            }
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
            // Anonymous sheets are invisible to the normal detail/list back loop.
            if (run.replay?.visual!=null && run.step in setOf(CompareStep.PANEL,CompareStep.RESTORE)) {
                val current=ui.next(target)
                val replay=requireNotNull(run.replay)
                if (current.window==replay.window) {
                    val live=ui.readPicker(target,current)
                    val bound=if (run.visionPicker) live!=null && replay.visual?.chosen?.sameVisionContent(live)==true
                        else live?.panel==true
                    if (bound) ui.back(target)
                }
            }
            log("candidate_result id="+run.candidate?.optInt("id")+" result=skip")
            pickerOrigin=null
            run.skip(e.hint)
            log("skip "+run.lastSkip)
            val next=run.order.drop(run.index).any { it.optString("match")!="skip" }
            status(if (next && e.hint.endsWith("当前无货或不可选")) "该规格不可选，换一家核对" else run.lastSkip)
            request("compare_control",run.token().put("action","skip"))
            delay(650)
        }
        return null
    }

    private fun current() = run.cards.values.elementAt(run.candidate!!.getInt("id")-1)

    // A model may flag a covered crop, never a close button or a tap point.
    // Keep the rejected batch out of the next ranking, including after a pause.
    private suspend fun refreshJdCards() {
        val revision=run.revision
        val prior=run.cards.values.toList()
        val window=prior.lastOrNull()?.resultWindow
        fun guard() {
            if (!run.checkRankOcclusion || !run.rankObscured || run.revision!=revision ||
                run.current!=Store.JD || run.pause.isNotEmpty() || run.interrupted || run.written ||
                run.replay?.locked!=false || !run.replay?.pending.isNullOrEmpty() ||
                run.platformMemory.submission!==product || !run.searchState.submitted ||
                window==null || window<0 || run.calls>=run.stageLimit("rank") || run.clock.remaining<=12000)
                throw CompareHold("京东搜索结果已变化，未打开商品","rank_refresh_changed")
        }
        guard()
        status("京东商品被遮挡，正在重新查看")
        val first=ui.next(target)
        guard()
        if (first.window!=window || first.pkg!=Store.JD.pkg)
            throw CompareHold("请回到京东本次搜索列表","results_window")
        val page=session.resolveJdPopup(first)
        guard()
        if (page.window!=window || !SearchHeader.available(page,true) ||
            !page.sameResultPage(page,run.activeQuery))
            throw CompareHold("请露出京东本次搜索结果后继续","rank_refresh_changed")
        val current=page.listings().associateBy { it.key }
        val visible=prior.filter { it.resultWindow==window }.mapNotNull { c ->
            current[c.listing.key]?.takeIf { it.node.box().bottom<=page.height*.96 }
        }
        if (visible.isEmpty()) throw CompareHold("当前列表未找到原候选，未打开商品","rank_refresh_changed")
        val fresh=ui.cards(target,page,visible)
        guard()
        if (fresh.size!=visible.size || fresh.any { it.placeholder } ||
            fresh.map { it.listing.key }!=visible.map { it.key })
            throw CompareHold("京东商品图仍被遮挡，请核对后继续","rank_obscured")
        val screen=prior.last().screen
        run.cards.clear()
        for (card in fresh) run.cards[card.listing.key]=card.copy(screen=screen,resultWindow=page.window)
        run.rankObscured=false
        log("rank_refresh verified=true cards="+fresh.size)
    }

    private suspend fun rank(allowMore:Boolean):Boolean {
        if (run.rankObscured) refreshJdCards()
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
        val context=JSONObject().put("source",product.evidence()).put("cards",input)
        val article=PickerEvidence.article(product)?.takeIf {
            run.step==CompareStep.RANK && run.groupChecks && run.searchLink && run.refinedArticle==null &&
                run.platformMemory.turns<4 && run.calls+2<run.stageLimit("rank") && run.clock.remaining>35000 &&
                !it.equals(run.activeQuery,true) && SearchLink.url(target,it)!=null
        }
        if (article!=null) context.put("refineArticle",article)
        if (run.checkRankOcclusion) context.put("checkOcclusion",true)
        val decision=turn("rank",context,listOf(product.reference)+pairs,allowMore)
        if (decision.readAgain) {
            if (!run.checkRankOcclusion) return true
            run.rankObscured=true
            return rank(false)
        }
        if (article!=null && decision.result.optString("refineArticle")==article) {
            run.refineSearch(article)
            status("暂未找到明确同款，按原商品货号补搜一次")
            log("rank refine_article=true")
            return false
        }
        run.order=decision.result.getJSONArray("items").objects()
        run.order.forEachIndexed { index, row ->
            log(PlatformCandidates.ranked(this.target,row.getInt("id"),index+1,row))
        }
        return false
    }

    private suspend fun collect() {
        val started=System.nanoTime()
        val selection=product.evidence()
        val query=run.activeQuery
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
                page to session.readBatch(page,i+1,attempt)
            }
            // Keep the complete observed batch for ranking. A strong card only
            // ends pagination, it never changes the model's choice or permits a tap.
            val reason=when {
                cards.isEmpty() -> "no_new_cards"
                !run.imageMatch && PlatformCandidates.enough(target,selection,cards.map { it.listing }) -> "strong_card"
                i==6 || run.cards.size>=8 -> "limit"
                p.scrollNode(true)==null -> "end"
                ("rank" to 0) in run.observations -> "observed_more"
                run.toolPlan && run.cards.size>=4 -> {
                    if (!rank(true)) "inspect" else {
                        // The model round-trip may outlive the results window.
                        val fresh=ui.next(target)
                        if (!p.sameResultPage(fresh,query))
                            throw CompareHold("未确认本次搜索页，未继续滑动","result_changed")
                        status("正在补看一屏搜索结果")
                        if (fresh.listings().none { it.key in run.cards }) {
                            // This legacy route has no submitted-window receipt.
                            // Require the query before taking a whole replacement screen.
                            if (fresh.resultQueryMatches(query)!=true)
                                throw CompareHold("未确认本次搜索词，未继续滑动","query_unbound")
                            continue
                        }
                        if (!ui.act(target,fresh,ReadAction.FORWARD,q=query)) "scroll_rejected" else continue
                    }
                }
                !ui.act(target,p,ReadAction.FORWARD,q=query) -> "scroll_rejected"
                else -> continue
            }
            log("collect stop=$reason count="+run.cards.size+" screens="+(i+1)+" ms="+(System.nanoTime()-started)/1_000_000)
            break
        }
    }

    // Never persist pixels or carry this observation through a pause. The same
    // agent consumes it immediately in PANEL, before the model request.
    private data class Bound(val page:ComparePage,val photo:ProductRead?=null,val modelChecked:Boolean=false)
    private var resumedSheet:Bound?=null

    private fun pending(reason:String):Nothing {
        log("candidate_pending id="+run.candidate?.optInt("id")+" reason="+reason)
        run.secondNote=reason
        throw CompareExit("${target.title}候选待核，$reason")
    }

    private suspend fun readCandidate(page:ComparePage,recovering:Boolean,forceOcr:Boolean=false,entry:Boolean=false):ProductRead =
        try {
            if (entry) ui.entryProduct(target,page)
            else if (forceOcr) ui.recoveryProduct(target,page) else ui.product(target,page)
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
        val first=session.resolveJdPopup(ui.next(target))
        if (run.identityPlan) {
            val p=if (canInspectDetail(first)) first else session.resolveJdPopup(ui.next(target))
            if (first.identity!=p.identity || !canInspectDetail(p)) changed()
            return verifyIdentity(p)
        }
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

    // The two pictures belong to the target store. The source item and its
    // desired options are intentionally absent from this read-only question.
    private suspend fun verifyIdentity(page:ComparePage):Bound {
        val revision=run.revision
        val id=run.candidate!!.getInt("id")
        val card=current()
        fun checkPage(p:ComparePage) {
            run.visit.guard()
            if (revision!=run.revision || run.candidate?.optInt("id")!=id || !run.visit.detailSent ||
                run.interrupted || run.pause.isNotBlank() || run.written || run.replay?.locked!=false ||
                run.replay?.pending?.isNotBlank()==true || p.state.optBoolean("truncated") ||
                !p.state.optBoolean("screenReady") || p.state.optBoolean("protectedShop") ||
                ComparePopup.blocking(p) || !sameEvidence(page,p) ||
                !CandidateBinding.sameEntryProduct(page,p))
                throw CompareHold("当前商品已变化，请确认后继续","identity_stale")
        }
        checkPage(page)
        if (run.calls>=run.callLimit-1) pending("本轮识别次数不足，无法再核对商品和规格")
        status("正在对照京东搜索卡和当前商品")
        val photo=readCandidate(page,true,forceOcr=true)
        checkPage(session.resolveJdPopup(ui.next(target)))
        val words=(photo.words+photo.localEvidence.map { it.text })
            .filter { ComparePage.safeText(it) && !Regex("""[\p{Cc}]|登录|验证|密码|www\.""").containsMatchIn(it) }
            .distinct().take(32)
        val context=JSONObject().put("id",id).put("sheet",page.sheet).put("visible",JSONArray(words))
        val response=model("page_identity",context,listOf(ui.encode(card.photo),ui.encode(photo.crop)))
        val fresh=session.resolveJdPopup(ui.next(target))
        checkPage(fresh)
        val verdict=response.optString("verdict")
        log("candidate_identity id=$id result=$verdict window=${fresh.window}")
        when (verdict) {
            "MATCH" -> return Bound(fresh,photo,true)
            "DIFFERENT" -> pending("当前商品与刚打开的搜索候选不一致")
            else -> pending("模型未能核实当前商品与搜索候选一致")
        }
    }

    private suspend fun waitDetail(sheet:Boolean=false):ComparePage {
        val p=ui.waitPage(target) {
            (target==Store.JD || run.cartVision) && ComparePopup.blocking(it) || canInspectDetail(it) && (!sheet || it.sheet)
        }
        val page=session.resolveJdPopup(p)
        if (canInspectDetail(page) && (!sheet || page.sheet)) return page
        throw CompareHold("弹窗已关闭，请确认当前商品后继续","jd_detail_changed")
    }

    private fun sameEvidence(before:ComparePage,after:ComparePage)=
        canInspectDetail(after) && before.identity==after.identity && before.sheet==after.sheet &&
            before.selected.sorted()==after.selected.sorted() && before.qty==after.qty &&
            before.options().map(before::label).sorted()==after.options().map(after::label).sorted()

    /** Both stores use the same evidence and one-shot visit. A bounded product
     * scroll may reveal the SKU row but never authorizes a write or a second tap. */
    private suspend fun chooseEntry(first:ComparePage,tag:String) {
        val rev=run.revision
        val id=run.candidate!!.getInt("id")
        val replay=requireNotNull(run.replay)
        fun guard(p:ComparePage) {
            run.visit.guard()
            run.visit.verifyLanding(p)
            if (run.revision!=rev || run.candidate?.optInt("id")!=id || run.step!=CompareStep.NEXT ||
                run.interrupted || run.pause.isNotEmpty() || replay.locked || replay.pending.isNotEmpty() ||
                run.written || !run.visit.detailSent || !canInspectDetail(p) || p.state.optBoolean("truncated") ||
                !p.state.optBoolean("screenReady") || p.state.optBoolean("protectedShop") || ComparePopup.blocking(p))
                throw CompareHold("请核对当前商品后继续","entry_changed")
        }
        var page=first
        if (run.panelScan && run.visit.hasPanel) {
            return FullPicker(session,engine).inspect(first)
        }
        // A read invalidated before scrolling does not consume the search.
        // Only a successful second-turn scroll grants a final view of its result.
        var observeAfterSeek=false
        for (attempt in 1..3) {
            if (attempt==3 && !observeAfterSeek) break
            guard(page)
            if (run.calls>=run.callLimit-1) pending("剩余次数不足以核对商品和规格")
            val seek=!run.panelScan && run.skuVision && !run.visit.soughtSpecs
            val look=run.observeCurrent(page) {
                readCandidate(page,true,forceOcr=true,entry=run.skuVision)
            }
            if (look==null) {
                log("sku_entry $tag attempt=$attempt discarded=scroll")
                val next=session.resolveJdPopup(ui.next(target))
                if (next.identity!=page.identity) throw CompareHold("商品窗口已变化，未点击","entry_window")
                page=next
                continue
            }
            val photo=look
            fun scoped(p:ComparePage)=if (run.allowPlainPicker) p.forPicker(true) else p.withPrompt(photo.prompt)
            page=scoped(page)
            val probe=SkuEntry.probe(page)
            fun review(p:ComparePage)=run.imageMatch && run.panelScan && !run.visit.soughtSpecs && SkuEntry.reviewSheet(p)
            val reviewing=review(page)
            val lookup=run.shopLookup && current().listing.shop.isBlank() && !reviewing && !run.visit.soughtSpecs
            val merchant=if (lookup) CandidateBinding.observedShop(page,photo.localEvidence.map { it.label }) else null
            val shopRead=lookup && run.visit.soughtShop
            val findShop=lookup && merchant==null && !shopRead && attempt<=2 &&
                run.calls+1<run.stageLimit("sku_entry")
            val imageAdd=photo.addLabel?.takeIf { run.panelScan && run.allowPlainPicker &&
                (probe.reason=="missing" || reviewing && photo.toolbar!=null && SkuEntry.imageEntry(page)) }
            fun choices(p:ComparePage)=when {
                review(p) -> SkuEntry.reviewChoices(attempt>=2)
                run.panelScan -> SkuEntry.addChoices(SkuEntry.picker(p)!=null || imageAdd!=null,attempt>=2,
                    findShop && imageAdd==null && SkuEntry.canSeek(p))
                else -> SkuEntry.choices(p,run.visit.hasPanel,attempt>=2,seek,
                    canRetrySeek=run.detailPicker && attempt==2)
            }
            val options=choices(page)
            if (run.panelScan && "OPEN_ADD_PICKER" !in options && !run.allowPlainPicker) {
                // Run 12-30: the button was there; auto-add was off after a cold resume.
                log("sku_add $tag attempt=$attempt unavailable=permission add="+run.replay?.add)
                if (run.canReallowAdd)
                    throw CompareHold("断线恢复后自动加购已关闭。商品和件数已重新核对，确认无误可点「允许自动加购并继续」","add_off_after_resume")
                throw CompareHold("本次未授权自动加购，请手动加购后继续","add_not_allowed")
            }
            if (run.panelScan && !reviewing && "OPEN_ADD_PICKER" !in options) {
                log("sku_add $tag attempt=$attempt unavailable="+probe.reason)
                if (attempt==1) { delay(350); page=session.resolveJdPopup(ui.next(target)); continue }
                if (probe.reason=="sheet")
                    throw CompareHold("无法区分详情底栏和规格窗，请确认是否已展开规格，未点击加购","add_entry_sheet")
                throw CompareHold("没有定位到可用的「加入购物车」，请露出详情页底栏","add_entry_missing")
            }
            if (probe.reason=="unavailable") log("sku_block $tag reason="+SkuEntry.blockedBy(page))
            val visible=(listOfNotNull(merchant,photo.prompt?.text)+photo.words+photo.localEvidence.map { it.text }).filter {
                ComparePage.safeText(it) && !Regex("""[\p{Cc}]|登录|验证|密码|www\.""").containsMatchIn(it)
            }.distinct().take(32)
            val ctx=JSONObject().put("id",id).put("sheet",page.sheet).put("inline",page.inlineSpecs)
                .put("choices",JSONArray(options)).put("visible",JSONArray(visible)).put("attempt",attempt)
            val images=mutableListOf(ui.encode(current().photo),ui.encode(photo.crop))
            if (run.skuVision) {
                ctx.put("entry",if (imageAdd!=null && !reviewing) "plain" else probe.reason).put("toolbar",photo.toolbar!=null)
                    .put("sought",run.visit.soughtSpecs)
                if (run.detailPicker) ctx.put("detailPicker",true)
                if (shopRead) ctx.put("shopRead",true)
                photo.toolbar?.let { images+=ui.encode(it) }
            }
            log("sku_offer $tag attempt=$attempt entry=${probe.reason} toolbar=${photo.toolbar!=null} "+
                "choices="+options.joinToString(",")+" identified="+replay.identified+" plainAllowed="+run.allowPlainPicker)
            status(if (shopRead) "正在核对"+target.title+"商品和店铺"
                else if (reviewing) "正在核对"+target.title+"商品和规格窗"
                else if (run.panelScan) "正在核对"+target.title+"商品和底部「加入购物车」"
                else "正在核对"+target.title+"商品和选规格入口")
            val result=run.observeCurrent(page) { model("sku_entry",ctx,images) }
            val requested=result?.optString("action") ?: "REOBSERVE"
            val fresh=scoped(session.resolveJdPopup(ui.next(target)))
            guard(fresh)
            if (page.identity!=fresh.identity) throw CompareHold("商品窗口已变化，未点击","entry_window")
            val verdict=result?.optString("verdict").orEmpty()
            val surface=result?.optString("surface").orEmpty()
            val action=if (reviewing) SkuEntry.reviewAction(requested,verdict,surface,photo.toolbar!=null)
                else if (shopRead) requested
                else SkuEntry.action(requested,verdict,options,run.allowPlainPicker)
            val changed=CandidateBinding.entryChange(page,fresh)
            val retry=when {
                result==null -> "scroll"
                action=="REOBSERVE" -> if (verdict.isEmpty()) "invalid" else "requested"
                action=="SKIP" && verdict!="DIFFERENT" && !shopRead && "FIND_SHOP" !in options -> "unresolved"
                !sameEvidence(page,fresh) -> "selection"
                changed!=null -> "changed_$changed"
                reviewing && action=="OPEN_ADD_PICKER" && (imageAdd==null || !SkuEntry.imageEntry(fresh)) -> "toolbar"
                probe.reason!=SkuEntry.probe(fresh).reason ||
                    options!=choices(fresh) -> "controls"
                else -> "none"
            }
            log("sku_entry $tag attempt=$attempt action=$action verdict=$verdict retry=$retry window="+fresh.window+
                " requested=$requested"+if (reviewing) " surface=$surface" else "")
            if (retry!="none") {
                page=fresh.withPrompt(null)
                continue
            }
            if (action=="SKIP" && verdict=="DIFFERENT")
                throw CompareNext("当前商品与刚打开的搜索卡不一致")
            if (action=="SKIP" || shopRead && merchant==null)
                throw CompareNext("未确认可回查的店铺，未加购")
            if ((if (reviewing) requested else action) !in options || verdict!="MATCH")
                throw CompareHold("商品入口与当前页面不符，未点击","entry_unbound")
            if (reviewing && action=="INSPECT") {
                run.visit.adoptPanel(fresh)
                replay.viaPicker=true
                log("sku_opened $tag observed=true window="+fresh.window)
                return FullPicker(session,engine).inspect(fresh)
            }
            val seekShop=action=="FIND_SHOP"
            if (run.panelScan && action!="OPEN_ADD_PICKER" && !seekShop)
                throw CompareHold("需要先确认当前商品的加购按钮","entry_unbound")
            if (action=="FIND_SPEC" || seekShop) {
                val node=fresh.scrollNode(true) ?: throw CompareHold("未找到可滚动的区域，请停在当前商品后继续")
                status("正在查找"+target.title+if (seekShop) "商品的店铺名称" else "商品的规格栏")
                // Reserve before dispatch: a pause can cancel the animation wait after Android has scrolled.
                if (seekShop) run.visit.soughtShop=true else run.visit.soughtSpecs=true
                val sent=ui.act(target,fresh,ReadAction.FORWARD,node)
                log("sku_seek $tag sent=$sent action=$action")
                if (!sent && seekShop) throw CompareNext("无法补查商品店铺，未加购")
                if (!sent) run.visit.soughtSpecs=false
                observeAfterSeek=sent && attempt==2
                val next=session.resolveJdPopup(ui.next(target))
                if (fresh.identity!=next.identity) throw CompareHold("查找时商品窗口已变化","entry_window")
                page=next
                continue
            }
            if (action=="INSPECT") {
                resumedSheet=Bound(fresh,photo,true)
                return
            }
            val picker=action=="OPEN_ADD_PICKER"
            val button=if (picker) fresh.let(SkuEntry::picker) else fresh.find(ReadAction.PANEL)
            if (button==null && imageAdd==null) { page=fresh.withPrompt(null); continue }
            status(if (picker) "正在点「加入购物车」并核对是否弹出规格窗" else "正在展开商品规格")
            val onSent:()->Unit={
                replay.viaPicker=picker
                if (lookup) run.visit.shopEvidence=merchant?.let { fresh to it }
                if (run.cartFlow) pickerOrigin=fresh
                replay.plainPicker=picker && (probe.reason=="plain" || imageAdd!=null)
                if (replay.plainPicker) replay.pickerSent()
                replay.pickerRequirement=if (picker) fresh.skuPrompt?.text else null
                log("candidate_dispatch $tag op=panel picker=$picker count=1")
            }
            val sent=if (imageAdd!=null) ui.tapDetailAdd(target,fresh,imageAdd,onSent)
                else ui.dispatchVisit(target,fresh,ReadAction.PANEL,requireNotNull(button),onSent)
            if (!sent) {
                if (run.visionPicker && run.visit.panelSent) return FullPicker(session,engine).inspect(fresh)
                if (run.visit.panelSent) pending("已请求展开规格，未确认结果")
                page=session.resolveJdPopup(ui.next(target))
                continue
            }
            if (run.panelScan) {
                return FullPicker(session,engine).inspect(fresh)
            }
            if (picker && run.visualPicker && inspectPicker(fresh,tag)) return
            val landing=if (replay.pickerPending) engine.pickerLanding()
                else ui.waitPage(target) { ComparePopup.blocking(it) || SkuEntry.opened(it) }
            run.visit.cancelLanding()
            val panel=session.resolveJdPopup(landing)
            if (replay.pickerPending && SkuEntry.directResult(panel)) engine.inspectPickerOutcome()
            guard(panel)
            if (!SkuEntry.opened(panel)) throw CompareHold("规格层还未展开，未重复点击","picker_pending")
            replay.sheetSeen()
            log("sku_opened $tag picker=$picker window="+panel.window)
            resumedSheet=Bound(panel,modelChecked=true)
            return
        }
        throw CompareHold("这件商品的规格入口还没确认，请停在本件详情后继续","entry_unresolved")
    }

    /** Run d82fade8: JD asked for a check right after the candidate tap; the user passed it and the
     * product page was open, yet the run kept refusing. Never tap again here. If the product page is
     * now in front, continue read-only (the entry check still verifies it is this product); if the
     * results list is in front instead, move on to the next candidate. */
    private suspend fun resumeAfterCheck(tag:String) {
        val visit=run.visit
        if (target!=Store.JD || !visit.checkBlocked || !visit.detailSent || visit.hasPanel) return
        val page=ui.page(target)
        if (page.pkg!=target.pkg || page.protected || page.blocked) return
        when {
            page.detail && !page.sheet && !page.isCartSurface() && !page.resultsHeader -> {
                if (visit.passedCheck()) log("visit_resumed after_check $tag window="+page.window)
            }
            page.resultsHeader || page.listings().isNotEmpty() -> {
                log("visit_skipped after_check $tag")
                throw CompareNext("安全验证后没有进入这件商品，已跳到下一件")
            }
        }
    }

    private suspend fun openCandidate(wanted:Listing) {
        val visit=run.visit
        val id=requireNotNull(run.candidate).getInt("id")
        val tag="id=$id rank="+(run.index+1)
        if (visit.blocked) resumeAfterCheck(tag)
        visit.guard()
        val resuming=visit.detailSent
        visit.picker?.let { session ->
            if (visit.hasPanel && run.panelScan) return FullPicker(this.session,engine).inspect(session.detail)
            if (visit.panelSent && run.visualPicker && inspectPicker(session.detail,tag)) return
            throw CompareHold("请回到已打开的规格窗后继续","picker_changed")
        }
        if (resuming && run.visionPicker && visit.hasPanel)
            return FullPicker(session,engine).inspect(ui.next(target))
        val detail=if (!resuming) {
            var page=session.resolveJdPopup(ui.page(target))
            // Only leave a confirmed product when advancing to another candidate.
            // Never back out of an unexpected landing to replay a sent click.
            if (run.index>0) {
                for (i in 0..2) {
                    if (page.listings().isNotEmpty()) break
                    if (!page.isCartSurface() && !canInspectDetail(page)) break
                    ui.back(target)
                    page=session.resolveJdPopup(ui.page(target))
                }
            }
            var refreshes=0
            suspend fun reread(reason:String):ComparePage {
                if (refreshes++>=3 || visit.detailSent)
                    throw CompareHold("未能定位目标商品，未点击，请确认后继续","results_unstable")
                log("candidate recheck=$refreshes reason=$reason window=${page.window}")
                val fresh=ui.next(target)
                if (fresh.identity!=page.identity)
                    throw CompareHold("窗口已切换，请确认搜索列表后继续","results_window")
                return fresh
            }
            while (true) {
                page=session.resolveJdPopup(page)
                val cards=page.listings()
                if (page.resultQueryMatches(run.activeQuery)==false)
                    throw CompareHold("请回到刚才的搜索列表再继续")
                if (cards.isEmpty()) {
                    if (page.isCartSurface() || page.blocked || page.protected ||
                        page.detail && !page.resultsHeader || page.suggestions)
                        throw CompareHold("请回到刚才的搜索列表再继续")
                    page=reread("list_loading")
                    continue
                }
                val item=cards.singleOrNull { it.key==wanted.key }
                    ?: if (run.identityPlan) CandidateBinding.refreshedCard(wanted,cards) else null
                if (item!=null) {
                    if (wanted.visualAnchor!=null) {
                        val live=ui.cards(target,page,listOf(item)).singleOrNull()
                        if (target!=Store.TB || live==null || live.placeholder ||
                            live.listing.key!=wanted.key || live.listing.title.keyText()!=wanted.title.keyText())
                            throw CompareHold("淘宝商品标题已变化，未点击，请核对当前列表","detail_title_changed")
                    }
                    try {
                        if (!ui.dispatchVisit(target,page,ReadAction.DETAIL,item.node) {
                            log("candidate_dispatch $tag op=detail count=1")
                        }) throw CompareHold("商品卡片已变，未点击，请核对后继续")
                    } catch (e:CompareHold) {
                        if (visit.detailSent || e.observation!="detail_rebind") throw e
                        page=reread("rebind")
                        continue
                    }
                    break
                }
                val direction=seekDirection(page,wanted,cards)
                val forward=direction==ReadAction.FORWARD
                if (!forward && refreshes<2 && visit.moves==0) {
                    page=reread("candidate_missing")
                    continue
                }
                if (visit.moves>=2 || page.scrollNode(forward)==null)
                    throw CompareHold("没有找到第 ${run.index+1} 件的原商品卡，请核对列表后继续")
                visit.moves++
                if (forward) status("正在往下找第 ${run.index+1} 件商品")
                log("candidate_seek $tag direction=$direction attempt="+visit.moves)
                if (!ui.act(target,page,direction,q=if (forward) run.activeQuery else ""))
                    throw CompareHold("商品列表已更新，未点击，请核对后继续")
                val fresh=ui.next(target)
                if (fresh.identity!=page.identity)
                    throw CompareHold("窗口已切换，请确认搜索列表后继续","results_window")
                page=fresh
            }
            waitDetail()
        } else {
            val bound=if (run.cartVision) Bound(session.resolveJdPopup(ui.next(target))) else recoverCandidate(wanted)
            if (visit.hasPanel && !bound.page.sheet)
                pending("规格入口已点过，未看到规格面板")
            if (bound.page.sheet) resumedSheet=bound
            bound.page
        }
        if (run.visionPicker && !resuming) visit.readingDetail(detail) else visit.cancelLanding()
        visit.guard()
        log("candidate_landing $tag kind="+when {
            detail.inlineSpecs -> "inline"
            detail.sheet -> "panel"
            else -> "product"
        })
        if (run.cartVision) {
            try { chooseEntry(detail,tag) } finally {
                if (!visit.hasPanel) visit.cancelLanding()
            }
            return
        }
        val button=detail.find(ReadAction.PANEL)
        if (!detail.sheet && button!=null && !visit.panelSent) {
            if (!ui.dispatchVisit(target,detail,ReadAction.PANEL,button) {
                log("candidate_dispatch $tag op=panel count=1")
            }) throw CompareHold("未能打开规格，请核对商品后手动展开")
            waitDetail(sheet=true)
            visit.cancelLanding()
        } else if (resuming && !detail.sheet && run.replay!=null) {
            pending("未找到安全的规格入口")
        }
        visit.guard()
    }

    // Start with the screenshot immediately after a successful dispatch.
    // Native sheet recognition is optional, including for anonymous WebViews.
    private suspend fun inspectPicker(detail:ComparePage,tag:String):Boolean {
        val replay=requireNotNull(run.replay)
        val revision=run.revision
        val progress=run.visit.picker
        val moves=progress?.moves ?: mutableListOf()
        var window=progress?.window
        var stockCheck:PickerFrame?=null
        var stockShift=false
        var windowRetry=false
        var readAgain=false
        val goal=product.specs.joinToString(" ")
        suspend fun <T> readStable(read:suspend ()->T):T {
            try {
                return read()
            } catch (e:CompareHold) {
                if (!run.cartFlow || windowRetry || e.restart || e.observation !in
                    setOf("window_switch","window_moving","frame_changed") || replay.locked || run.written ||
                    run.revision!=revision || run.interrupted || run.pause.isNotBlank()) throw e
                windowRetry=true
                log("sku_window issue="+e.observation+" reobserve=true")
                delay(320)
                return read()
            }
        }
        repeat(6) { index ->
            val page=readStable { ui.next(target) }
            run.visit.verifyLanding(page)
            if (SkuEntry.directResult(page) && replay.pickerPending) engine.inspectPickerOutcome()
            if (window!=null && page.window!=window) {
                // A transient animation or system overlay may briefly replace the
                // root. Wait for our original window, never tap the replacement.
                if (run.cartFlow && !windowRetry && !page.protected && !page.blocked) {
                    windowRetry=true
                    log("sku_window transient=true reobserve=true")
                    delay(320)
                    return@repeat
                }
                throw CompareHold("请回到当前商品的规格窗后继续","picker_changed")
            }
            val frame=readStable { ui.readPicker(target,page) }
            if (frame==null) {
                if (window!=null) throw CompareHold("请回到当前规格窗，未重复加购","picker_changed")
                if (index==0) return@repeat
                return false
            }
            val last=moves.lastOrNull()
            val unchanged=last!=null && last.before.sameView(frame)
            if (unchanged && last.label==null && !last.alternate) {
                val retry=PickerMove(frame,null,true)
                if (!ui.movePicker(target,retry)) throw CompareHold("未能滚动规格窗")
                moves[moves.lastIndex]=retry
                delay(640)
                return@repeat
            }
            if (unchanged && last?.alternate==true) throw CompareHold("规格已滑到底，未找到 $goal")
            status(target.title+" · 正在看规格窗和库存\n目标 "+goal)
            val context=JSONObject().put("id",run.candidate!!.getInt("id"))
                .put("visible",JSONArray(frame.words)).put("options",JSONArray(frame.options.map { it.label }))
                .put("picked",JSONArray(moves.mapNotNull { it.label }))
            // Only a service that acknowledged the new picker contract accepts this field.
            if (stockCheck!=null && run.stockRecheck) context.put("stockConflict",true)
            val result=run.observeCurrent(page) { model("sku_view",context,listOf(ui.encode(frame.crop))) }
            if (revision!=run.revision || run.interrupted || run.pause.isNotBlank() || run.step!=CompareStep.NEXT ||
                replay.locked || run.written) throw CompareHold("比价状态已改变")
            val action=result?.optString("action") ?: "REOBSERVE"
            log("sku_view $tag turn="+(index+1)+" action=$action options="+frame.options.size+
                " panel="+frame.panel+" unavailable="+frame.unavailable)
            if (action=="MISSING")
                throw CompareExit("来源商品缺少"+requireNotNull(result).getString("missingSpec")+"，请在"+source.title+"确认该项后重比，未加购")
            if (action=="OTHER" || action=="REOBSERVE" || !frame.panel) {
                if (SkuEntry.opened(page) && window==null && action!="OTHER") return false
                if (!readAgain && action!="OTHER") {
                    readAgain=true
                    return@repeat
                }
                if (replay.pickerPending) engine.inspectPickerOutcome()
                if (window!=null) throw CompareHold("未能确认当前规格选项，请核对本件后继续","picker_unresolved")
                return false
            }
            // A screenshot and the model both saw the sheet. The first tap did not add.
            window=page.window
            if (run.visit.picker==null) run.visit.picker=PickerSession(detail,page.window,moves)
            replay.sheetSeen()
            run.visit.cancelLanding()
            val prior=stockCheck
            // Only the model can reject a target. Other sizes may be sold out.
            // A disagreement requires a second decision on a fresh screenshot.
            val conflict=action=="READY" && frame.unavailable || action=="OUT" && !frame.unavailable
            if (conflict && prior==null) {
                stockCheck=frame
                status("正在复核 $goal 的库存")
                log("sku_stock $tag conflict=$action reobserve=true")
                return@repeat
            }
            // A disappearing badge may change the OCR option count between
            // two OUT decisions. Require two consecutive stable observations.
            if (run.cartFlow && conflict && action=="OUT" && prior!=null && !stockShift &&
                prior.samePanel(frame) && !prior.sameView(frame) && run.canReadPicker) {
                stockShift=true
                stockCheck=frame
                log("sku_stock options_changed=true reobserve=true")
                return@repeat
            }
            if (conflict && (action!="OUT" || prior?.sameView(frame)!=true))
                throw CompareHold("目标规格库存提示仍有冲突，请核对本件后继续","stock_unresolved")
            stockCheck=null
            when (action) {
                "OUT" -> {
                    val current=readStable { ui.readPicker(target,ui.next(target)) }
                    if (current==null || !frame.sameView(current)) throw CompareHold("库存变化，正在等待重新核对")
                    status("$goal · 当前无货，继续看下一件")
                    ui.back(target)
                    throw CompareNext("$goal 当前无货或不可选")
                }
                "READY" -> {
                    val chosen=frame.option(requireNotNull(result).optInt("option"))?.label
                    replay.visual=PickerRoute(detail,moves.toList(),frame.copy(modelSelection=chosen))
                    replay.window=page.window
                    status("正在复核当前选中项和目标规格 $goal")
                    log("sku_ready $tag picks="+moves.count { it.label!=null }+" selected="+frame.evidence().size)
                    log("sku_opened $tag picker=true visual=true window="+page.window)
                    return true
                }
                "PICK","SCROLL" -> {
                    val label=if (action=="PICK") requireNotNull(result).optInt("option").let { id ->
                        frame.option(id)?.label ?: throw CompareHold("未找到对应规格选项")
                    } else null
                    if (label!=null && moves.any { it.label==label }) throw CompareHold("选中状态未更新，未重复点 $label")
                    val move=PickerMove(frame,label)
                    status(if (label==null) "正在规格窗内向下找 $goal" else "正在选择 $label，随后核对库存")
                    if (moves.size>=6) throw CompareHold("本件已到选规格次数上限，未继续点击")
                    if (!ui.movePicker(target,move)) {
                        if (readAgain) throw CompareHold("当前规格位置仍在变化，请核对后继续")
                        readAgain=true
                        return@repeat
                    }
                    moves+=move
                    if (label!=null) log("sku_pick $tag sent=true option="+result?.optInt("option"))
                    delay(680)
                }
                else -> throw CompareHold("规格判断无效，未点击")
            }
        }
        throw CompareHold("本次未选齐 $goal，已停止继续滚动")
    }

    private fun afterPanel():CompareStep {
        val replay=run.replay ?: return CompareStep.TARGET_CART
        if (!run.cartFlow) return CompareStep.INVENTORY
        if (replay.locked || run.written || replay.pickerPending || replay.pending.isNotBlank())
            throw CompareHold("加购结果待核，未再次提交")
        replay.inPlace=replay.canAdd
        log("panel_route inPlace="+replay.inPlace+" verified="+replay.verified+" scope="+replay.add)
        if (!replay.inPlace) {
            val plan=replay.plan
            if (plan?.optBoolean("needsEvidence")==true && replay.add!="off") {
                val gap=plan.optString("specGap").ifBlank { plan.optString("reason") }
                val chosen=plan.specs().joinToString("、").take(36)
                val why=if (plan.optString("identity")=="unknown") "未确认是同一商品" else "规格仍需核实"
                val summary=if (chosen.isBlank()) "" else target.title+"当前选中"+chosen+"。"
                throw CompareHold(summary+gap.take(40).let { if (it.isBlank()) "" else "$it。" }+
                    "$why，未加购。请核对或跳过","panel_unresolved")
            }
            return CompareStep.INVENTORY
        }
        if (pickerOrigin!=null && run.visit.sentRevision==run.revision)
            replay.proof=pickerOrigin?.takeIf { it.window==replay.window }?.detailProof(replay.target(run.qty))
        pickerOrigin=null
        if (replay.viaPicker) replay.pickerWindow=replay.window
        return CompareStep.RESTORE
    }

    private suspend fun planVisual(route:PickerRoute,retry:Boolean=true) {
        val replay=requireNotNull(run.replay)
        val listing=current().listing
        val frame=route.chosen
        val shop=if (run.imageMatch && listing.shop.isBlank())
            CandidateBinding.observedShop(route.detail,frame.words,run.visit.shopEvidence).orEmpty() else listing.shop
        val visible=if (listing.shop.isBlank() && shop.isNotBlank())
            (listOf(shop)+frame.words).distinct().take(32) else frame.words
        val controls=if (run.visionPicker) {
            if (frame.visionSelection.isEmpty()) PanelView.incomplete()
            JSONArray(frame.visionSelection.mapIndexed { i,name ->
                JSONObject().put("id",i+1).put("label",name).put("selected",true)
            })
        } else JSONArray(frame.options.mapIndexed { i,c ->
            JSONObject().put("id",i+1).put("label",c.label).put("selected",c.label in frame.evidence())
        })
        val context=JSONObject().put("source",product.evidence()).put("candidate",run.candidate)
            .put("title",listing.title).put("shop",listing.shop).put("visible",JSONArray(visible))
            .put("controls",controls)
        if (run.panelScan) {
            if (route.pages.isEmpty() || route.revision!=run.revision) PanelView.incomplete()
            context.put("panelPages",route.pages.size)
        }
        val decision=run.observeCurrent(frame.page) {
            turn("panel",context,listOf(product.reference)+route.photos(frame).map(ui::encode),false)
        }
        val refreshed=ui.readPicker(target,ui.next(target))
        if (run.visionPicker) {
            // panel must use the same evidence as READY. Never graft an older
            // selection onto a different frame or fall back to OCR options.
            if (decision==null || refreshed==null || !frame.sameVisionContent(refreshed))
                throw CompareHold("规格窗口已变化，请重新核对后继续","picker_changed")
            if (decision.readAgain) {
                if (!retry || run.calls>=run.stageLimit("panel"))
                    throw CompareHold("本件规格仍未核清，请核对后继续","panel_unresolved")
                return planVisual(route,false)
            }
        } else {
            if (refreshed==null || !frame.samePanel(refreshed)) throw CompareHold("已选规格变化，未确认加购")
            // A changed selection is asked about again below; unrelated drift is not "not seen".
            val changed=if (run.panelScan) !frame.sameChoice(refreshed) else !frame.sameView(refreshed)
            if (run.panelScan && !changed && !frame.sameView(refreshed)) log("panel_drift ignored "+frame.drift(refreshed))
            if (changed && !run.cartFlow) throw CompareHold("已选规格变化，未确认加购")
            if (changed || decision==null || decision.readAgain) {
                if (!retry || run.calls>=run.stageLimit("panel")) throw CompareHold("本件规格仍未核清，请核对后继续","panel_unresolved")
                val latest=PickerRoute(route.detail,route.moves,refreshed.copy(
                    modelSelection=frame.modelSelection.takeUnless { changed },earlierSelections=frame.earlierSelections),
                    route.pages,route.revision)
                replay.visual=latest
                log("panel_recheck visual=true reason="+if (changed || decision==null) "scroll" else "incomplete")
                return planVisual(latest,false)
            }
        }
        val item=decision.result
        if (item.optString("match")=="skip" || run.legacySpecConflict(product.specs,item.specs()))
            throw CompareNext(item.optString("reason","目标规格不匹配"))
        if (item.optString("shop").isBlank()) item.put("shop",listing.shop)
        if (run.imageMatch && listing.shop.isBlank() &&
            (shop.isBlank() || CandidateBinding.shopKey(item.optString("shop"))!=CandidateBinding.shopKey(shop)))
            throw CompareNext("未确认可回查的店铺，未加购")
        if (shop.isBlank() || CandidateBinding.shopKey(item.optString("shop"),target)!=CandidateBinding.shopKey(shop,target))
            throw CompareHold("店铺信息未核对，请确认当前商品的店铺","panel_unresolved")
        if (item.optString("item").keyText().length<2 || item.specs().isEmpty())
            throw CompareHold("商品或规格未核对，请核对本件后继续","panel_unresolved")
        replay.plan=item
        replay.labels=if (run.cartFlow) item.specs() else route.labels.ifEmpty { item.specs() }
        log("panel_result visual=true match="+item.optString("match")+" options="+controls.length())
        status("正在核对 "+item.specs().joinToString(" "))
    }

    private suspend fun panel(extra:Bound?=null) {
        run.replay?.visual?.let { return planVisual(it) }
        if (run.panelScan) PanelView.incomplete()
        val listing=current().listing
        val resumed=run.visit.detailSent && run.visit.sentRevision!=run.revision
        val first=extra ?: resumedSheet ?: if (resumed) recoverCandidate(listing) else Bound(session.resolveJdPopup(ui.page(target)))
        resumedSheet=null
        val bound=if (run.identityPlan && !first.modelChecked && extra==null && first.page.sheet &&
            canInspectDetail(first.page)) verifyIdentity(first.page) else first
        val p=bound.page
        if (!canInspectDetail(p)) throw CompareHold("请回到候选商品详情再继续")
        if (run.replay!=null && !p.sheet) pending("未看到目标商品规格")
        if (target==Store.JD && run.replay!=null && extra==null) {
            val goal=(listOf(product.item)+product.specs+"${product.qty}${product.unit}")
                .filter { it.isNotBlank() }.distinct().joinToString(" ")
            status("京东第 ${run.index+1} 件 · 正在核对规格\n目标 $goal")
        }
        val picture=bound.photo ?: readCandidate(p,resumed)
        val options = p.options()
        val controls = JSONArray(options.mapIndexed { i,n ->
            JSONObject().put("id",i+1).put("label",p.label(n)).put("selected",n.optBoolean("selected"))
        })
        val context = JSONObject().put("source",product.evidence()).put("candidate",run.candidate)
            .put("title",listing.title).put("shop",listing.shop).put("visible",JSONArray(picture.words))
            .put("controls",controls)
        if (run.replay?.replanOptions==true) context.put("optionsChanged",true)
        val decision=run.observeCurrent(p) {
            turn("panel",context,listOf(product.reference,ui.encode(picture.crop)),
                extra==null && !resumed && p.sheet && picture.localEvidence.isEmpty())
        }
        if (decision==null && (extra!=null || run.calls>=run.callLimit))
            throw CompareHold("规格还在滚动，请停在当前商品后继续","panel_moving")
        if (decision==null || decision.readAgain) {
            run.visit.guard()
            val fresh=session.resolveJdPopup(ui.next(target))
            if (p.identity!=fresh.identity || !canInspectDetail(fresh) || !fresh.sheet ||
                !CandidateBinding.sameEntryProduct(p,fresh) ||
                decision!=null && (!sameEvidence(p,fresh)))
                throw CompareHold("规格页已变化，未补读","candidate_window_changed")
            status("正在补读当前商品的规格")
            return panel(Bound(fresh,readCandidate(fresh,recovering=true,forceOcr=true)))
        }
        val item=decision.result
        run.event("candidate","第 ${run.index+1} 件 · "+listing.title,item.optString("reason"))
        if (item.getString("match") == "skip") throw CompareNext(item.getString("reason"))
        if (run.legacySpecConflict(run.selection!!.specs(),item.specs())) throw CompareNext("没有原选尺码")
        if (listing.shop.isNotBlank() && item.getString("shop").isNotBlank() &&
            CandidateBinding.shopKey(listing.shop) != CandidateBinding.shopKey(item.getString("shop"))) throw CompareNext("详情店铺已变")
        val refreshed = session.resolveJdPopup(ui.page(target))
        if (!sameEvidence(p,refreshed)) throw CompareHold("商品详情已更新，请核对页面后继续","candidate_window_changed")
        if (run.identityPlan || run.cartVision) {
            if (ComparePopup.blocking(refreshed) || !CandidateBinding.sameEntryProduct(p,refreshed))
                pending("核对期间商品信息发生变化")
        } else if (resumed || extra!=null) {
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
                throw CompareHold("未能确认店铺、商品和规格，请核对本件后继续")
            if (!item.optBoolean("needsEvidence") && labels.isEmpty() && !expected.specs.all { p.chosen(it) }) throw CompareHold("未找到对应规格控件，请核对本件后继续")
            if (expected.shop.isBlank()) {
                run.panel = item
                throw CompareHold("店铺待确认，未加购或勾选")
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
    // JD restores the last visited card, which may precede the next ranked shop.
    // Screen numbers choose a direction only. A fresh listing still has to bind before any tap.
    override fun seekDirection(page:ComparePage, wanted:Listing, visible:List<Listing>):ReadAction {
        val goal=run.cards[wanted.key] ?: return ReadAction.BACKWARD
        if (goal.screen<=0 || goal.resultWindow!=page.window || !page.sameResultPage(page,run.activeQuery))
            return ReadAction.BACKWARD
        val screens=visible.mapNotNull { row ->
            run.cards[row.key]?.takeIf { it.resultWindow==page.window && it.screen>0 }?.screen
        }
        if (screens.isNotEmpty() && screens.all { it<goal.screen }) return ReadAction.FORWARD
        return ReadAction.BACKWARD
    }

    override fun canInspectDetail(p:ComparePage)=p.pkg==Store.JD.pkg && p.detail &&
        !p.isCartSurface() && !p.protected && !p.blocked && !p.resultsHeader &&
        !p.jdSearchHome && !p.jdMainFrame
}

internal class TaobaoReproductionAgent(session:ComparisonSession):PlatformReproductionAgent(session) {
    override fun canInspectDetail(p:ComparePage)=p.pkg==target.pkg && p.detail &&
        !p.isCartSurface() && !p.protected && !p.blocked && !p.resultsHeader && !p.suggestions
}
