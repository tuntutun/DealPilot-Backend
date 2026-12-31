package com.dealpilot.mobile

import com.dealpilot.mobile.ReadAction.*
import kotlinx.coroutines.runBlocking
import org.json.JSONArray
import org.json.JSONObject
import org.junit.Assert.*
import org.junit.Test

/** Drive the actual search loop and bind every action against a fresh copy of the recorded tree. */
class ObservedSearchReplayTest {
    private companion object {
        const val CART_PAGE = "jd-cart-search-home-070"
        const val HOME_CARDS = "jd-home-045"
        const val HOME_CHIPS = "jd-home-chips-091"
        const val IDLE = "jd-search-input-idle-091"
        const val READY = "jd-search-parent-20261208"
        const val RESULTS = "jd-results-091"
        const val QUERY = "小米手环"
    }

    private inner class Phone(
        var screen: String,
        val home: String = HOME_CARDS,
        val ignored: ReadAction? = null,
        val stalled: Boolean = false,
        val labelOnly: Boolean = false,
        val query: String = QUERY,
        val truncate: Boolean = false,
        val progress:SearchProgress=SearchProgress()
    ) : ComparePort {
        val actions = mutableListOf<ReadAction>()
        override suspend fun searchEvidence(site:Store,p:ComparePage,bar:JSONObject)=
            SearchBinding.agrees(bar,listOf(Cell("搜索",Box(110,115,208,150))))
        override suspend fun navigate(site:Store,p:ComparePage,op:ReadAction,node:JSONObject,accepted:()->Unit):Boolean {
            assertNotNull(SearchBinding.rebind(p,node,p,op))
            actions+=op
            firstFrames=emptyList()
            screen=if (op==RECOVER_SEARCH) IDLE else HOME_CARDS
            accepted()
            return true
        }
        var visualTaps=0
        var declineType=false
        var declineHome=false
        var visionReady=true
        var landingTimeout:Int?=null
        var observations=0
        var probe:((ComparePage?,Int)->JdSearchRead)?=null
        override suspend fun jdLandingFrame(immediate:Boolean):ComparePage {
            landingTimeout?.let {
                landingTimeout=null
                throw CompareHold("timeout","tree_timeout",observedWindow=it)
            }
            return next(Store.JD)
        }
        override suspend fun readJdSearch(page:ComparePage?,window:Int):JdSearchRead? {
            observations++
            return probe?.invoke(page,window)
        }
        override fun encode(bytes:ByteArray)="masked_header"
        override suspend fun searchHeader(site:Store,p:ComparePage,results:Boolean,q:String):ByteArray {
            assertFalse(results)
            assertEquals(query,q)
            val mask=CompareMask(Box(0,0,p.width,p.height),emptyList())
            val areas=SearchHeader.areas(p,false,emptyList(),mask)
            assertTrue(requireNotNull(p.searchField).box() in areas)
            return byteArrayOf(2)
        }
        override suspend fun inspectSearch(site:Store,p:ComparePage):SearchVisual {
            assertTrue(SearchVision.available(site,p))
            return SearchVisual(byteArrayOf(1),visionReady)
        }
        override suspend fun openVisual(site:Store,p:ComparePage,visual:SearchVisual,accepted:()->Unit):Boolean {
            assertTrue(visual.canOpen)
            assertTrue(SearchVision.available(site,p) || visual.matchesJd(p))
            visualTaps++
            accepted()
            firstFrames=emptyList()
            screen=IDLE
            return true
        }
        var waitForResults = 2
        var firstFrames: List<ComparePage> = emptyList()
        var inspections = 0
        var feedAction=false
        var interruptEntry=false
        override suspend fun openSearch(site:Store,page:ComparePage,entry:JSONObject,q:String,accepted:()->Unit):Boolean {
            val sent=act(site,page,SEARCH,entry,q)
            if (sent) accepted()
            if (interruptEntry) throw CompareHold("interrupted")
            return sent
        }
        val frames get()=sample
        var backs = 0
        var afterReturn = 0
        override suspend fun inspectJdLanding(p:ComparePage):JdLanding {
            inspections++
            return JdSearchLanding.classify(p,p.cells)
        }
        override suspend fun leaveJdDetail(old:ComparePage,returning:JdSearchReturn) {
            backs++
            returning.begin(old.window,1000)
            assertTrue(returning.deferScroll(Store.JD,CompareStep.SEARCH,old.window,0,399,1306,1306))
        }
        private var frame = 0L
        private var sample = 0
        private var ignoredAt = 0
        private var typed = false

        suspend fun search() = ObservedSearch(Store.JD, this, progress, {}, {}).execute(query)

        override fun page(store: Store): ComparePage {
            assertEquals(Store.JD, store)
            val state = recordedSearchState(screen)
            // Keep layout and labels intact. Emulate the editor echo and the result caption only.
            if (typed && screen in setOf(IDLE, READY)) {
                val echo=if (truncate) query.take(3) else query
                state.getJSONArray("targets").objects().single { it.optBoolean("editable") }
                    .put("text", echo).put("value", echo)
            }
            if (screen==RESULTS && query!=QUERY) {
                val caption=state.getJSONArray("targets").objects().single { it.optString("ref")=="n11" }
                caption.put("text",caption.getString("text").replace(QUERY,query))
            }
            if (feedAction && screen==HOME_CARDS) {
                val item=state.getJSONArray("targets").objects().single { it.optString("ref")=="n83" }
                item.put("text","立即购买")
                return ComparePage(state,++frame,true)
            }
            return ComparePage(state, ++frame)
        }

        override suspend fun next(store: Store): ComparePage {
            sample++
            if (sample<=firstFrames.size) return firstFrames[sample-1]
            if (backs>0 && actions.isEmpty()) afterReturn++
            if (typed && screen == IDLE && !labelOnly) screen = READY
            if (progress.submitted && waitForResults-- <= 0) screen = RESULTS
            return page(store).also { p ->
                if (screen == IDLE && !typed) p.find(SUBMIT)?.let {
                    assertNull("尚未回读关键词", p.rebind(p, it, SUBMIT, query))
                }
                if (screen == RESULTS) {
                    assertTrue(p.listings().isNotEmpty())
                    assertEquals(true, p.resultQueryMatches(query))
                }
            }
        }

        override suspend fun act(site: Store, old: ComparePage, op: ReadAction, n: JSONObject?, q: String): Boolean {
            if (op==HOME && declineHome) { declineHome=false; return false }
            if (op==TYPE && declineType) { declineType=false; return false }
            assertSame(old.find(op), n)
            val tree=page(site)
            val live=if (old.confirmedHome) JdHomeSearch.afterMain(tree,old.window) else tree
            val bound = requireNotNull(live.rebind(old, requireNotNull(n), op, q)) { "$screen cannot bind $op" }
            val hit = requireNotNull(live.actionHit(op, bound))
            assertEquals(op == HOME || op == SEARCH || op == SUBMIT, hit.gesture)
            if (hit.gesture) assertNotNull("No safe point for $op in $screen",live.tapPoint(bound,op,hit.area))
            assertTrue(bound.box().contains(hit.area))
            actions += op
            when (op) {
                HOME -> {
                    assertEquals("n83", bound.getString("ref"))
                    assertEquals(bound.box().x, hit.area.x)
                    assertEquals(bound.box().y, hit.area.y)
                }
                SEARCH -> {
                    assertEquals(if (screen == HOME_CARDS) "n98" else "n62", bound.getString("ref"))
                    val (x, y) = requireNotNull(live.jdEntryPoint(bound))
                    val tap = Box(x, y, x+1, y+1)
                    assertEquals(tap, hit.area)
                    val avoid = if (screen == HOME_CARDS) listOf("n101", "n102", "n103")
                        else listOf("n63", "n64", "n67", "n68")
                    for (ref in avoid) assertFalse("tapped $ref", live.node(ref)!!.box().overlaps(tap))
                }
                TYPE -> {
                    assertEquals(IDLE, screen)
                    assertEquals(query, q)
                    assertTrue(bound.getBoolean("editable"))
                    assertEquals(bound.box(), hit.area)
                    typed = true
                }
                SUBMIT -> {
                    assertTrue(progress.readBack)
                    assertEquals(if (labelOnly) IDLE else READY, screen)
                    assertEquals(query, live.searchField!!.getString("value"))
                    assertEquals(if (labelOnly) "n6" else "n5", bound.getString("ref"))
                    assertEquals(!labelOnly, bound.getBoolean("clickable"))
                    val box = bound.box()
                    assertEquals(if (labelOnly) Box(box.x, box.y, box.x+1, box.y+1) else box, hit.area)
                    assertEquals(1, actions.count { it == SUBMIT })
                }
                else -> error("Unexpected $op on $screen")
            }
            if (op == ignored) {
                if (ignoredAt == 0) {
                    ignoredAt = sample
                    return true // Android accepted the tap, but the page did not change.
                }
                assertTrue("retried without observing the page", sample - ignoredAt >= 5)
                if (stalled) return true
            }
            if (op == HOME) screen = home
            if (op == SEARCH) screen = IDLE
            return true
        }

        override suspend fun launch(store: Store) = error("launch")
        override suspend fun back(site: Store) = error("back")
        override suspend fun waitPage(store: Store, ready: (ComparePage) -> Boolean) = error("waitPage")
        override suspend fun product(site: Store, p: ComparePage) = error("product")
        override suspend fun cards(site: Store, p: ComparePage, cards: List<Listing>):List<Candidate> {
            check(progress.submitted && p.resultQueryMatches(query)==true)
            return cards.map { Candidate(it,byteArrayOf(1)) }
        }
        override suspend fun readCart(site: Store, p: ComparePage, target: CartTarget) = error("cart")
    }

    private fun recoveryHome(site:Store=Store.JD,vararg extra:JSONObject):ComparePage {
        val raw=screen(site,1L,node("",40,100,890,100,true).put("resourceId","app:id/main_search_bar"),
            node("首页",10,1820,180,100,true).put("selected",true),
            node("购物车",590,1820),node("我的",806,1820),*extra)
        return ComparePage(raw.state,1L,site==Store.JD)
    }

    private fun planned()=CompareRun(Store.TB,Store.JD,CompareClock { 0L },emptyList(),0,true).apply {
        clock.switch()
        selection=JSONObject().put("item","sample").put("specs",org.json.JSONArray().put("A"))
            .put("query",QUERY).put("qty",1)
        brief=SourceProduct.from(this)
        replay=CartReplay("off",false,object:ReplayJournal {
            override fun store(operation:String,site:Store,kind:String):Boolean=error("write")
            override fun clear(operation:String)=error("write")
        })
        step=CompareStep.SEARCH
        navigationPlan=true
        searchState.requireHome=true
    }

    @Test fun navigationUsesOnlyLocalConfirmedBindingAndStopsOnStaleResponse()=runBlocking {
        for (scenario in listOf("wait","open","stale","changed","stop","invalid")) {
            val r=planned()
            val phone=Phone(HOME_CARDS,progress=r.searchState)
            phone.firstFrames=List(24) { recoveryHome() }
            var calls=0
            val session=ComparisonSession(r,phone,{ _,payload ->
                calls++
                assertEquals("navigation",payload.getString("stage"))
                assertEquals(0,payload.getJSONArray("crops").length())
                assertEquals("search_bar",payload.getJSONObject("context").getString("binding"))
                assertFalse(payload.toString().contains(QUERY))
                if (scenario=="stale") r.revision++
                if (scenario=="changed") phone.firstFrames=List(22) { recoveryHome(Store.JD,node("登录验证码",10,700)) }
                val decision=when {
                    scenario=="wait" && calls==1 -> "OBSERVE_AGAIN"
                    scenario=="stop" -> "STOP"
                    scenario=="invalid" -> "ADD"
                    else -> "OPEN_SEARCH"
                }
                JSONObject().put("calls",calls).put("nextAction",decision)
            },{},{})
            try {
                ObservedSearch(Store.JD,session.ui,r.searchState,{},{},SearchRecovery(session)).execute(QUERY)
                assertTrue(scenario in listOf("wait","open"))
                assertEquals(listOf(RECOVER_SEARCH,TYPE,SUBMIT),phone.actions)
            } catch (e:CompareHold) {
                assertFalse("unexpected hold $scenario ${e.hint}",scenario in listOf("wait","open"))
                assertTrue(phone.actions.isEmpty())
            }
            assertEquals(if (scenario=="wait") 2 else 1,calls)
        }
    }

    @Test fun fallbackRejectsOverlaysAndCannotTurnUnrelatedControlsIntoSearch() {
        for (site in Store.entries) {
            val home=recoveryHome(site)
            val bar=requireNotNull(SearchBinding.bar(home))
            assertFalse(SearchBinding.agrees(bar,emptyList()))
            assertFalse(SearchBinding.agrees(bar,listOf(Cell("搜本店",Box(110,116,208,150)))))
            for (label in listOf("拍照","直播","加入购物车","安全验证","操作频繁","搜索")) {
                assertNull(SearchBinding.bar(recoveryHome(site,node(label,120,110,110,60,true))))
            }
            assertNull(SearchBinding.bar(sampleCart(site,1)))
        }
    }

    @Test fun staleResultsCanOnlyUseTheVerifiedBackControlOnce()=runBlocking {
        val r=planned()
        val phone=Phone(HOME_CARDS,progress=r.searchState)
        val state=recordedSearchState(RESULTS)
        val rows=state.getJSONArray("targets")
        rows.objects().filter { it.optString("text")=="返回" }.forEach { it.put("clickable",false) }
        rows.put(node("返回",8,100,75,56,true).put("ref","back"))
        val old=ComparePage(state,1)
        assertNotNull(SearchBinding.back(old))
        phone.firstFrames=List(5) { old }
        val session=ComparisonSession(r,phone,{ _,payload ->
            assertEquals("old_results",payload.getJSONObject("context").getString("surface"))
            JSONObject().put("calls",1).put("nextAction","RETURN")
        },{},{})
        ObservedSearch(Store.JD,session.ui,r.searchState,{},{},SearchRecovery(session)).execute(QUERY)
        assertEquals(listOf(RETURN_RESULTS,SEARCH,TYPE,SUBMIT),phone.actions)
    }

    private fun agent(r:CompareRun,phone:Phone,plan:(Int,JSONObject)->String):JdReproductionAgent {
        r.capabilities(JSONObject().put("toolPlan",1).put("platformPlan",1).put("platformCalls",r.platformMemory.turns))
        return JdReproductionAgent(ComparisonSession(r,phone,{ fn,payload ->
            assertEquals("compare_vision",fn)
            assertEquals("platform",payload.getString("stage"))
            val reply=r.token().put("calls",r.calls+1).put("ok",true).put("assessment","SEARCH")
                .put("platformCalls",r.platformMemory.turns)
            val actions=plan(r.calls,payload)
            if (actions=="STOP") reply.put("assessment","STOP")
            reply.put("plan",JSONArray(actions.split(" ")))
        },{},{}))
    }

    // The incident traces contain timings and decisions only. Replay the
    // failures against an archived home tree plus a synthetic feed conflict.
    @Test fun unknownAndTreeTimeoutReadEvidenceBeforeAnyModelDecision()=runBlocking {
        for (timeout in listOf(false,true)) {
            val r=planned()
            val phone=Phone(HOME_CARDS,progress=r.searchState)
            val raw=recordedSearchState(HOME_CARDS)
            raw.getJSONArray("targets").objects().single { it.optString("ref")=="n83" }
                .getJSONObject("bounds").put("left",780)
            val home=ComparePage(raw,1,true)
            assertTrue(home.detail)
            val fixture=JdSearchEvidenceTest()
            val proof=requireNotNull(fixture.locate(home))
            phone.firstFrames=List(10) { ComparePage(raw,it+1L,true) }
            if (timeout) phone.landingTimeout=home.window
            phone.probe={ page,id ->
                assertEquals(timeout,page==null)
                assertEquals(home.window,id)
                assertTrue(phone.actions.isEmpty())
                JdSearchRead(home,true,SearchVisual(byteArrayOf(1),true,proof))
            }
            agent(r,phone) { turn,request ->
                assertEquals(0,turn)
                assertEquals(1,phone.observations)
                val ctx=request.getJSONObject("context")
                assertEquals("HOME",ctx.getString("surface"))
                assertTrue(ctx.getJSONArray("history").toString().contains("VISUAL_BOUND"))
                assertTrue(ctx.getJSONArray("tools").toString().contains("OPEN_VISUAL"))
                assertTrue(ctx.getJSONArray("facts").toString().contains("JD_MAIN_OBSERVED"))
                assertEquals("masked_header",request.getJSONArray("crops").getString(0))
                "OPEN_VISUAL TYPE SUBMIT READ_RESULTS RANK"
            }.executeStep()
            assertEquals(1,phone.visualTaps)
            assertEquals(listOf(TYPE,SUBMIT),phone.actions)
            assertEquals(CompareStep.RANK,r.step)
        }
    }

    @Test fun unknownResumeReobservesWithoutWaitingForAManualTap()=runBlocking {
        val r=planned()
        val phone=Phone(HOME_CARDS,progress=r.searchState)
        val page=screen(Store.JD,1,node("推荐",30,240))
        phone.firstFrames=List(16) { page }
        phone.probe={ _,_ -> JdSearchRead(page,false) }
        for (attempt in 1..2) {
            try {
                agent(r,phone) { _,req ->
                    val ctx=req.getJSONObject("context")
                    assertEquals(attempt,phone.observations)
                    assertTrue(ctx.getJSONArray("facts").toString().contains("JD_SEARCH_UNCERTAIN"))
                    assertFalse(ctx.getJSONArray("tools").toString().contains("OPEN"))
                    assertEquals(0,req.getJSONArray("crops").length())
                    "STOP"
                }.executeStep()
                fail("no safe control")
            } catch (e:CompareHold) { assertEquals("plan_stop",e.observation) }
            r.searchState.assist.resume()
            r.revision++
        }
        assertEquals(0,phone.visualTaps)
        assertTrue(phone.actions.isEmpty())
    }

    @Test fun timeoutCannotUseAnotherWindowOrAProtectedTree()=runBlocking {
        for (changed in listOf(true,false)) {
            val r=planned()
            val phone=Phone(HOME_CARDS,progress=r.searchState)
            val page=screen(Store.JD,1,node("安全验证",30,290))
            phone.landingTimeout=if (changed) page.window+1 else page.window
            phone.probe={ _,_ -> JdSearchRead(page,true,SearchVisual(byteArrayOf(1),true)) }
            try { agent(r,phone) { _,_ -> error("no model") }.executeStep(); fail("stale window") }
            catch (e:CompareHold) { assertEquals("navigation_changed",e.observation) }
            assertEquals(0,r.calls)
            assertTrue(phone.actions.isEmpty())
        }
    }

    @Test fun serverPlanFailureReobservesOnceAndChecksReceiptBeforeRetry()=runBlocking {
        for (mode in listOf("corrected","repeat","revision","unknown")) {
            val r=planned()
            val phone=Phone(HOME_CARDS,progress=r.searchState)
            r.platformPlan=true
            var frames=0
            var requests=0
            val worker=JdReproductionAgent(ComparisonSession(r,phone,{ _,payload ->
                requests++
                val ctx=payload.getJSONObject("context")
                assertTrue(phone.frames>frames)
                frames=phone.frames
                assertTrue(phone.actions.isEmpty())
                if (requests==1) assertFalse(ctx.has("planError"))
                else assertEquals("FIRST_UNAVAILABLE",ctx.getString("planError"))
                val reply=r.token().put("calls",++r.calls).put("platformCalls",requests)
                if (mode=="revision") reply.put("revision",r.revision+1)
                if (requests==2 && mode=="corrected") reply.put("ok",true).put("assessment","SEARCH")
                    .put("plan",JSONArray(listOf("OPEN_SEARCH","TYPE","SUBMIT","READ_RESULTS","RANK")))
                else reply.put("ok",false).put("error","model").put("issue","plan")
                    .put("planError",if (mode=="unknown") "do_anything" else "FIRST_UNAVAILABLE")
            },{},{}))
            try { worker.executeStep(); assertEquals("corrected",mode) }
            catch (e:CompareHold) {
                assertNotEquals("corrected",mode)
                assertEquals(if (mode=="repeat") "plan_unavailable" else "invalid_plan",e.observation)
            }
            assertEquals(if (mode in setOf("revision","unknown")) 1 else 2,requests)
            if (mode=="corrected") assertEquals(listOf(SEARCH,TYPE,SUBMIT),phone.actions)
            else assertTrue(phone.actions.isEmpty())
        }
    }

    @Test fun plannerRunsOneBatchOnRecordedJdAndReplansOnlyWhenNecessary()=runBlocking {
        for (rejected in listOf(true,false)) {
            val r=planned()
            val phone=Phone(HOME_CARDS,progress=r.searchState)
            phone.declineType=rejected
            agent(r,phone) { turn,payload ->
                assertFalse(payload.toString().contains(QUERY))
                val context=payload.getJSONObject("context")
                assertEquals(if (turn==0) 0 else 1,payload.getJSONArray("crops").length())
                if (turn==0) {
                    assertEquals("HOME",context.getString("surface"))
                    "OPEN_SEARCH TYPE SUBMIT READ_RESULTS RANK"
                } else {
                    assertTrue(rejected)
                    assertEquals("EDITOR",context.getString("surface"))
                    val history=context.getJSONArray("history").objects()
                    assertEquals("TYPE",history.last().getString("tool"))
                    assertEquals("REJECTED",history.last().getString("outcome"))
                    assertFalse(phone.actions.contains(SUBMIT))
                    assertEquals("masked_header",payload.getJSONArray("crops").getString(0))
                    "TYPE"
                }
            }.executeStep()
            assertEquals(CompareStep.RANK,r.step)
            assertTrue(r.cards.isNotEmpty())
            assertEquals(if (rejected) 2 else 1,r.calls)
            assertEquals(listOf(SEARCH,TYPE,SUBMIT),phone.actions)
        }
    }

    @Test fun plannerReceivesVisionBeforeDecidingToOpenANodeLessBarButNotAnUncertainOne()=runBlocking {
        for (positive in listOf(true,false)) {
            val r=planned()
            val phone=Phone(HOME_CARDS,progress=r.searchState)
            phone.visionReady=positive
            phone.firstFrames=List(12) {
                val home=screen(Store.JD,1L,node("首页",10,1820,180,100,true).put("selected",true),
                    node("购物车",590,1820),node("我的",806,1820))
                ComparePage(home.state,it.toLong(),true)
            }
            val agent=agent(r,phone) { turn,payload ->
                val ctx=payload.getJSONObject("context")
                val available=ctx.getJSONArray("tools").toString()
                assertEquals(0,turn)
                assertFalse(available.contains("OPEN_SEARCH"))
                assertFalse(available.contains("INSPECT_SEARCH"))
                assertEquals("masked_header",payload.getJSONArray("crops").getString(0))
                assertEquals(positive,available.contains("OPEN_VISUAL"))
                "OPEN_VISUAL TYPE SUBMIT READ_RESULTS RANK"
            }
            try { agent.executeStep(); assertTrue(positive) }
            catch (e:CompareHold) { assertFalse(positive); assertEquals("invalid_plan",e.observation) }
            assertEquals(if (positive) 1 else 0,phone.visualTaps)
            assertEquals(if (positive) listOf(TYPE,SUBMIT) else emptyList(),phone.actions)
        }
    }

    @Test fun echoMismatchDiscardsSubmitAndReturnsFailureEvidence()=runBlocking {
        val r=planned()
        val phone=Phone(HOME_CARDS,truncate=true,progress=r.searchState)
        val agent=agent(r,phone) { turn,payload ->
            if (turn==0) "OPEN_SEARCH TYPE SUBMIT READ_RESULTS"
            else {
                val context=payload.getJSONObject("context")
                val tools=context.getJSONArray("tools").toString()
                assertFalse(tools.contains("SUBMIT"))
                assertFalse(tools.contains("TYPE"))
                assertTrue(context.getJSONArray("history").toString().contains("MISMATCH"))
                assertEquals("masked_header",payload.getJSONArray("crops").getString(0))
                "STOP"
            }
        }
        try { agent.executeStep(); fail("truncated query") }
        catch (e:CompareExit) { assertTrue(e.hint.contains("搜索栏")) }
        assertEquals(listOf(SEARCH,TYPE),phone.actions)
        assertEquals(2,r.calls)
    }

    @Test fun pauseDropsPlanAndAcceptedEntryIsNeverSentAgain()=runBlocking {
        val r=planned()
        val phone=Phone(HOME_CARDS,progress=r.searchState)
        phone.interruptEntry=true
        try { agent(r,phone) { _,_ -> "OPEN_SEARCH TYPE SUBMIT" }.executeStep(); fail("pause") }
        catch (e:CompareHold) { assertEquals("interrupted",e.hint) }
        r.revision++
        phone.screen=HOME_CARDS
        try {
            agent(r,phone) { _,payload ->
                assertFalse(payload.getJSONObject("context").getJSONArray("tools").toString().contains("OPEN_SEARCH"))
                "OPEN_SEARCH"
            }.executeStep()
            fail("repeated entry")
        } catch (e:CompareHold) { assertEquals("invalid_plan",e.observation) }
        assertEquals(listOf(SEARCH),phone.actions)
    }

    @Test fun plannerRebindsRejectedHomeButNeverResendsAnAcceptedTap()=runBlocking {
        for (refused in listOf(true,false)) {
            val r=planned()
            val phone=Phone(CART_PAGE,ignored=if (refused) null else HOME,progress=r.searchState)
            phone.declineHome=refused
            val agent=agent(r,phone) { turn,payload ->
                val ctx=payload.getJSONObject("context")
                val offered=ctx.getJSONArray("tools").toString()
                if (turn>0) {
                    val last=ctx.getJSONArray("history").objects().last()
                    assertEquals(if (refused) "REJECTED" else "TIMEOUT",last.getString("outcome"))
                    assertEquals(refused,offered.contains("HOME"))
                }
                if (turn==0 || refused) "HOME OPEN_SEARCH TYPE SUBMIT READ_RESULTS" else "STOP"
            }
            try { agent.executeStep(); assertTrue(refused) }
            catch (e:CompareHold) { assertFalse(refused); assertEquals("plan_stop",e.observation) }
            assertEquals(if (refused) listOf(HOME,SEARCH,TYPE,SUBMIT) else listOf(HOME),phone.actions)
        }
    }

    @Test fun resumingOnJdHomeDoesNotRequireUserToOpenTheEditor()=runBlocking {
        val r=planned()
        val phone=Phone(HOME_CARDS,progress=r.searchState)
        try { agent(r,phone) { _,_ -> "STOP" }.executeStep(); fail("expected stop") }
        catch (e:CompareHold) { assertEquals("plan_stop",e.observation) }
        r.revision++
        r.searchState.assist.resume()
        agent(r,phone) { _,_ -> "OPEN_SEARCH TYPE SUBMIT READ_RESULTS" }.executeStep()
        assertFalse(r.searchState.assist.awaiting)
        assertEquals(listOf(SEARCH,TYPE,SUBMIT),phone.actions)
    }

    // c5e20abba9. The last reply contained OPEN_SEARCH alone. The editor
    // arrived before the loop stopped. No sixth model request is permitted.
    @Test fun fifthTurnOpeningJdCanCompleteWithoutAnotherPlanEvenAfterPause()=runBlocking {
        for (pause in listOf(false,true)) {
            val r=planned()
            r.calls=7
            r.platformMemory.turns=4
            val phone=Phone(HOME_CARDS,progress=r.searchState)
            phone.interruptEntry=pause
            val worker=agent(r,phone) { _,payload ->
                assertEquals(5,r.platformMemory.turns)
                assertEquals("HOME",payload.getJSONObject("context").getString("surface"))
                "OPEN_SEARCH"
            }
            if (pause) {
                try { worker.executeStep(); fail("pause after accepted tap") }
                catch (e:CompareHold) { assertEquals("interrupted",e.hint) }
                r.revision++
                assertTrue(r.searchState.entrySent)
            }
            assertNull(worker.executeStep())
            assertEquals(CompareStep.RANK,r.step)
            assertEquals(8,r.calls)
            assertEquals(5,r.platformMemory.turns)
            assertEquals(listOf(SEARCH,TYPE,SUBMIT),phone.actions)
            assertTrue(r.searchState.readBack && r.searchState.submitted && r.cards.isNotEmpty())
        }
    }

    @Test fun unboundJdScreenshotWaitsForNativeControlWithoutSpendingPlannerTurns()=runBlocking {
        val r=planned()
        r.searchState.dispatched=SearchLaunch.HOME
        val phone=Phone(HOME_CARDS,progress=r.searchState)
        val page=screen(Store.JD,1,node("推荐",30,240))
        phone.firstFrames=listOf(page,page)
        phone.probe={ _,_ -> JdSearchRead(page,false) }
        agent(r,phone) { _,_ -> error("no plan needed") }.executeStep()
        assertEquals(1,phone.observations)
        assertEquals(0,r.platformMemory.turns)
        assertEquals(listOf(SEARCH,TYPE,SUBMIT),phone.actions)
        assertEquals(CompareStep.RANK,r.step)
    }

    @Test fun exhaustedPlanEndsInsteadOfOfferingAnotherResume()=runBlocking {
        val r=planned()
        val phone=Phone(HOME_CARDS,progress=r.searchState)
        try { agent(r,phone) { _,_ -> "WAIT" }.executeStep(); fail("expected terminal limit") }
        catch (e:CompareExit) { assertTrue(e.hint.contains("上限")) }
        assertEquals(5,r.platformMemory.turns)
        assertTrue(phone.actions.isEmpty())
    }

    @Test fun interruptedPlanningResumesFromAdmittedCallsOnly()=runBlocking {
        for (consumed in 0..1) {
            val r=planned()
            val phone=Phone(HOME_CARDS,progress=r.searchState)
            try {
                agent(r,phone) { _,_ -> throw CompareHold("interrupted") }.executeStep()
                fail("no receipt")
            } catch (e:CompareHold) { assertEquals("interrupted",e.hint) }
            assertTrue(phone.actions.isEmpty())
            r.revision++
            r.calls=consumed
            r.alignPlatformTurns(JSONObject().put("platformCalls",consumed))
            agent(r,phone) { _,_ -> "OPEN_SEARCH TYPE SUBMIT READ_RESULTS RANK" }.executeStep()
            assertEquals(1+consumed,r.platformMemory.turns)
            assertEquals(listOf(SEARCH,TYPE,SUBMIT),phone.actions)
        }
    }

    @Test fun plannerNeverExecutesStaleOrMalformedInstructions()=runBlocking {
        for (mode in listOf("revision","locked","window","unknown","repeat","unexpected","trailingStop")) {
            val r=planned()
            val phone=Phone(HOME_CARDS,progress=r.searchState)
            val agent=agent(r,phone) { turn,_ ->
                if (turn>0) "STOP" else when (mode) {
                    "revision" -> { r.revision++; "OPEN_SEARCH" }
                    "locked" -> { r.replay!!.locked=true; "OPEN_SEARCH" }
                    "window" -> { phone.screen=CART_PAGE; "OPEN_SEARCH" }
                    "trailingStop" -> "OPEN_SEARCH STOP"
                    "unknown" -> "OPEN_SEARCH ADD"
                    "repeat" -> "OPEN_SEARCH OPEN_SEARCH"
                    else -> "SUBMIT"
                }
            }
            try { agent.executeStep(); fail(mode) } catch (_:CompareHold) {}
            assertTrue(mode,phone.actions.isEmpty())
        }
    }

    @Test fun mainConflictBindsWithoutScreenshotsOrClickingTheFeed() = runBlocking {
        val phone=Phone(HOME_CARDS)
        phone.feedAction=true
        val original=phone.page(Store.JD)
        assertFalse(original.detail)
        assertNotNull(original.find(SEARCH))
        phone.progress.requireHome=true
        phone.search()
        assertEquals(0,phone.inspections)
        assertEquals(0,phone.backs)
        assertEquals(listOf(SEARCH,TYPE,SUBMIT),phone.actions)
        assertTrue(phone.frames<12)
    }

    @Test fun acceptedEntrySurvivesPauseBeforeAndroidCallback() = runBlocking {
        val phone=Phone(HOME_CARDS)
        phone.progress.requireHome=true
        phone.interruptEntry=true
        try { phone.search();fail("missing interruption") }
        catch (e:CompareHold) { assertEquals("interrupted",e.hint) }
        assertFalse(phone.progress.requireHome)
        assertTrue(phone.progress.entrySent)
        phone.screen=HOME_CARDS
        try { phone.search();fail("repeated entry") }
        catch (e:CompareHold) { assertEquals("search_entry_sent",e.observation) }
        phone.screen=IDLE
        phone.search()
        assertEquals(listOf(SEARCH,TYPE,SUBMIT),phone.actions)
    }

    @Test fun aConfirmedMainWithNoSearchControlStopsWithout22IdenticalFrames() = runBlocking {
        val phone=Phone(HOME_CARDS)
        phone.progress.requireHome=true
        phone.firstFrames=List(22) {
            val p=screen(Store.JD,it.toLong(),node("首页",20,1820,175,100,true).put("selected",true),
                node("购物车",600,1820),node("我的",810,1820),node("加入购物车",810,1530,110,90,true))
            ComparePage(p.state,p.frame,true)
        }
        try { phone.search(); fail("blind click") } catch (e:CompareHold) { assertTrue(e.hint.contains("全站搜索框")) }
        assertEquals(1,phone.inspections)
        assertTrue(phone.actions.isEmpty())
        assertEquals(0,phone.backs)
        assertEquals(5,phone.frames)
        phone.progress.assist.resume()
        assertTrue(phone.progress.assist.awaiting)
    }

    @Test fun restoredMainWithASingleFeedButtonDoesNotBackOut() = runBlocking {
        val phone=Phone(HOME_CARDS)
        phone.firstFrames=List(3) { frame ->
            val p=screen(Store.JD,frame.toLong(),node("加入购物车",810,1530,110,90,true))
            ComparePage(p.state.put("windowId",3023),p.frame,true)
        }
        phone.search()
        assertEquals(1,phone.inspections)
        assertEquals(0,phone.backs)
        assertEquals(listOf(SEARCH,TYPE,SUBMIT),phone.actions)
    }

    @Test fun aRealDetailBackObservesTwoHomeFramesBeforeSearch() = runBlocking {
        val phone=Phone(HOME_CARDS)
        phone.firstFrames=List(3) { frame ->
            screen(Store.JD,frame.toLong(),node("商品",80,60),node("详情",390,60),
                node("加入购物车",355,1780,300,100,true),node("立即购买",655,1780,320,100,true))
        }
        phone.search()
        assertEquals(1,phone.backs)
        assertEquals(2,phone.afterReturn)
        assertEquals(listOf(SEARCH,TYPE,SUBMIT),phone.actions)
    }

    @Test fun noBackOrTapWhenTheWholeFeedRemainsAmbiguous() = runBlocking {
        val phone=Phone(HOME_CARDS)
        phone.firstFrames=List(22) { screen(Store.JD,it.toLong(),node("加入购物车",810,1530,110,90,true)) }
        try { phone.search(); fail("unexpected navigation") } catch (_:CompareHold) {}
        assertEquals(1,phone.inspections)
        assertEquals(0,phone.backs)
        assertTrue(phone.actions.isEmpty())
    }

    @Test fun cartToResultsViaHomeWithAddButtons() = runBlocking {
        val phone = Phone(CART_PAGE)
        phone.search()
        assertEquals(listOf(HOME, SEARCH, TYPE, SUBMIT), phone.actions)
        assertEquals(RESULTS, phone.screen)
    }

    @Test fun requireTheCompleteQueryBeforeEitherSubmissionRoute() = runBlocking {
        verifyQuery("示例牌篮球鞋低帮实战训练鞋 XY1234-567 黑白")
    }

    internal suspend fun verifyQuery(term: String) {
        for (label in listOf(false,true)) {
            val normal=Phone(CART_PAGE,labelOnly=label,query=term)
            normal.search()
            assertEquals(listOf(HOME,SEARCH,TYPE,SUBMIT),normal.actions)
            val partial=Phone(CART_PAGE,labelOnly=label,query=term,truncate=true)
            try { partial.search(); fail("truncated echo") } catch (_: CompareHold) {}
            assertEquals(listOf(HOME,SEARCH,TYPE),partial.actions)
        }
    }

    @Test fun retriesUnchangedCartHomeOnce() = runBlocking {
        val phone = Phone(CART_PAGE, home = HOME_CHIPS, ignored = HOME)
        phone.search()
        assertEquals(listOf(HOME, HOME, SEARCH, TYPE, SUBMIT), phone.actions)
        assertEquals(RESULTS, phone.screen)
    }

    @Test fun alreadyOnHomeRetriesOnlyTheUnresponsiveEntry() = runBlocking {
        val phone = Phone(HOME_CHIPS, ignored = SEARCH, labelOnly = true)
        phone.search()
        assertEquals(listOf(SEARCH, SEARCH, TYPE, SUBMIT), phone.actions)
        assertEquals(RESULTS, phone.screen)
    }

    @Test fun unchangedNavigationStopsAfterTwoTaps() = runBlocking {
        for ((screen, action) in listOf(CART_PAGE to HOME, HOME_CARDS to SEARCH)) {
            val phone = Phone(screen, ignored = action, stalled = true)
            try { phone.search(); fail("stalled $action") } catch (_: CompareHold) {}
            assertEquals(listOf(action, action), phone.actions)
        }
    }

    @Test fun resumedSearchWaitsForTheResultWithoutDispatchingAgain() = runBlocking {
        val phone = Phone(HOME_CARDS)
        phone.waitForResults = 40
        try { phone.search(); fail("no results yet") } catch (_: CompareHold) {}
        assertTrue(phone.progress.submitted)
        phone.waitForResults = 1
        phone.search()
        assertEquals(RESULTS, phone.screen)
        assertEquals(listOf(SEARCH, TYPE, SUBMIT), phone.actions)
    }

    @Test fun entryCheckRequiresOneDispatchAndANewFocusedBlankEditor() = runBlocking {
        for (scenario in listOf("ready","occupied","sameWindow","noFocus","noReceipt","cart","stalled")) {
            val phone=Phone(HOME_CARDS)
            val home=ComparePage(recordedSearchState(if (scenario=="cart") CART_PAGE else HOME_CARDS)
                .put("windowId",11),1,true)
            val editor=recordedSearchState(IDLE).put("windowId",if (scenario=="sameWindow") 11 else 12)
            editor.getJSONArray("targets").objects().single { it.optBoolean("editable") }
                .put("focused",scenario!="noFocus").put("value",if (scenario=="occupied") QUERY else "")
            var opens=0
            val ui=object:ComparePort by phone {
                override suspend fun searchFrame(store:Store,immediate:Boolean)=
                    if (opens==0 || scenario=="stalled") home else ComparePage(editor,2)
                override suspend fun openSearch(site:Store,page:ComparePage,entry:JSONObject,q:String,
                                                accepted:()->Unit):Boolean {
                    assertEquals(Store.JD,site)
                    assertSame(home.find(SEARCH),entry)
                    assertEquals("",q)
                    opens++
                    if (scenario!="noReceipt") accepted()
                    return true
                }
            }
            val output=mutableListOf<String>()
            var receipts=0
            val ok=try { JdEntryProbe.run(ui,{ receipts++ },output::add); true }
                catch (_:CompareHold) { false }
            assertEquals("$scenario $output",scenario=="ready",ok)
            assertEquals(if (scenario=="cart") 0 else 1,opens)
            assertEquals(if (scenario=="noReceipt") 0 else opens,receipts)
            assertTrue(phone.actions.isEmpty())
            assertEquals(ok,output.any { it.startsWith("verified ") })
        }
    }

    @Test fun anotherTermAlreadyInTheEditorIsNeverOverwritten() = runBlocking {
        val phone = Phone(READY)
        try { phone.search(); fail("different query") } catch (_: CompareHold) {}
        assertTrue(phone.actions.isEmpty())
    }
}
