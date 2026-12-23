package com.dealpilot.mobile

import com.dealpilot.mobile.ReadAction.*
import kotlinx.coroutines.runBlocking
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
            assertSame(old.find(op), n)
            val tree=page(site)
            val live=if (old.confirmedHome) JdHomeSearch.afterMain(tree,old.window) else tree
            val bound = requireNotNull(live.rebind(old, requireNotNull(n), op, q)) { "$screen cannot bind $op" }
            val hit = requireNotNull(live.actionHit(op, bound))
            assertEquals(op == SEARCH || op == SUBMIT && !bound.optBoolean("clickable"), hit.gesture)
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
        override suspend fun cards(site: Store, p: ComparePage, cards: List<Listing>) = error("cards")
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

    @Test fun anotherTermAlreadyInTheEditorIsNeverOverwritten() = runBlocking {
        val phone = Phone(READY)
        try { phone.search(); fail("different query") } catch (_: CompareHold) {}
        assertTrue(phone.actions.isEmpty())
    }
}
