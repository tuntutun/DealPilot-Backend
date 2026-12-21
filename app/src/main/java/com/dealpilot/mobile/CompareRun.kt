package com.dealpilot.mobile

import kotlinx.coroutines.*
import org.json.JSONArray
import org.json.JSONObject
import java.util.UUID

internal class CompareClock(private val now: () -> Long) {
    private val start = now()
    private var idle = 0L
    private var paused: Long? = null
    private var target: Long? = null
    val onTarget get() = target != null
    private val elapsed get() = (paused ?: now()) - start - idle
    private var totalDeadline=180000L
    private var sideDeadline=45000L
    val remaining get() = minOf(totalDeadline,sideDeadline)-elapsed
    fun switch() {
        if (target==null) {
            target=elapsed
            sideDeadline=elapsed+135000L
        }
    }
    fun align(reply:JSONObject) {
        val time=elapsed
        if (reply.has("remainingMs")) totalDeadline=minOf(totalDeadline,time+reply.optLong("remainingMs").coerceIn(0,180000))
        if (reply.has("sideMs")) sideDeadline=minOf(sideDeadline,time+reply.optLong("sideMs").coerceIn(0,135000))
    }
    fun pause() { if (paused == null) paused = now() }
    fun expiredPause() = paused?.let { now() - it >= 300000 } ?: false
    fun resume() { paused?.let { idle += now()-it }; paused = null }
}

internal enum class CompareStep { START, CART_SOURCE, CART_SOURCE_TOTAL, CART_TARGET, CART_TARGET_TOTAL, READ, SOURCE_CART, OPEN, SEARCH, COLLECT, RANK, NEXT, PANEL, INVENTORY, RESTORE, RECONCILE, TARGET_CART }
internal class CompareRun(val source: Store, val target: Store, val clock: CompareClock,
                          val memory: List<String>, val memoryQty: Int, val cartMode: Boolean = false,
                          val id: String = UUID.randomUUID().toString().replace("-",""),
                          val started: Long = System.currentTimeMillis()) {
    var replay: CartReplay? = null
    val searchState = SearchProgress()
    val cartRead = CartReadFlow()
    val changes = ObservationPulse()
    val canSkip get() = candidate!=null && replay?.locked!=true
    var cartRow: SkuRow? = null
    val instance = UUID.randomUUID().toString().replace("-","")
    var accepted = false
    var seq = 0L
    val events = ArrayDeque<JSONObject>()
    var resumeSelection: JSONObject? = null
    var rowStamp=""
    var previousId=""
    var written = false
    var interrupted = false
    var revision = 0
    var step = CompareStep.START
    var status = "准备比价"
    var pause = ""
    var calls = 0
    var selection: JSONObject? = null
    var reselected = false
    var sourceShop = ""
    var reference = ""
    val cards = linkedMapOf<String,Candidate>()
    var order = listOf<JSONObject>()
    var index = 0
    var candidate: JSONObject? = null
    var panel: JSONObject? = null
    var first: Quote? = null
    var second: Quote? = null
    var firstNote = "待核"
    var secondNote = "待核"
    var switches = 0
    var lastSkip = ""
    val current get() = if (clock.onTarget) target else source
    val qty get() = selection?.getInt("qty") ?: 1
    val unit get() = selection?.optString("unit")?.ifBlank { "件" } ?: "件"
    val itemText get() = selection?.let {
        listOf(it.getString("name"),it.specs().joinToString(" "),qty.toString()+unit).joinToString(" ") +
            if (!it.getBoolean("modelKnown")) "\n原型号未确认，只按已知信息找候选，不自动加购或勾选" else ""
    }.orEmpty()
    fun token() = JSONObject().put("protocol",2).put("task",id).put("revision",revision).put("instance",instance)
    fun skip(reason: String) {
        check(canSkip)
        replay?.apply { plan=null; proof=null; labels=emptyList(); note="未加购" }
        lastSkip = "第${index+1}件，$reason"
        secondNote = reason
        candidate = null
        panel = null
        index++
        revision++
        step = CompareStep.NEXT
    }
    fun exact(now: Long): Boolean {
        val a = first ?: return false
        val b = second ?: return false
        return selection?.optBoolean("modelKnown") == true && selection?.optString("origin") == "selected" &&
            !selection?.specs().isNullOrEmpty() && panel?.optString("match") == "same" &&
            panel?.optBoolean("equivalent") == true && panel?.optBoolean("needsEvidence") != true &&
            panel?.optString("unit").orEmpty().ifBlank { unit } == unit &&
            a.target.qty == b.target.qty && b.target.qty == qty && a.cents > 0 && b.cents > 0 &&
            now-a.time in 0L until 600000L && now-b.time in 0L until 600000L &&
            !CompareResult.conflicts(a.target.specs,b.target.specs)
    }
    fun headline(now: Long): String = when {
        first == null || second == null -> "只展示核实过的购物车合计"
        listOfNotNull(first,second).any { now-it.time !in 0L until 600000L } -> "历史价格，请重新核价"
        panel?.optBoolean("needsEvidence") == true || selection?.optBoolean("modelKnown") != true ->
            "规格或型号待确认，只列两边价格"
        else -> CompareResult.summary(first,second,target,exact(now),unit)
    }
    fun result(end: String, now: Long): String {
        val count = minOf(index+(if (candidate != null) 1 else 0),order.size)
        val left = order.size - count
        val reason = panel?.let { listOf(it.optString("reason"),it.optString("evidence")).filter(String::isNotBlank).joinToString(" · ") }.orEmpty()
        return listOf(end,itemText,headline(now),
            CompareResult.line(source,first,firstNote,now),CompareResult.line(target,second,secondNote,now),
            if (cartMode && panel!=null) target.title+"已选 "+panel!!.specs().joinToString(" ")+" "+panel!!.getInt("qty")+unit else "",
            reason,lastSkip,if (left > 0) "已看 $count 件，剩余 $left 件未查" else "",
            ((replay?.let { target.title+it.status() } ?: "两边均未加购或改勾选")+" · 模型 $calls 次"),"任务 "+id.take(10)).filter { it.isNotBlank() }.joinToString("\n")
    }
}

internal class CompareHarness(private val run: CompareRun,private val ui: ComparePort,
                              private val request: suspend (String,JSONObject) -> JSONObject,
                              private val status: (String) -> Unit, private val log: (String) -> Unit) {
    private val engine=ReplayEngine(run,ui,request,status,log)
    private val source get() = run.source
    private val target get() = run.target

    private suspend fun model(stage: String, context: JSONObject, images: List<String>): JSONObject {
        if (run.calls >= 11) throw CompareExit("达到识别次数上限")
        val started=System.nanoTime()
        val answer = request("compare_vision",run.token().put("stage",stage).put("context",context)
            .put("crops",JSONArray(images)))
        run.calls = answer.getInt("calls")
        val elapsed=(System.nanoTime()-started)/1_000_000
        log("model $stage ${answer.optString("requestId")} calls=${run.calls} requestMs=$elapsed "+
            "providerMs="+answer.optLong("providerMs",-1)+" images="+images.size)
        if (stage=="selection" && answer.optBoolean("retrySelection")) {
            log("selection retry "+answer.optString("issue"))
            return answer
        }
        return answer.getJSONObject("result")
    }

    suspend fun execute(): String {
        while (true) {
            currentCoroutineContext().ensureActive()
            try {
                when (run.step) {
                    CompareStep.START -> {
                        val permission=run.replay
                        val start=run.token().put("source",source.code).put("target",target.code)
                            .put("enabled",true).put("installed",true)
                            .put("mode",if (permission!=null) "cartReplay" else if (run.cartMode) "cartSku" else "detail")
                        if (permission!=null) start.put("observeCart",true).put("add",permission.add).put("check",permission.check)
                            .put("reviewed",permission.reviewed)
                        request("start_compare",start)
                        run.accepted = true
                        if (permission!=null && permission.reviewed.isNotEmpty()) permission.journal.clear(permission.reviewed)
                        run.step = if (run.cartMode) CompareStep.CART_SOURCE else CompareStep.READ
                        log("accepted")
                    }
                    CompareStep.CART_SOURCE -> {
                        var evidence = cartSelection(source)
                        val row = evidence.row
                        run.reference = ui.encode(evidence.rowPhoto)
                        val images=listOf(run.reference,ui.encode(evidence.sheetPhoto))
                        suspend fun identify():JSONObject {
                            status("正在核对"+source.title+"的商品名称、已选规格和件数")
                            return model("selection",cartContext(evidence),images+detailImages(evidence))
                        }
                        var selected=identify()
                        if (selected.optBoolean("retrySelection") && run.replay!=null) {
                            val issue=selected.optString("issue")
                            if (evidence.detailPhoto==null && issue in setOf("model_unknown","short_identity","insufficient_identity","incomplete_or_qty")) {
                                log("sku_title_retry reason=$issue")
                                evidence=ui.supplementTitle(source,evidence,status)
                                if (!row.sameProduct(evidence.row) || evidence.detailTitles.isEmpty() || evidence.detailPhoto==null)
                                    throw CompareHold("没能确认详情页对应原商品，请核对购物车","detail_mismatch",true)
                            }
                            selected=identify()
                            if (selected.optBoolean("retrySelection")) throw CompareExit("补看后还没确认商品，请核实原购物车")
                        }
                        verifySelection(selected,evidence)
                        val stamp = listOf(row.shop,row.title,row.sku).joinToString("|") { it.keyText() }
                        run.resumeSelection?.let { saved ->
                            if (!sameSelection(saved,JSONObject(selected.toString()).put("rowStamp",stamp)))
                                throw CompareHold("已选商品、规格或件数变了，请核对原商品或结束后再比")
                            run.resumeSelection=null
                        }
                        run.replay?.identified=selected.optBoolean("modelKnown") && !selected.optBoolean("needsEvidence")
                        log("identity known="+selected.optBoolean("modelKnown")+" queryChars="+selected.optString("query").length)
                        run.rowStamp = stamp
                        run.selection = selected
                        run.cartRow = row
                        log("saved source specs="+selected.specs().size+" qty="+row.qty)
                        run.step = CompareStep.CART_SOURCE_TOTAL
                    }
                    CompareStep.CART_SOURCE_TOTAL -> {
                        status("${source.title}已选 · ${run.itemText}\n正在核对购物车合计")
                        run.first = cartPrice(source,run.selection!!)
                        run.firstNote = if (run.first==null) "未读到稳定合计" else ""
                        if (run.first==null) run.replay?.priceVerified=false
                        log("source total")
                        run.step = CompareStep.OPEN
                    }
                    CompareStep.CART_TARGET -> {
                        val evidence = cartSelection(target)
                        run.replay?.let {
                            if (!it.target(run.qty).owns(evidence.row) || evidence.row.qty!=run.qty)
                                throw CompareHold("请只勾选刚才找到的商品，核对规格和件数后继续")
                        }
                        status("按${source.title}的选择核对${target.title}规格\n${run.itemText}")
                        val context = cartContext(evidence).put("source",run.selection)
                        val item = model("cart_match",context,
                            listOf(run.reference,ui.encode(evidence.rowPhoto),ui.encode(evidence.sheetPhoto))+detailImages(evidence))
                        verifySelection(item,evidence)
                        if (item.getString("match")!="skip" &&
                            (CompareResult.conflicts(run.selection!!.specs(),item.specs()) || item.getInt("qty") != run.qty))
                            item.put("equivalent",false).put("match","near").put("reason","两边规格或件数不同")
                        if (run.replay?.near==true && item.optString("match")=="same")
                            item.put("match","near").put("equivalent",false).put("reason",run.replay!!.plan!!.getString("reason"))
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
                    CompareStep.READ -> {
                        status("正在读${source.title}的商品和已选规格")
                        val p = ui.page(source)
                        val read = ui.product(source,p)
                        val selected = p.selected.ifEmpty { if (run.reselected) emptyList() else run.memory }
                        val qty = p.qty.takeIf { it>0 } ?: run.memoryQty.takeIf { p.selected.isEmpty() && !run.reselected } ?: 0
                        run.reference = ui.encode(read.crop)
                        val context = JSONObject().put("selected",JSONArray(selected)).put("qty",qty)
                            .put("visible",JSONArray(read.words))
                        val selection = model("selection",context,listOf(run.reference))
                        if (CompareResult.conflicts(selected,selection.specs())) throw CompareHold("请重新确认已选尺码")
                        val latest = ui.page(source)
                        if (latest.identity != p.identity || latest.selected != p.selected || latest.qty != p.qty)
                            throw CompareHold("已选商品有变化，请按当前选择重比")
                        run.selection = selection
                        run.step = CompareStep.SOURCE_CART
                    }
                    CompareStep.SOURCE_CART -> {
                        status("核对${source.title}购物车 · "+run.itemText)
                        val selected = run.selection!!
                        val result = quote(source,selected,selected.optString("shop"))
                        run.first = result.first
                        run.firstNote = result.second
                        run.step = CompareStep.OPEN
                    }
                    CompareStep.OPEN -> {
                        if (!run.clock.onTarget) {
                            run.clock.switch()
                            run.revision++
                            val before=System.nanoTime()
                            log("target control begin")
                            request("compare_control",run.token().put("action","target").put("checkpoint",run.checkpoint()))
                            log("target control ms="+(System.nanoTime()-before)/1000000)
                        }
                        status("正在打开"+target.title)
                        ui.launch(target)
                        run.step = if (run.cartMode && run.replay==null) CompareStep.CART_TARGET else CompareStep.SEARCH
                    }
                    CompareStep.SEARCH -> {
                        val q = run.selection!!.getString("query")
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
                        run.order = model("rank",JSONObject().put("source",run.selection).put("cards",input),
                            listOf(run.reference)+pairs).getJSONArray("items").objects()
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
                }
            } catch (e: CompareNext) {
                if (!run.canSkip) throw CompareHold(e.hint)
                run.skip(e.hint)
                log("skip "+run.lastSkip)
                status(run.lastSkip)
                request("compare_control",run.token().put("action","skip"))
                delay(650)
            }
        }
    }

    private suspend fun cartSelection(site: Store): CartEvidence {
        if (ui.pendingCartRead(site)) return ui.cartEvidence(site,status)
        fun inCart(p: ComparePage) = p.isCartSurface()
        var page=awaitCartRead("entry", { System.nanoTime()/1_000_000 },log,{ delay(120) },
            hint="请等"+site.title+"购物车打开后继续") { ui.page(site) }
        if (!inCart(page)) {
            status("正在打开"+site.title+"购物车")
            if (page.sheet) throw CompareHold("请先收起规格面板，再打开"+site.title+"购物车")
            if (page.find(ReadAction.CART)==null) {
                page=try { ui.waitPage(site) { inCart(it) || it.find(ReadAction.CART)!=null } }
                catch (e: CompareHold) {
                    if (!e.hint.contains("对应页面")) throw e
                    throw CompareHold("请打开"+site.title+"购物车，只勾选要核对的商品")
                }
            }
            if (!inCart(page)) {
                if (!ui.act(site,page,ReadAction.CART))
                    throw CompareHold("请打开"+site.title+"购物车，露出已勾选的商品")
                ui.waitPage(site,::inCart)
            }
        }
        return ui.cartEvidence(site,status)
    }

    private fun cartContext(evidence: CartEvidence) = JSONObject().put("mode","cartSku")
        .put("qty",evidence.row.qty).put("title",evidence.row.title).put("shop",evidence.row.shop)
        .put("rowSpec",evidence.row.sku).put("selected",JSONArray(evidence.selected))
        .put("visible",JSONArray(evidence.visible)).put("titleEvidence",JSONArray(evidence.titles))
        .apply {
            if (evidence.detailTitles.isNotEmpty()) put("detailTitles",JSONArray(evidence.detailTitles))
        }

    private fun detailImages(evidence:CartEvidence):List<String> =
        evidence.detailPhoto?.takeIf { evidence.detailTitles.isNotEmpty() }?.let { listOf(ui.encode(it)) }.orEmpty()

    private fun verifySelection(item: JSONObject, evidence: CartEvidence) {
        if (item.optString("origin")!="selected" || item.specs().isEmpty() || item.optString("item").isBlank() ||
            item.optInt("qty")!=evidence.row.qty || CompareResult.conflicts(evidence.selected,item.specs()) ||
            CompareResult.conflicts(listOf(evidence.row.sku),item.specs()))
            throw CompareExit("未确认已选规格和件数，请核对购物车后重比")
    }

    private suspend fun cartPrice(site: Store, item: JSONObject): Quote? {
        val row=requireNotNull(run.cartRow)
        val price=ui.cartTotal(site,row) ?: return null
        val target=CartTarget(row.shop.ifBlank { "购物车" },item.getString("item"),item.specs(),row.qty)
        log("quote "+site.code+" "+price+" qty="+row.qty)
        return Quote(target,price,System.currentTimeMillis())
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
        val query=run.selection!!.getString("query")
        for (i in 0..7) {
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
            cards.forEach { run.cards[it.listing.key] = it }
            if (run.cards.size >= 8 || p.scrollNode(true) == null || !ui.act(target,p,ReadAction.FORWARD)) break
        }
    }

    private suspend fun openCandidate(wanted: Listing) {
        var p = ui.page(target)
        for (i in 0..3) {
            if (p.listings().isNotEmpty()) break
            if (!p.cart && !p.headedCart && !p.detail && !p.state.optBoolean("cartHeaderCandidate"))
                throw CompareHold("请回到刚才的搜索列表再继续")
            ui.back(target)
            p = ui.page(target)
        }
        for (direction in listOf(ReadAction.BACKWARD,ReadAction.FORWARD)) {
            for (i in 0..7) {
                val item = p.listings().singleOrNull { it.key == wanted.key }
                if (item != null && ui.act(target,p,ReadAction.DETAIL,item.node)) {
                    val detail = ui.waitPage(target) { it.detail && !it.cart }
                    if (!detail.sheet && detail.find(ReadAction.PANEL) != null &&
                        ui.act(target,detail,ReadAction.PANEL)) ui.waitPage(target) { it.sheet }
                    return
                }
                if (p.listings().isEmpty() || !ui.act(target,p,direction)) break
                p = ui.page(target)
            }
        }
        throw CompareNext("原商品卡片已变化")
    }

    private suspend fun panel() {
        val p = ui.page(target)
        if (!p.detail || p.cart) throw CompareHold("请回到候选商品详情再继续")
        if (run.replay!=null && !p.sheet) throw CompareHold("请在目标商品点开已选规格后继续")
        val product = ui.product(target,p)
        val options = p.options()
        val controls = JSONArray(options.mapIndexed { i,n ->
            JSONObject().put("id",i+1).put("label",p.label(n)).put("selected",n.optBoolean("selected"))
        })
        val listing = current().listing
        val context = JSONObject().put("source",run.selection).put("candidate",run.candidate)
            .put("title",listing.title).put("shop",listing.shop).put("visible",JSONArray(product.words))
            .put("controls",controls)
        val item = model("panel",context,listOf(run.reference,ui.encode(product.crop)))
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

    private suspend fun quote(site: Store, item: JSONObject, fallback: String): Pair<Quote?,String> {
        var p = ui.page(site)
        if (p.sheet && !p.cart) {
            ui.back(site)
            p = ui.page(site)
        }
        val shop = item.optString("shop").ifBlank { fallback }.ifBlank {
            if (p.cart) run.sourceShop.takeIf { site == source }.orEmpty()
            else p.cells.map { it.label }.filter { ComparePage.shopName.matches(it) }.distinct().singleOrNull().orEmpty()
        }
        if (site == source && shop.isNotBlank()) run.sourceShop = shop
        val row = CartTarget(shop,item.getString("item"),item.specs(),run.qty)
        if (!p.cart && !p.headedCart) {
            if (!ui.act(site,p,ReadAction.CART)) return null to "没找到购物车入口"
            p = ui.waitPage(site) { it.cart || it.headedCart }
        }
        if (shop.isBlank() || row.item.isBlank()) return null to "没确认店铺或商品标识"
        val stable = StableQuote()
        var note = "合计待核"
        for (i in 0..11) {
            if (!p.cart && !p.headedCart) throw CompareHold("请回到"+site.title+"购物车")
            val read = ui.readCart(site,p,row)
            stable.accept(read,System.currentTimeMillis())?.let { price ->
                log("quote ${site.code} ${price.cents} qty=${row.qty} frame=${p.frame}")
                return price to ""
            }
            note = read.note.ifBlank { "合计待核" }
            if (read.note.startsWith("车里有")) break
            if (read.note == "请只勾选这件商品") throw CompareHold("请在${site.title}只勾选这件商品后继续")
            if (read.note == "还没确认车里有没有" && !ui.act(site,p,ReadAction.FORWARD)) break
            delay(550)
            p = ui.page(site)
        }
        return null to note
    }
}
