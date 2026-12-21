package com.dealpilot.mobile

import kotlinx.coroutines.*
import org.json.JSONArray
import org.json.JSONObject

/** Parameterize only the platform-specific decisions. Both agents use the
 * same cart evidence rules, write receipts and verification boundary. */
internal sealed class PlatformReproductionAgent(session:ComparisonSession):ComparisonAgent(session) {
    private val engine=ReplayEngine(run,ui,request,status,log)
    protected val product get()=requireNotNull(run.brief)
    protected abstract fun canInspectDetail(p:ComparePage):Boolean

    suspend fun start() {
        status("正在打开"+target.title)
        ui.launch(target)
        run.step=if (run.cartMode && run.replay==null) CompareStep.CART_TARGET else CompareStep.SEARCH
    }

    suspend fun executeStep():String? {
        check(run.clock.onTarget && product.task==run.id && product.site==source)
        try {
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
                if (run.replay!=null) ObservedSearch(target,ui,run.searchState,status,log).execute(q)
                else search(q)
                run.step = CompareStep.COLLECT
            }
            CompareStep.COLLECT -> {
                status("正在看${target.title}的搜索结果")
                collect()
                if (run.cards.isEmpty()) return "没有找到可核对的商品"
                run.step = CompareStep.RANK
            }
            CompareStep.RANK -> {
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
                log("rank packMs="+(System.nanoTime()-packing)/1_000_000+" cards="+cards.size)
                run.order = model("rank",JSONObject().put("source",product.evidence()).put("cards",input),
                    listOf(product.reference)+pairs).getJSONArray("items").objects()
                run.order.forEachIndexed { index, row ->
                    log(PlatformCandidates.ranked(this.target,row.getInt("id"),index+1,row))
                }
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
                status("第 ${run.index+1} 件 · 核对款式、规格和 ${run.qty}${run.unit}")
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

    private suspend fun search(query: String) {
        var p = ui.page(target)
        if (p.listings().isNotEmpty() && p.searchField?.optString("value") == query) return
        for (i in 0..4) {
            if (p.searchField != null && p.globalSearch) break
            if (ui.act(target,p,ReadAction.SEARCH,q=query)) {
                p = ui.waitPage(target) { it.searchField != null && it.globalSearch }
                break
            }
            if (!ui.act(target,p,ReadAction.HOME)) {
                if (!p.cart && !p.detail && p.listings().isEmpty()) throw CompareHold("请打开"+target.title+"首页的全站搜索框")
                ui.back(target)
            }
            p = ui.page(target)
        }
        for (i in 1..2) {
            val field = p.searchField ?: throw CompareHold("请点开全站搜索框")
            if (!field.optBoolean("focused")) {
                ui.act(target,p,ReadAction.FOCUS,q=query)
                p = ui.page(target)
            }
            if (p.searchField?.optString("value")==query || ui.act(target,p,ReadAction.TYPE,q=query)) {
                p = ui.page(target)
                if (p.searchField?.optString("value")!=query) {
                    delay(350)
                    p=ui.page(target)
                }
                if (p.searchField?.optString("value") == query &&
                    ui.act(target,p,ReadAction.SUBMIT,q=query)) {
                    ui.waitPage(target) { !it.suggestions && (it.listings().isNotEmpty() ||
                        it.cells.any { n -> n.label.contains("没有找到相关") || n.label.contains("无搜索结果") }) }
                    return
                }
            }
            log("search attempt=$i focused="+p.searchField?.optBoolean("focused")+" readBack="+
                (p.searchField?.optString("value")==query)+" submit="+(p.find(ReadAction.SUBMIT)!=null))
            delay(420)
            p = ui.page(target)
        }
        throw CompareHold("请在${target.title}全站搜索框输入“$query”，点继续")
    }

    private suspend fun collect() {
        val query=product.evidence().getString("query")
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
                val batch=listings.filter { it.key !in run.cards && it.node.box().bottom <= page.height*.96 }
                    .take(8-run.cards.size)
                page to if (batch.isEmpty()) emptyList() else ui.cards(target,page,batch)
            }
            if (cards.isEmpty()) break
            cards.forEach {
                run.cards[it.listing.key] = it
                log(PlatformCandidates.collected(target,run.cards.size,i+1,it.listing))
            }
            if (PlatformCandidates.enough(target,product.evidence(),run.cards.values.map { it.listing })) {
                log("collect stop=strong_card count="+run.cards.size)
                break
            }
            if (i==6 || run.cards.size >= 8 || p.scrollNode(true) == null || !ui.act(target,p,ReadAction.FORWARD)) break
        }
    }

    private suspend fun openCandidate(wanted:Listing) {
        val visit=run.visit
        val id=requireNotNull(run.candidate).getInt("id")
        val tag="id=$id rank="+(run.index+1)
        visit.guard()
        if (!visit.detailSent) {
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
            val detail=ui.waitPage(target,::canInspectDetail)
            visit.guard()
            log("candidate_landing $tag kind="+if (detail.sheet) "panel" else "product")
            val button=detail.find(ReadAction.PANEL)
            if (!detail.sheet && button!=null) {
                if (!ui.dispatchVisit(target,detail,ReadAction.PANEL,button) {
                    log("candidate_dispatch $tag op=panel count=1")
                }) throw CompareHold("未能打开规格，请核对商品后手动展开")
                ui.waitPage(target) { it.sheet && canInspectDetail(it) }
            }
        } else {
            // Lost animation/landing callback. Only read the user's current page.
            val p=ui.page(target)
            val sameTitle=p.cells.any { it.text.keyText().contains(wanted.title.keyText()) }
            log("candidate_resume $tag readOnly=true matched="+sameTitle)
            if (!canInspectDetail(p) || !sameTitle || (run.replay!=null || visit.panelSent) && !p.sheet)
                throw CompareHold("已点过该商品，不会重复点击。请核对当前商品并展开规格，或跳过")
        }
        visit.guard()
    }

    private suspend fun panel() {
        val p = ui.page(target)
        if (!canInspectDetail(p)) throw CompareHold("请回到候选商品详情再继续")
        if (run.replay!=null && !p.sheet) throw CompareHold("请在目标商品点开已选规格后继续")
        val picture = ui.product(target,p)
        val options = p.options()
        val controls = JSONArray(options.mapIndexed { i,n ->
            JSONObject().put("id",i+1).put("label",p.label(n)).put("selected",n.optBoolean("selected"))
        })
        val listing = current().listing
        val context = JSONObject().put("source",product.evidence()).put("candidate",run.candidate)
            .put("title",listing.title).put("shop",listing.shop).put("visible",JSONArray(picture.words))
            .put("controls",controls)
        val item = model("panel",context,listOf(product.reference,ui.encode(picture.crop)))
        run.event("candidate","第 ${run.index+1} 件 · "+listing.title,item.optString("reason"))
        if (item.getString("match") == "skip") throw CompareNext(item.getString("reason"))
        if (CompareResult.conflicts(run.selection!!.specs(),item.specs())) throw CompareNext("没有原选尺码")
        if (listing.shop.isNotBlank() && item.getString("shop").isNotBlank() &&
            listing.shop.storeKey() != item.getString("shop").storeKey()) throw CompareNext("详情店铺已变")
        val refreshed = ui.page(target)
        if (refreshed.identity != p.identity || refreshed.selected != p.selected || !refreshed.detail ||
            refreshed.cart || refreshed.headedCart) throw CompareNext("商品详情已更新")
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
