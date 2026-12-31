package com.dealpilot.mobile

import com.dealpilot.mobile.PlatformTool.*
import org.json.JSONObject

/** A single invocation owns the live observations. Pausing discards the whole
 * remaining plan, including any image, binding and unverified result page. */
internal class PlatformLoop(private val session:ComparisonSession) {
    private val run=session.run
    private val ui=session.ui
    private val target=run.target
    private val source=requireNotNull(run.brief)
    private val selection=source.evidence()
    private val query=run.activeQuery
    private val revision=run.revision
    private val state=run.searchState
    private val memory=run.platformMemory
    private var planner=PlatformPlanner(session)
    private val plan=ArrayDeque<PlatformTool>()
    // Fresh submit-to-results continuity is local. A resumed loop must verify the title again.
    private var justSubmitted=false
    private var resultWindow:Int?=null
    private var inspectedHome:Int?=null
    private var inspected:ComparePage?=null
    private var visual:SearchVisual?=null
    private var confirmedBar:JSONObject?=null
    private var batch:ComparePage?=null
    private var finished=false

    private fun guard() {
        if (run.revision!=revision || run.step !in setOf(CompareStep.SEARCH,CompareStep.COLLECT) ||
            run.brief!==source || source.task!=run.id || source.site!=run.source || run.current!=target ||
            run.interrupted || run.pause.isNotEmpty() || !run.platformPlan || run.replay?.locked!=false ||
            !run.replay?.pending.isNullOrEmpty() || run.written || run.candidate!=null || run.order.isNotEmpty())
            throw CompareHold("任务已变化，原搜索计划已取消","plan_stale")
    }

    private fun record(tool:PlatformTool,outcome:ToolOutcome) {
        memory.remember(tool,outcome)
        session.log("platform tool=$tool outcome=$outcome")
    }

    private val canReadLanding get()=target==Store.JD && run.step==CompareStep.SEARCH &&
        state.requireHome && !state.entrySent && state.types==0 && !state.submitted &&
        !state.jdReturn.pending && inspected==null && memory.inspections<2

    private suspend fun jdEvidence(page:ComparePage?,window:Int,reason:String):ComparePage? {
        guard()
        if (!canReadLanding) return null
        memory.inspections++
        session.log("jd_probe reason=$reason window=$window attempt="+memory.inspections)
        val read=ui.readJdSearch(page,window)
        guard()
        if (read==null) {
            inspected=page
            record(INSPECT_SEARCH,ToolOutcome.UNAVAILABLE)
            return null
        }
        val fresh=read.page
        if (fresh.window!=window || fresh.pkg!=target.pkg || fresh.protected || fresh.blocked ||
            !fresh.state.optBoolean("screenReady") || fresh.state.optBoolean("protectedShop") ||
            page!=null && page.identity!=fresh.identity)
            throw CompareHold("京东页面已变化，已丢弃本次截图","navigation_changed")
        if (JdSearchEvidence.canRead(fresh)) {
            inspected=fresh
            if (read.main) inspectedHome=window
            visual=read.visual
        }
        record(INSPECT_SEARCH,when {
            visual?.canOpen==true -> ToolOutcome.VISUAL_BOUND
            visual!=null -> ToolOutcome.VISUAL_UNCERTAIN
            inspectedHome!=null -> ToolOutcome.READ
            else -> ToolOutcome.UNAVAILABLE
        })
        return fresh
    }

    private suspend fun landingFrame(immediate:Boolean):ComparePage {
        if (!canReadLanding) return ui.searchFrame(target,immediate)
        return try { ui.jdLandingFrame(immediate) } catch (e:CompareHold) {
            if (e.observation!="tree_timeout" || e.observedWindow==null) throw e
            session.log("tree_timeout attempt=1 window="+e.observedWindow)
            val preview=try {
                jdEvidence(null,e.observedWindow,"tree_timeout")
            } catch (failure:CompareHold) {
                // If the main-activity marker isn't available yet, a normal
                // complete read can still recover. Never reuse the partial tree.
                if (failure.observation!="window_switch") throw failure
                session.log("jd_probe unavailable=window_switch")
                null
            }
            preview ?: ui.searchFrame(target,false).also {
                if (it.window!=e.observedWindow) CompareForeground.switching()
            }
        }
    }

    private suspend fun foreground(raw:ComparePage):ComparePage {
        if (target!=Store.JD && !run.cartVision || !run.popupPlan && !state.submitted || !ComparePopup.modal(raw)) return raw
        plan.clear()
        discardInspection()
        // A pending correction belongs to the interrupted request only.
        planner=PlatformPlanner(session)
        return session.resolveJdPopup(raw)
    }

    private suspend fun observe(immediate:Boolean):ComparePage {
        repeat(5) { i ->
            guard()
            val p=foreground(landingFrame(immediate && i==0))
            guard()
            if (p.pkg!=target.pkg || p.window<0 || !p.state.optBoolean("screenReady") ||
                p.state.optBoolean("protectedShop") || p.blocked || p.protected)
                throw CompareHold("请先核对"+target.title+"的页面或验证提示","plan_protected")
            state.arrival.observe(p)
            // A transient incomplete tree can appear just after submitting or scrolling.
            if (state.submitted && i<2 && p.resultsHeader &&
                !p.isCartSurface() && (!p.globalSearch || p.sheet) && p.resultQueryMatches(query)!=false) {
                session.log("results recheck=${i+1} global=${p.globalSearch} sheet=${p.sheet} window=${p.window}")
                return@repeat
            }
            if (state.assist.awaiting) {
                // Resume may be on the same homepage or in a manually opened editor.
                // Never require a manual tap when we can observe the home again.
                if (state.requireHome && !state.entrySent && p.searchField==null &&
                    (lookup(p)!=null || SearchBinding.home(p) || JdSearchEvidence.canRead(p))) state.assist.cancel()
                else {
                    if (!state.assist.ready(p)) return@repeat
                    state.requireHome=false
                }
            }
            val fresh=inspectedHome?.let { JdHomeSearch.afterMain(p,it) } ?: p
            if (state.jdReturn.pending && !state.jdReturn.observe(fresh)) return@repeat
            return fresh
        }
        throw CompareHold("未确认搜索页面，请核对后继续","search_unstable")
    }

    private fun lookup(p:ComparePage):JSONObject? {
        val entry=p.find(ReadAction.SEARCH) ?: return null
        if (target==Store.JD && p.jdEntryPoint(entry)==null) return null
        if (preferVisual && (inspected==null && memory.inspections<2 || visual?.canOpen==true) &&
            SearchVision.available(target,p)) return null
        return entry
    }

    // A known rejection is safe to recover. Once a tap has been sent we only
    // observe its effect and never offer a second tap through the image.
    private val preferVisual get()=target==Store.TB && !state.entrySent &&
        (memory.rejections[OPEN_SEARCH] ?: 0)>=2

    private fun recovered(p:ComparePage):JSONObject? {
        val n=confirmedBar ?: return null
        return SearchBinding.rebind(inspected ?: return null,n,p,ReadAction.RECOVER_SEARCH)
    }

    private fun detail(p:ComparePage)=if (target==Store.JD) JdSearchLanding.detailBar(p)!=null
        else p.detail && !p.isCartSurface() && !p.sheet && !SearchEntryGuard.hasNavigation(p.state) &&
            p.cells.any { it.y>p.height*.85 && it.label in setOf("加入购物车","立即购买") } &&
            p.cells.any { it.y<p.height*.28 && it.label in setOf("商品","详情") }

    /** Expose only tools with locally proved preconditions. The goal and
     * receipts come from the confirmed task, never from page instructions. */
    private fun describe(p:ComparePage):PlatformObservation {
        val o=PlatformObservation(p)
        o.add(WAIT)
        o.add(STOP)
        if (state.requireHome) o.facts.add("NEED_HOME")
        if (state.entrySent) o.facts.add("SEARCH_SENT")
        if (state.types>0) o.facts.add("INPUT_SENT")
        if (state.submitted) o.facts.add("SUBMITTED")
        if (ComparePopup.modal(p)) {
            o.surface="POPUP"
            if (state.adAttempted || state.types>0 || state.readBack || state.submitted ||
                p.find(ReadAction.DISMISS_AD)==null) throw CompareHold("请处理当前弹窗后继续搜索")
            o.add(DISMISS_AD,"AD_CLOSE")
            return o
        }
        if (target==Store.TB && state.submitted && p.detail && !p.sheet && !p.isCartSurface()) {
            logTaobaoList(p,"unexpected_detail")
            throw CompareHold("当前在商品详情页，请返回淘宝搜索结果后继续","taobao_unexpected_detail")
        }
        if (!p.globalSearch || p.sheet) throw CompareHold("请回到全站搜索页面后继续","not_global_search")
        if (state.requireHome) {
            if (state.entrySent || state.types>0 || state.submitted) throw CompareHold("请核对搜索进度")
            val home=p.find(ReadAction.HOME)
            val native=lookup(p)
            val inspectedHere=inspected?.identity==p.identity
            val jdBound=inspectedHere && target==Store.JD && visual?.matchesJd(p)==true
            if (target==Store.JD && inspectedHere) {
                if (inspectedHome==p.window) o.facts.add("JD_MAIN_OBSERVED")
                if (native==null && !jdBound && visual?.canOpen!=true) o.facts.add("JD_SEARCH_UNCERTAIN")
            }
            when {
                p.resultsHeader -> {
                    o.surface="OLD_RESULTS"
                    if (!memory.backSent && SearchBinding.back(p)!=null) o.add(RETURN,"BACK")
                }
                p.searchField!=null -> Unit // never overwrite a restored editor
                !p.isCartSurface() && (jdBound || !p.detail && (native!=null || SearchBinding.home(p))) -> {
                    o.surface="HOME"
                    o.facts.add("NAVIGATION")
                    if (jdBound || SearchBinding.home(p) || target==Store.JD && JdHomeSearch.selectedMain(p))
                        o.facts.add("HOME_SELECTED")
                    if (native!=null || recovered(p)!=null) o.add(OPEN_SEARCH,"ENTRY")
                    if (native==null && inspected==null && memory.inspections<2) o.add(INSPECT_SEARCH)
                    val shot=visual
                    if (shot!=null && inspectedHere && native==null && (jdBound || SearchBinding.home(p))) {
                        o.facts.add("VISUAL")
                        if (shot.canOpen) o.add(OPEN_VISUAL,"VISUAL_BOUND") else o.facts.add("VISUAL_UNCERTAIN")
                    }
                }
                home!=null && !memory.homeSent -> {
                    o.surface="OTHER_TAB"
                    o.add(HOME,"NAVIGATION")
                }
                !memory.backSent && detail(p) -> {
                    o.surface="DETAIL"
                    o.add(LEAVE_DETAIL,"DETAIL_BAR")
                }
                canReadLanding && JdSearchEvidence.canRead(p) -> {
                    if (JdHomeSearch.hasNavigation(p,p.cells)) o.facts.add("NAVIGATION")
                    o.add(INSPECT_SEARCH)
                }
            }
            return o
        }
        val empty=p.emptySearchResults
        val cards=p.listings()
        if (!p.suggestions && (empty || cards.isNotEmpty())) {
            o.surface="RESULTS"
            val match=p.resultQueryMatches(query)
            if (!state.submitted || memory.submission!==source)
                throw CompareHold("没有本次搜索的提交记录，请核对搜索页","query_unsent")
            if (match==false) {
                session.log("search result=conflict window="+p.window)
                throw CompareExit("当前搜索词与本次商品不符，已停止，未再次提交")
            }
            if (empty) o.facts.add("EMPTY_RESULTS") else o.facts.add("RESULT_CARDS")
            if (match==true || justSubmitted && !p.collapsedTaobaoResults) {
                resultWindow=p.window
                justSubmitted=false
            }
            if (match==true) o.facts.add("QUERY_MATCH")
            if (resultWindow!=p.window) {
                o.facts.add("SEARCH_HEADER")
                o.add(READ_RESULTS)
                return o
            }
            // The app may have advanced the list during ranking/planning. Read
            // the newly visible screen before requesting another scroll.
            if (batch==null || memory.awaitingBatch || cards.isNotEmpty() && cards.none { it.key in run.cards })
                o.add(READ_RESULTS)
            else {
                if (run.cards.isNotEmpty()) o.add(RANK)
                o.facts.add(when(run.cards.size) { in 1..3 -> "ONE_TO_THREE"; 8 -> "EIGHT"; else -> "FOUR_TO_SEVEN" })
                if (memory.scrolls<2 && !memory.blockedScroll && p.scrollNode(true)!=null &&
                    run.cards.size<8) o.add(SCROLL,"SCROLLABLE")
            }
            return o
        }
        val field=p.searchField
        if (field!=null && !p.isCartSurface() && !p.detail && !p.resultsHeader && !state.submitted) {
            o.surface="EDITOR"
            o.facts.add("FIELD")
            if (p.suggestions) o.facts.add("SUGGESTIONS")
            if (field.optBoolean("focused")) o.facts.add("FOCUSED")
            val value=field.optString("value")
            val hint=field.optBoolean("hintShown")
            if (value==query && !hint && state.types>0) {
                state.readBack=true
                o.facts.add("ECHO_MATCH")
                if (p.find(ReadAction.SUBMIT)!=null) o.add(SUBMIT,"SUBMIT_BUTTON")
                if (p.find(ReadAction.IME)!=null) o.add(IME,"IME")
            } else if (state.types==0 && !state.readBack) {
                if (!hint && value.isNotBlank() && !value.startsWith("搜索京东商品") &&
                    value !in setOf("搜索","搜索宝贝","搜索商品"))
                    throw CompareHold("搜索框里有其他内容，请核对后继续","editor_occupied")
                o.add(TYPE,"EMPTY")
                if (!field.optBoolean("focused") && !memory.focused) o.add(FOCUS)
            }
        }
        return o
    }

    private suspend fun recoveryHeader(o:PlatformObservation):SearchVisual? {
        val bytes=try {
            ui.searchHeader(target,o.page,o.surface=="RESULTS",query)
        } catch (changed:CompareHold) {
            if (changed.observation!="search_header_changed") throw changed
            session.log("search_header discarded=changed")
            null
        }
        guard()
        session.log("search_header surface="+o.surface+" available="+(bytes!=null)+" window="+o.page.window)
        if (bytes==null) {
            // One fresh observation before asking for help. Resuming cannot renew the retry.
            if (++memory.headerMisses==1) return null
            if (memory.headerMisses>2) throw CompareExit("仍无法读取搜索栏，已停止，未重复搜索")
            throw CompareHold("请让本次搜索栏完整显示后继续，已保留当前进度","header_unreadable")
        }
        o.facts.add("SEARCH_HEADER")
        return SearchVisual(bytes,false)
    }

    private fun logTaobaoList(p:ComparePage,reason:String) {
        val tabs=p.cells.filter { it.y in 1..p.height/8 &&
            it.label in setOf("已选中，全部","全部","天猫","店铺","上新") }.take(5).joinToString { it.label+"@"+it.x }
        session.log("tb_results $reason window="+p.window+" header="+p.resultsHeader+" tabs="+tabs+
            " detail="+p.detail+" rows="+p.listings().size+" awaiting="+memory.awaitingBatch+
            " query="+p.resultQueryMatches(query)+" bound="+(p.window==resultWindow))
    }

    private fun stop(p:ComparePage,why:String):Nothing {
        if (target==Store.TB && state.submitted && why=="awaiting_results") logTaobaoList(p,"lost")
        if (planner.exhausted) throw CompareExit("本轮搜索已达识别上限，已停止，请重新比价")
        if (target==Store.JD && state.requireHome && !state.entrySent && JdSearchLanding.canInspect(p))
            state.assist.request(p.window)
        throw CompareHold(when {
            state.submitted -> "已提交搜索，请确认本次结果后继续"
            state.types>0 -> "输入已发出，请核对搜索词后继续"
            state.entrySent -> "搜索入口已点击，请核对全站搜索框后继续"
            else -> "请核对"+target.title+"首页的全站搜索入口后继续"
        },why)
    }

    private fun accepted(p:ComparePage) {
        state.entrySent=true
        if (run.cartFlow) run.visit.uptime?.invoke()?.let { state.rememberEntry(p.window,it) }
        state.requireHome=false
        state.arrival.taobao.cancel()
        session.log("home_search dispatched window="+p.window)
    }

    private suspend fun inspect(p:ComparePage):ComparePage {
        if (canReadLanding && !SearchBinding.home(p) && JdSearchEvidence.canRead(p)) {
            val fresh=jdEvidence(p,p.window,"unknown")?.let { foreground(it) }
            if (fresh!=null) return inspectedHome?.let { JdHomeSearch.afterMain(fresh,it) } ?: fresh
            return p
        }
        memory.inspections++
        inspected=p
        val bar=if (preferVisual) null else SearchBinding.bar(p)
        if (bar!=null && ui.searchEvidence(target,p,bar)) confirmedBar=bar
        else if (SearchBinding.home(p)) visual=ui.inspectSearch(target,p)
        else if (target==Store.JD && ui.inspectJdLanding(p)==JdLanding.MAIN) inspectedHome=p.window
        guard()
        record(INSPECT_SEARCH,when {
            confirmedBar!=null || visual?.canOpen==true -> ToolOutcome.VISUAL_BOUND
            visual!=null -> ToolOutcome.VISUAL_UNCERTAIN
            inspectedHome!=null -> ToolOutcome.READ
            else -> ToolOutcome.UNAVAILABLE
        })
        val fresh=observe(true)
        if (p.identity!=fresh.identity) discardInspection()
        return fresh
    }

    private suspend fun dispatch(tool:PlatformTool,p:ComparePage):Boolean {
        guard()
        return when(tool) {
            OPEN_SEARCH -> {
                session.status("正在打开"+target.title+"搜索框")
                val entry=lookup(p)
                if (entry!=null) ui.openSearch(target,p,entry,query) { accepted(p) }
                else {
                    val n=recovered(p) ?: return false
                    state.recoveryDone=true
                    ui.navigate(target,p,ReadAction.RECOVER_SEARCH,n) { accepted(p) }
                }
            }
            OPEN_VISUAL -> ui.openVisual(target,p,visual ?: return false) { accepted(p) }
            HOME -> {
                memory.homeSent=true
                ui.act(target,p,ReadAction.HOME,q=query)
            }
            RETURN -> {
                memory.backSent=true
                state.recoveryDone=true
                ui.navigate(target,p,ReadAction.RETURN_RESULTS,SearchBinding.back(p) ?: return false) {}
            }
            LEAVE_DETAIL -> {
                if (target==Store.JD) {
                    if (ui.inspectJdLanding(p)!=JdLanding.PRODUCT) return false
                    memory.backSent=true
                    ui.leaveJdDetail(p,state.jdReturn)
                } else {
                    val fresh=ui.next(target)
                    if (fresh.identity!=p.identity || !detail(fresh) || ComparePopup.modal(fresh)) return false
                    memory.backSent=true
                    ui.back(target)
                }
                true
            }
            DISMISS_AD -> {
                state.adAttempted=true
                ui.act(target,p,ReadAction.DISMISS_AD)
            }
            FOCUS -> {
                memory.focused=true
                ui.act(target,p,ReadAction.FOCUS,q=query)
            }
            TYPE -> {
                session.status("正在填写"+target.title+"搜索词")
                state.types++ // cancellation after dispatch must never enable another write
                val sent=try { ui.act(target,p,ReadAction.TYPE,q=query) }
                    catch (e:CompareHold) { state.types--; throw e }
                if (!sent) state.types--
                sent
            }
            SUBMIT,IME -> {
                session.status("已确认搜索词，正在提交")
                val action=if (tool==SUBMIT) ReadAction.SUBMIT else ReadAction.IME
                ui.submitSearch(target,p,action,query) {
                    state.submitted=true
                    memory.submission=source
                    justSubmitted=true
                    session.log("search submit_accepted tool=$tool window="+p.window)
                }
            }
            SCROLL -> {
                if (batch?.sameResultPage(p,query)!=true)
                    throw CompareHold("未确认本次搜索页，未滑动","result_changed")
                memory.scrolls++
                memory.awaitingBatch=true
                if (target==Store.TB) memory.taobaoScrollWindow=p.window
                val sent=ui.act(target,p,ReadAction.FORWARD,q=query)
                if (!sent) {
                    memory.blockedScroll=true
                    memory.awaitingBatch=false
                    memory.taobaoScrollWindow=null
                }
                sent
            }
            else -> error("not a dispatch tool")
        }
    }

    private suspend fun readResults(p:ComparePage) {
        run.step=CompareStep.COLLECT
        session.status("正在看"+target.title+"的搜索结果")
        val (page,cards)=observeResults(session.log) { attempt ->
            val current=if (attempt==1) p else observe(false)
            if (attempt>1 && current.identity==p.identity &&
                current.resultQueryMatches(query)!=false && !current.isCartSurface() && !current.detail &&
                !current.suggestions && !ComparePopup.modal(current) && current.globalSearch &&
                current.listings().isEmpty() && !current.emptySearchResults)
                throw CompareHold("搜索结果仍在加载，请确认后继续","result_moving")
            val checked=describe(current)
            if (READ_RESULTS !in checked.tools || "SEARCH_HEADER" in checked.facts || current.identity!=p.identity)
                throw CompareHold("本次搜索列表已变化","result_changed")
            current to session.readBatch(current,memory.screens+1,attempt)
        }
        guard()
        memory.screens++
        memory.awaitingBatch=false
        memory.taobaoScrollWindow=null
        val rows=cards.map { it.listing }
        batch=page
        val strong=!run.imageMatch && (PlatformCandidates.enough(target,selection,rows) ||
            target==Store.TB && memory.screens==1 && TaobaoResults.prioritize(selection,query,cards))
        val outcome=when {
            cards.isEmpty() -> if (run.cards.isEmpty()) ToolOutcome.EMPTY else ToolOutcome.NO_PROGRESS
            strong -> ToolOutcome.STRONG_CARD
            else -> ToolOutcome.NEW_CARDS
        }
        record(READ_RESULTS,outcome)
        // Never wait for another plan when the only useful next step is ranking.
        finished=strong || cards.isEmpty() || run.cards.size>=8 || memory.scrolls>=2 ||
            page.scrollNode(true)==null || planner.exhausted || run.calls>=7
    }

    private fun expected(tool:PlatformTool,p:ComparePage):Boolean=when(tool) {
        OPEN_SEARCH,OPEN_VISUAL -> p.searchField!=null && !p.isCartSurface() && !p.resultsHeader
        HOME,RETURN,LEAVE_DETAIL -> lookup(p)!=null || SearchBinding.home(p)
        FOCUS -> p.searchField?.optBoolean("focused")==true
        TYPE -> p.searchField?.let { !it.optBoolean("hintShown") && it.optString("value")==query }==true
        SUBMIT,IME -> !p.suggestions && p.resultQueryMatches(query)!=false && (p.listings().isNotEmpty() || p.emptySearchResults)
        SCROLL -> p.listings().any { it.key !in run.cards && it.node.box().bottom<=p.height*.96 }
        DISMISS_AD -> !ComparePopup.modal(p)
        else -> false
    }

    private suspend fun feedback(tool:PlatformTool):Pair<ComparePage,Boolean> {
        // Wait for evidence rather than asking the model about animation frames.
        val samples=if (tool in setOf(SUBMIT,IME)) 8 else 5
        repeat(samples) { i ->
            val page=observe(i==0 && tool!=SCROLL)
            if (expected(tool,page)) {
                record(tool,ToolOutcome.VERIFIED)
                return page to true
            }
            if (ComparePopup.modal(page) && tool!=DISMISS_AD || i==samples-1) {
                record(tool,if (tool==TYPE && page.searchField!=null) ToolOutcome.MISMATCH else ToolOutcome.TIMEOUT)
                return page to false
            }
        }
        error("unreachable")
    }

    private fun sameBinding(tool:PlatformTool,before:ComparePage,after:ComparePage):Boolean {
        if (before.identity!=after.identity) return false
        val op=when(tool) {
            HOME -> ReadAction.HOME
            DISMISS_AD -> ReadAction.DISMISS_AD
            RETURN -> ReadAction.RETURN_RESULTS
            FOCUS -> ReadAction.FOCUS
            TYPE -> ReadAction.TYPE
            SUBMIT -> ReadAction.SUBMIT
            IME -> ReadAction.IME
            OPEN_SEARCH -> if (lookup(before)!=null) ReadAction.SEARCH else ReadAction.RECOVER_SEARCH
            LEAVE_DETAIL -> return if (target==Store.JD) JdSearchLanding.stillDetail(before,after)
                else detail(before) && detail(after) && before.selected==after.selected
            else -> return true
        }
        if (op==ReadAction.RECOVER_SEARCH || op==ReadAction.RETURN_RESULTS) {
            val n=SearchBinding.node(before,op) ?: return false
            return SearchBinding.rebind(before,n,after,op)!=null
        }
        val old=before.find(op) ?: return false
        val fresh=after.find(op) ?: return false
        if (op==ReadAction.TYPE || op==ReadAction.FOCUS) return SearchInputGuard.sameField(old,fresh)
        return BoundButton.same(old,fresh) && (op!=ReadAction.SEARCH || target!=Store.JD ||
            JdHomeSearch.stillHome(before,after))
    }

    /** Local steps use the same offered tools, live bindings, dispatch receipts
     * and feedback as a planned step. No node, plan or image survives resume. */
    private fun workflow(o:PlatformObservation):PlatformTool? {
        val tools=o.tools
        if ("SEARCH_HEADER" in o.facts) return null
        if (READ_RESULTS in tools && state.submitted) return READ_RESULTS
        if (run.step!=CompareStep.SEARCH) return null
        if (state.launchSent && state.requireHome && !state.entrySent) {
            if (o.surface=="HOME" && OPEN_SEARCH in tools && lookup(o.page)!=null) return OPEN_SEARCH
            if (o.surface=="OTHER_TAB" && HOME in tools) return HOME
        }
        if (state.requireHome || o.surface!="EDITOR" || state.submitted) return null
        return when {
            TYPE in tools -> TYPE
            SUBMIT in tools && state.readBack -> SUBMIT
            IME in tools && state.readBack -> IME
            else -> null
        }
    }

    suspend fun execute() {
        guard()
        if (run.calls>=11) throw CompareExit("已达识别上限，未发起新的搜索")
        session.status(target.title+"全站搜索“$query”")
        var page=observe(true)
        var settle=0
        var landingChecks=0
        while (!finished) {
            guard()
            if (inspected!=null && inspected?.identity!=page.identity) discardInspection()
            // On resume we no longer own a verified header. One bounded scroll may
            // reveal it, but only on the very list whose forward scroll was interrupted.
            if (target==Store.TB && page.collapsedTaobaoResults && page.resultQueryMatches(query)==null &&
                (resultWindow!=page.window || memory.awaitingBatch && page.listings().isEmpty())) {
                if (run.step!=CompareStep.COLLECT || !state.submitted || state.requireHome ||
                    memory.submission!==source || !memory.awaitingBatch || memory.revealedTaobaoHeader ||
                    memory.taobaoScrollWindow!=page.window || run.cards.isEmpty() ||
                    !page.sameResultPage(page,query) || page.scrollNode(false)==null)
                    throw CompareHold("请回到淘宝列表顶部，露出本次搜索词后继续","taobao_header_hidden")
                memory.revealedTaobaoHeader=true
                resultWindow=null
                plan.clear()
                session.status("正在核对淘宝搜索词")
                session.log("tb_results reveal_header window="+page.window)
                if (!ui.act(target,page,ReadAction.BACKWARD,q=query))
                    throw CompareHold("请回到淘宝列表顶部，露出搜索词后继续","taobao_header_hidden")
                page=observe(false)
                if (page.window!=memory.taobaoScrollWindow)
                    throw CompareHold("搜索窗口已变化，请核对后继续","results_window")
                continue
            }
            var observation=describe(page)
            // Missing home evidence is an observation problem. Complete the
            // read before the first model decision, even if STOP is an option.
            if ((canReadLanding || target==Store.TB && observation.surface=="HOME") &&
                observation.surface in setOf("UNKNOWN","HOME") &&
                INSPECT_SEARCH in observation.tools && OPEN_SEARCH !in observation.tools) {
                logEntry(page,observation)
                page=inspect(page)
                guard()
                observation=describe(page)
            }
            // A launcher can briefly expose the previous tab. Wait locally,
            // re-evaluate the whole page, and never apply a plan to the old tab.
            if (state.launchSent && state.requireHome && observation.surface=="OTHER_TAB" &&
                landingChecks++<2) {
                plan.clear()
                discardInspection()
                page=observe(false)
                continue
            }
            if (plan.isEmpty() && state.launchSent && state.requireHome && observation.tools.size==2 &&
                visual==null) {
                // Even a complete screenshot may not yield a safe entry. Native
                // controls can appear while the feed settles. Recheck before planning.
                if (++settle>3) stop(page,"entry_unbound")
                if (settle==2 && target in setOf(Store.JD,Store.TB) && memory.inspections<2) discardInspection()
                page=observe(false)
                continue
            }
            val local=if (plan.isEmpty()) workflow(observation)?.takeIf {
                // One fresh binding after a definite pre-dispatch rejection.
                (memory.rejections[it] ?: 0)<2
            } else null
            if (local!=null) {
                guard()
                settle=0
                logEntry(page,observation)
                session.log("search workflow tool=$local surface="+observation.surface+
                    " turn="+memory.turns+" frame="+page.frame)
                plan.addLast(local)
            } else if (plan.isEmpty()) {
                if (observation.tools.size==2 && inspected==null && settle++<2) {
                    page=observe(false)
                    continue
                }
                settle=0
                if (planner.exhausted) {
                    if (RANK in observation.tools) return
                    stop(page,"plan_limit")
                }
                if (state.submitted && observation.surface=="UNKNOWN") stop(page,"awaiting_results")
                val header=observation.surface=="EDITOR" || "SEARCH_HEADER" in observation.facts
                val shot=if (header) recoveryHeader(observation) else visual?.takeIf { "VISUAL" in observation.facts }
                if (header && shot==null) {
                    page=observe(false)
                    continue
                }
                logEntry(page,observation)
                val proposal=planner.plan(observation,shot)
                guard()
                if (proposal==null) {
                    discardInspection()
                    page=observe(false)
                    continue
                }
                plan.addAll(proposal)
                if (plan.first()==STOP && header)
                    throw CompareExit("搜索栏与本次任务未能核对，已停止，未重复搜索")
                if (plan.first()==STOP) stop(page,"plan_stop")
                // Rebind the first action after a model call too. A stale
                // observation never authorizes a tap in another window.
                if (plan.first()!=WAIT) {
                    val previous=page
                    page=observe(true)
                    if (plan.isEmpty()) continue // interrupted by a modal
                    observation=describe(page)
                    val verifying=header && plan.first()==READ_RESULTS
                    if (!sameBinding(plan.first(),previous,page) ||
                        header && !SearchHeader.same(previous,page,verifying,query)) {
                        record(plan.first(),ToolOutcome.CHANGED)
                        plan.clear()
                        discardInspection()
                        continue
                    }
                    if (verifying && observation.surface=="RESULTS" && READ_RESULTS in observation.tools) {
                        resultWindow=page.window
                        session.log("search result=header_verified window="+page.window)
                    }
                }
            }
            var tool=plan.removeFirst()
            if (tool==STOP) stop(page,"plan_stop")
            // A validated SCROLL,RANK on Taobao still has to read the new
            // viewport. Do not discard RANK and ask the planner to swipe again.
            if (target==Store.TB && tool==RANK && memory.awaitingBatch &&
                memory.taobaoScrollWindow==page.window && resultWindow==page.window &&
                READ_RESULTS in observation.tools && "SEARCH_HEADER" !in observation.facts) {
                readResults(page)
                record(RANK,ToolOutcome.VERIFIED)
                return
            }
            if (tool !in observation.tools) {
                record(tool,ToolOutcome.UNAVAILABLE)
                plan.clear()
                continue
            }
            // A sparse first screen can end before the next row of cards.
            // Supplement only a rank decision, leaving explicit paging intact.
            val supplement=run.imageMatch && tool==RANK && SCROLL in observation.tools &&
                memory.screens==1 && memory.scrolls==0 && run.cards.size in 1..3 &&
                run.clock.remaining>24000 && batch?.sameResultPage(page,query)==true
            if (supplement) {
                session.log("search supplement cards="+run.cards.size+" window="+page.window)
                plan.addFirst(RANK)
                plan.addFirst(READ_RESULTS)
                tool=SCROLL
            }
            when (tool) {
                WAIT -> {
                    if (target==Store.JD && state.requireHome && memory.inspections<2) discardInspection()
                    page=observe(false)
                    val next=describe(page)
                    record(tool,if (next.surface==observation.surface && next.facts==observation.facts)
                        ToolOutcome.UNCHANGED else ToolOutcome.CHANGED)
                }
                INSPECT_SEARCH -> page=inspect(page)
                READ_RESULTS -> {
                    readResults(page)
                    if (!finished) page=observe(true)
                }
                RANK -> {
                    record(tool,ToolOutcome.VERIFIED)
                    return
                }
                else -> {
                    val sent=dispatch(tool,page)
                    discardInspection()
                    if (!sent) {
                        // Only a proven rejection reopens a control. Cancellation or
                        // missing postconditions after dispatch must never do so.
                        when (tool) {
                            HOME -> memory.homeSent=false
                            FOCUS -> memory.focused=false
                            RETURN,LEAVE_DETAIL -> memory.backSent=false
                            DISMISS_AD -> state.adAttempted=false
                            else -> Unit
                        }
                        record(tool,ToolOutcome.REJECTED)
                        if (supplement) return // Keep the first screen; never retry the optional swipe.
                        // A failed model action goes back to the planner with
                        // its receipt. Never start a second, local retry chain.
                        memory.rejections[tool]=if (local==null) 2 else (memory.rejections[tool] ?: 0)+1
                        plan.clear()
                        page=observe(false)
                        continue
                    }
                    record(tool,ToolOutcome.SENT)
                    val (latest,verified)=feedback(tool)
                    page=latest
                    if (!verified) {
                        plan.clear()
                        if (tool==SCROLL && target==Store.TB && memory.awaitingBatch) {
                            // A timeout never licenses a detail tap. Reread only the same
                            // verified list, or let the normal header recovery take over.
                            memory.blockedScroll=true
                            logTaobaoList(page,"timeout")
                            page=observe(false)
                            if (memory.taobaoScrollWindow==page.window && resultWindow==page.window &&
                                batch?.sameResultPage(page,query)==true && page.listings().isNotEmpty()) {
                                session.log("tb_results timeout reread window="+page.window)
                                readResults(page)
                                if (run.cards.isNotEmpty()) return
                            }
                        }
                    }
                }
            }
        }
    }

    private fun logEntry(p:ComparePage,o:PlatformObservation) {
        if (target!=Store.JD || !state.requireHome) return
        var reason="ok"
        val node=JdHomeSearch.entry(p) { reason=it }
        if (node!=null && p.jdEntryPoint(node)==null) reason="no_safe_point"
        session.log("jd_entry frame="+p.frame+" window="+p.window+" surface="+o.surface+
            " native="+reason+" main="+p.jdMainFrame+" nav="+JdHomeSearch.hasNavigation(p,p.cells)+
            " detail="+p.detail+" canRead="+JdSearchEvidence.canRead(p)+" samples="+memory.inspections)
    }

    private fun discardInspection() {
        visual=null
        inspected=null
        confirmedBar=null
        inspectedHome=null
    }
}
