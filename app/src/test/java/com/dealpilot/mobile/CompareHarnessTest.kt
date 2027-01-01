package com.dealpilot.mobile

import kotlinx.coroutines.runBlocking
import org.json.JSONArray
import org.json.JSONObject
import org.junit.Assert.*
import org.junit.Test

/** Replay native trees, including a re-ordered list. No merchant, model or actual cart is contacted. */
class CompareHarnessTest {
    private suspend fun CompareHarness.confirm(run:CompareRun) {
        try { execute(); fail("confirmation required") }
        catch (e:CompareHold) {
            assertEquals("confirm_source",e.observation)
            for (value in listOf("运动鞋","黑色","42","2双","X201")) assertTrue(e.hint.contains(value))
        }
        assertEquals(CompareStep.CONFIRM_SOURCE,run.step)
        assertFalse(run.clock.onTarget)
        assertTrue(run.confirmSource())
        assertFalse(run.confirmSource())
    }

    @Test fun onlyOneExplicitConfirmationStartsSearchEvenIfTargetCartIsUnreadable() = runBlocking {
        for ((source,target) in listOf(Store.JD to Store.TB,Store.TB to Store.JD)) {
            val phone=Replay(source,target,true).apply { incomplete=true }
            val (run,harness)=phone.harness(add="off",check=false)
            assertFalse(run.confirmSource())
            repeat(2) {
                try { harness.execute(); fail("automatic continuation") }
                catch (e:CompareHold) { assertEquals("confirm_source",e.observation) }
                assertEquals(listOf("selection"),phone.calls)
                assertEquals(listOf(source),phone.opened)
                assertEquals("sourceCart",phone.scene)
                assertTrue(phone.actions.isEmpty())
            }
            run.interrupted=true
            assertFalse(run.confirmSource())
            run.interrupted=false
            harness.confirm(run)
            assertEquals("没有找到可核对的商品",harness.execute())
            assertEquals(1,phone.searchLaunches)
            assertEquals(listOf(ReadAction.SEARCH,ReadAction.TYPE,ReadAction.SUBMIT),phone.actions)
            assertEquals("X201",phone.text)
            assertTrue(phone.permissions.isEmpty())
        }
    }

    @Test fun confirmedCartUsesNativeWorkflowBeforeRankingInBothDirections() = runBlocking {
        for ((from,to) in listOf(Store.JD to Store.TB, Store.TB to Store.JD, Store.JD to Store.TM)) {
            val phone=Replay(from,to).apply { planner=true; present=true; marked=true }
            val (run,harness)=phone.harness("off",false)
            harness.confirm(run)
            assertTrue(run.platformPlan)
            assertEquals(listOf("selection"),phone.calls)
            assertEquals(0,phone.searchLaunches)
            assertTrue(phone.actions.isEmpty())
            assertEquals("两边购物车已核对",harness.execute())
            assertEquals(listOf("selection","rank","panel","cart_match"),phone.calls)
            assertEquals(1,phone.searchLaunches)
            assertEquals(0,run.platformMemory.turns)
            assertTrue(run.searchState.launchSent)
            assertEquals("X201",phone.text)
            assertEquals(listOf(ReadAction.SEARCH,ReadAction.TYPE,ReadAction.SUBMIT),phone.actions.take(3))
            assertEquals(listOf(from,to),phone.opened)
            assertTrue(phone.permissions.isEmpty())
            assertEquals(0,phone.adds+phone.checks)
        }
    }

    private val linkRoutes=listOf(Store.TB to Store.JD, Store.JD to Store.TB)

    @Test fun dispatchedLinkResumesOnTheCurrentResultsWithoutOpeningHomeOrResubmitting()=runBlocking {
        for ((from,to) in linkRoutes) for (title in listOf("X201","")) {
            val phone=Replay(from,to).apply { planner=true; present=true; marked=true }
            val (run,harness)=phone.harness("off",false)
            phone.onLink={
                // startActivity returned, but the foreground wait was interrupted.
                run.searchState.dispatched=SearchLaunch.LINK
                throw CompareHold("切换页面","interrupted")
            }
            harness.confirm(run)
            try { harness.execute(); fail("expected pause after dispatch") }
            catch (e:CompareHold) { assertEquals("interrupted",e.observation) }
            assertEquals(CompareStep.OPEN,run.step)
            assertTrue(run.searchState.pendingLink)
            assertFalse(run.searchState.awaitingForeground)
            assertNull(run.platformMemory.submission)
            run.revision++
            phone.scene="list"
            phone.header=title
            assertEquals("两边购物车已核对",harness.execute())
            assertSame(run.brief,run.platformMemory.submission)
            assertEquals(1,phone.links)
            assertEquals(0,phone.searchLaunches)
            assertEquals(if (title.isEmpty()) listOf(true) else emptyList(),phone.headers)
            assertEquals(if (title.isEmpty()) listOf("selection","platform","rank","panel","cart_match")
                else listOf("selection","rank","panel","cart_match"),phone.calls)
            assertEquals(ReadAction.DETAIL,phone.actions.first())
            assertEquals(0,phone.adds+phone.checks)
        }
    }

    @Test fun interruptedJdLinkSurvivesASecondPauseAndALateDetailFrame()=runBlocking {
        val phone=Replay(Store.TB,Store.JD).apply { planner=true; present=true; marked=true }
        val (run,harness)=phone.harness("off",false)
        phone.onLink={
            run.searchState.dispatched=SearchLaunch.LINK
            throw CompareHold("切换窗口","interrupted")
        }
        harness.confirm(run)
        suspend fun pause(reason:String) {
            try { harness.execute(); fail("expected pause: $reason") }
            catch (e:CompareHold) { assertEquals(reason,e.observation) }
            assertEquals(CompareStep.OPEN,run.step)
            assertTrue(run.searchState.pendingLink)
            assertNull(run.platformMemory.submission)
            assertTrue(run.cards.isEmpty() && phone.actions.isEmpty())
            run.revision++
        }
        pause("interrupted")
        phone.beforeLanding={
            assertTrue(run.searchState.stationaryRefresh(CompareStep.OPEN,Store.JD,0,0,false) { true })
            phone.scene="detail"
            throw CompareHold("检测到点击","click")
        }
        pause("click")
        // On return the tree can lag behind the visible results. A single
        // detail frame at the old retry limit must not launch the home page.
        var reads=0
        fun scheduleFrame() {
            phone.beforeLanding={
                if (++reads<=6) scheduleFrame()
                when (reads) {
                    in 1..5 -> throw CompareHold("窗口切换","window_switch")
                    6 -> phone.scene="detail"
                    else -> { phone.header="X201"; phone.scene="list" }
                }
            }
        }
        scheduleFrame()
        phone.onHome={ fail("returned to home instead of observing the result link") }
        assertEquals("两边购物车已核对",harness.execute())
        assertEquals(1,phone.links)
        assertEquals(0,phone.searchLaunches)
        assertSame(run.brief,run.platformMemory.submission)
        assertEquals(ReadAction.DETAIL,phone.actions.first())
        assertFalse(phone.actions.any { it in setOf(ReadAction.SEARCH,ReadAction.TYPE,ReadAction.SUBMIT) })
        assertEquals(0,phone.adds+phone.checks)
    }

    @Test fun staleOrUnresolvedLinkActuallyLaunchesHomeOnceEvenIfPausedAgain()=runBlocking {
        for ((from,to) in linkRoutes) for (sent in listOf(true,false)) {
            val phone=Replay(from,to).apply { planner=true; present=true; marked=true }
            val (run,harness)=phone.harness("off",false)
            phone.onLink={
                phone.header="X201 Pro"
                phone.scene="list"
                sent
            }
            phone.onHome={
                assertTrue(run.searchState.requireHome)
                assertFalse(run.searchState.submitted)
                assertNull(run.platformMemory.submission)
                assertTrue(run.cards.isEmpty() && phone.actions.isEmpty() && phone.headers.isEmpty())
                run.searchState.dispatched=SearchLaunch.HOME
                phone.header=""
                throw CompareHold("暂停","after_home")
            }
            harness.confirm(run)
            try { harness.execute(); fail("expected home fallback") }
            catch (e:CompareHold) { assertEquals("after_home",e.observation) }
            run.revision++
            assertEquals("两边购物车已核对",harness.execute())
            assertEquals(1,phone.links)
            assertEquals(1,phone.searchLaunches)
            assertEquals(listOf(ReadAction.SEARCH,ReadAction.TYPE,ReadAction.SUBMIT),phone.actions.take(3))
        }
    }

    @Test fun freshLinkWaitsThroughWindowSwitchAndRechecksResultsAfterAnAd()=runBlocking {
        for ((from,to) in linkRoutes) {
            val phone=Replay(from,to).apply {
                planner=true; present=true; marked=true; popups=true; cartVision=true
                onLink={ scene="ad"; header="X201"; true }
                beforeLanding={ throw CompareHold("应用切换","window_switch") }
            }
            val (run,harness)=phone.harness("off",false)
            harness.confirm(run)
            assertEquals("两边购物车已核对",harness.execute())
            assertEquals(1,phone.links)
            assertEquals(0,phone.searchLaunches)
            assertEquals(ReadAction.DISMISS_AD,phone.actions.first())
            assertEquals(1,phone.actions.count { it==ReadAction.DISMISS_AD })
            assertFalse(phone.actions.any { it in setOf(ReadAction.SEARCH,ReadAction.TYPE,ReadAction.SUBMIT) })
            assertTrue(phone.calls.indexOf("popup")<phone.calls.indexOf("rank"))
        }
    }

    @Test fun verificationDuringLinkLandingPausesAndResumesWithoutSendingAnotherIntent()=runBlocking {
        for ((from,to) in linkRoutes) {
            val phone=Replay(from,to).apply {
                planner=true; present=true; marked=true
                onLink={ scene="verification"; true }
            }
            val (run,harness)=phone.harness("off",false)
            harness.confirm(run)
            try { harness.execute(); fail("protected shop") }
            catch (e:CompareHold) { assertEquals("plan_protected",e.observation) }
            assertTrue(run.searchState.pendingLink)
            assertTrue(run.cards.isEmpty() && phone.actions.isEmpty())
            assertEquals(listOf("selection"),phone.calls)
            run.revision++
            phone.scene="list"
            phone.header="X201"
            assertEquals("两边购物车已核对",harness.execute())
            assertEquals(1,phone.links)
            assertEquals(0,phone.searchLaunches)
        }
    }

    @Test fun anUnreadableLinkHeaderCannotAuthorizeReadingCards()=runBlocking {
        for ((from,to) in linkRoutes) {
            val phone=Replay(from,to).apply {
                planner=true; present=true; marked=true; unavailableHeaders=2
                onLink={ scene="list"; true }
            }
            val (run,harness)=phone.harness("off",false)
            harness.confirm(run)
            try { harness.execute(); fail("unverified results") }
            catch (e:CompareHold) { assertEquals("header_unreadable",e.observation) }
            assertTrue(run.cards.isEmpty() && phone.actions.isEmpty())
            assertEquals(listOf("selection"),phone.calls)
            assertEquals(0,phone.searchLaunches)
            run.revision++
            phone.header="X201"
            assertEquals("两边购物车已核对",harness.execute())
            assertEquals(1,phone.links)
        }
    }

    // 517a744707. The first frames were from another tab. Android rejected
    // OPEN_SEARCH before dispatch. A later scroll interrupted the last plan.
    @Test fun taobaoResumesAfterWindowSwitchWithNoModelTurnsLeft()=runBlocking {
        for (pause in listOf(false,true)) {
            val phone=Replay(Store.JD,Store.TB).apply {
                planner=true; marked=true; present=true
                otherTabFrames=2
                rejectEntry=true
                pauseAfterRejection=pause
            }
            val (run,harness)=phone.harness("off",false)
            harness.confirm(run)
            if (pause) {
                try { harness.execute(); fail("interruption before dispatch") }
                catch (e:CompareHold) { assertEquals("scroll",e.observation) }
                assertEquals(CompareStep.SEARCH,run.step)
                assertTrue(phone.actions.isEmpty())
                assertFalse(run.searchState.entrySent)
                assertEquals(0,run.platformMemory.turns)
                run.revision++
                run.alignPlatformTurns(JSONObject().put("platformCalls",5))
                repeat(5) { phone.calls+="platform" }
                run.calls=phone.calls.size
            }
            assertEquals("两边购物车已核对",harness.execute())
            assertEquals(if (pause) 5 else 0,run.platformMemory.turns)
            assertEquals(1,phone.searchLaunches)
            assertEquals(1,phone.rejectedEntries)
            assertEquals(listOf(ReadAction.SEARCH,ReadAction.TYPE,ReadAction.SUBMIT),phone.actions.take(3))
            assertEquals(1,phone.actions.count { it==ReadAction.SEARCH })
            assertEquals(listOf("rank","panel","cart_match"),phone.calls.takeLast(3))
            assertEquals(0,phone.adds+phone.checks)
        }
    }

    @Test fun twoRejectionsAcrossPausesReachThePlannerBeforeAnotherAttempt()=runBlocking {
        for ((from,to) in listOf(Store.JD to Store.TB,Store.TB to Store.JD)) {
            val phone=Replay(from,to).apply { planner=true; marked=true; present=true }
            val (run,harness)=phone.harness("off",false)
            harness.confirm(run)
            repeat(2) { index ->
                phone.rejectEntry=true
                phone.pauseAfterRejection=true
                try { harness.execute(); fail("expected pause") }
                catch (e:CompareHold) { assertEquals("scroll",e.observation) }
                assertEquals(index+1,phone.rejectedEntries)
                assertFalse(run.searchState.entrySent)
                assertTrue(phone.actions.isEmpty())
                assertEquals(0,run.platformMemory.turns)
                run.revision++
            }
            assertEquals("两边购物车已核对",harness.execute())
            assertEquals(1,run.platformMemory.turns)
            val history=requireNotNull(phone.plannerHistory)
            assertEquals(if (to==Store.TB) 3 else 2,history.length())
            for (i in 0..1) {
                assertEquals("OPEN_SEARCH",history.getJSONObject(i).getString("tool"))
                assertEquals("REJECTED",history.getJSONObject(i).getString("outcome"))
            }
            if (to==Store.TB) {
                assertEquals("INSPECT_SEARCH",history.getJSONObject(2).getString("tool"))
                assertEquals("UNAVAILABLE",history.getJSONObject(2).getString("outcome"))
            }
            assertEquals(1,phone.searchLaunches)
            assertEquals(1,phone.actions.count { it==ReadAction.SEARCH })
            assertEquals(1,phone.actions.count { it==ReadAction.SUBMIT })
        }
    }

    @Test fun rejectedTypingReobservesTheEditorWithAnImageInBothDirections()=runBlocking {
        for ((from,to) in listOf(Store.JD to Store.TB,Store.TB to Store.JD)) {
            val phone=Replay(from,to).apply { planner=true; present=true; marked=true; unsentTypes=2 }
            val (run,harness)=phone.harness("off",false)
            harness.confirm(run)
            assertEquals("两边购物车已核对",harness.execute())
            assertEquals(listOf(false),phone.headers)
            assertEquals(1,run.platformMemory.turns)
            assertEquals(3,phone.actions.count { it==ReadAction.TYPE }) // two rejections, one dispatched
            assertEquals(1,phone.actions.count { it==ReadAction.SUBMIT })
            assertEquals(1,phone.searchLaunches)
        }
    }

    @Test fun interruptedSubmissionKeepsItsReceiptAndVerifiesMissingTitleOnce()=runBlocking {
        for ((from,to) in listOf(Store.JD to Store.TB,Store.TB to Store.JD)) {
            for (title in listOf("", "X201", "X201 Pro")) {
                val phone=Replay(from,to).apply {
                    planner=true; present=true; marked=true
                    pauseAfterSubmit=true
                    header=title
                }
                val (run,harness)=phone.harness("off",false)
                harness.confirm(run)
                try { harness.execute(); fail("expected interruption") }
                catch (e:CompareHold) { assertEquals("scroll",e.observation) }
                assertTrue(run.searchState.submitted)
                assertSame(run.brief,run.platformMemory.submission)
                run.revision++
                if (title=="X201 Pro") {
                    try { harness.execute(); fail("wrong query") }
                    catch (e:CompareExit) { assertTrue(e.hint.contains("不符")) }
                    assertFalse("rank" in phone.calls)
                } else assertEquals("两边购物车已核对",harness.execute())
                assertEquals(if (title.isEmpty()) listOf(true) else emptyList(),phone.headers)
                assertEquals(1,phone.searchLaunches)
                assertEquals(1,phone.actions.count { it==ReadAction.TYPE })
                assertEquals(1,phone.actions.count { it==ReadAction.SUBMIT })
                assertEquals(0,phone.adds+phone.checks)
            }
        }
    }

    @Test fun refreshingHeaderIsReadAgainBeforeAskingThePlanner()=runBlocking {
        val phone=Replay(Store.JD,Store.TB).apply {
            planner=true; present=true; marked=true; unsentTypes=2; unavailableHeaders=1
        }
        val (run,harness)=phone.harness("off",false)
        harness.confirm(run)
        assertEquals("两边购物车已核对",harness.execute())
        assertEquals(listOf(false,false),phone.headers)
        assertEquals(1,run.platformMemory.turns)
        assertEquals(1,phone.actions.count { it==ReadAction.SUBMIT })
    }

    @Test fun missingRecoveryImageDoesNotStartATextOnlyPlanningLoop()=runBlocking {
        val phone=Replay(Store.TB,Store.JD).apply { planner=true; unsentTypes=2; unavailableHeaders=3 }
        val (run,harness)=phone.harness("off",false)
        harness.confirm(run)
        try { harness.execute(); fail("needs header") }
        catch (e:CompareHold) { assertEquals("header_unreadable",e.observation) }
        run.revision++
        try { harness.execute(); fail("bounded stop") }
        catch (e:CompareExit) { assertTrue(e.hint.contains("搜索栏")) }
        assertEquals(0,run.platformMemory.turns)
        assertEquals(2,phone.actions.count { it==ReadAction.TYPE })
        assertEquals(0,phone.actions.count { it==ReadAction.SUBMIT })
    }

    @Test fun exhaustedPlannerNeverTypesIntoRestoredEditorsOrRepeatsUnconfirmedActions()=runBlocking {
        for (failure in listOf("editor","echo","submit","budget")) {
            val phone=Replay(Store.JD,Store.TB).apply {
                planner=true
                if (failure=="editor") launchLanding="search"
                if (failure=="echo") echo=false
                if (failure=="submit") stuck=true
            }
            val (run,harness)=phone.harness("off",false)
            harness.confirm(run)
            run.alignPlatformTurns(JSONObject().put("platformCalls",5))
            run.calls=if (failure=="budget") 11 else 6
            try { harness.execute(); fail("must stop on "+failure) }
            catch (e:CompareExit) { assertTrue(e.hint.contains("上限")) }
            val expected=when (failure) {
                "echo" -> listOf(ReadAction.SEARCH,ReadAction.TYPE)
                "submit" -> listOf(ReadAction.SEARCH,ReadAction.TYPE,ReadAction.SUBMIT)
                else -> emptyList()
            }
            assertEquals(failure,expected,phone.actions)
            assertEquals(listOf("selection"),phone.calls)
        }
    }

    @Test fun jdWaitsForTheCartButtonAfterThePanelAndOpensItOnce() = runBlocking {
        for (delay in listOf(2,10)) {
            val phone=Replay(Store.TB,Store.JD).apply {
                planner=true; present=true; marked=true; toolbarDelay=delay
            }
            val (run,harness)=phone.harness("off",false)
            harness.confirm(run)
            if (delay==2) {
                assertEquals("两边购物车已核对",harness.execute())
                assertEquals(1,phone.actions.count { it==ReadAction.CART })
                assertEquals(listOf("selection","rank","panel","cart_match"),phone.calls)
            } else {
                try { harness.execute(); fail("missing button") }
                catch (e:CompareHold) { assertEquals("jd_cart_entry",e.observation) }
                assertFalse(ReadAction.CART in phone.actions)
                assertEquals(7,phone.pendingToolbar)
            }
            assertEquals(0,phone.adds+phone.checks)
        }
    }

    @Test fun jdResultRefreshReturnsToTheSameSearchAndChecksIdentityBeforeSpecs() = runBlocking {
        val phone=Replay(Store.TB,Store.JD).apply {
            planner=true; present=true; marked=true; identityEnabled=true
            transientResult=true; unstableFrames=1
        }
        val (run,harness)=phone.harness("off",false)
        harness.confirm(run)
        assertEquals("两边购物车已核对",harness.execute())
        assertEquals(listOf("selection","rank","page_identity","panel","cart_match"),phone.calls)
        assertEquals(1,phone.actions.count { it==ReadAction.SUBMIT })
        assertEquals(1,phone.actions.count { it==ReadAction.DETAIL })
        assertEquals(1,phone.actions.count { it==ReadAction.PANEL })
        assertEquals(0,phone.adds+phone.checks)
        assertEquals(0,phone.mixedFrames)
    }

    @Test fun jdPopupInterruptsResultsAndKeepsSkuOpenThroughIdentityAndSpecs() = runBlocking {
        val phone=Replay(Store.TB,Store.JD).apply {
            planner=true; present=true; marked=true; identityEnabled=true; popups=true
        }
        val (run,harness)=phone.harness("off",false)
        harness.confirm(run)
        assertEquals("两边购物车已核对",harness.execute())
        assertTrue(run.popupPlan)
        assertEquals(listOf("selection","popup","rank","popup","page_identity","panel","cart_match"),phone.calls)
        for (op in listOf(ReadAction.SUBMIT,ReadAction.DISMISS_AD,ReadAction.DETAIL,ReadAction.PANEL,ReadAction.CART))
            assertEquals(op.name,1,phone.actions.count { it==op })
        assertEquals(0,phone.adds+phone.checks)
    }

    private class Replay(val orig: Store, val dest: Store, val empty: Boolean = false) : ComparePort {
        var scene = "source"
        var searchLaunches=0
        var links=0
        var onLink:(()->Boolean)?=null
        var onHome:(()->Unit)?=null
        var beforeLanding:(()->Unit)?=null
        override suspend fun launchSearchLink(store:Store,url:String):Boolean {
            assertEquals(dest,store)
            assertEquals(SearchLink.url(dest,"X201"),url)
            links++
            return requireNotNull(onLink).invoke()
        }
        override suspend fun next(store:Store):ComparePage {
            if (links>0) {
                val first=beforeLanding
                beforeLanding=null
                first?.invoke()
            }
            return page(store)
        }
        var launchLanding="home"
        var otherTabFrames=0
        var rejectEntry=false
        var rejectedEntries=0
        var plannerHistory:JSONArray?=null
        var pauseAfterRejection=false
        override suspend fun openSearch(site:Store,page:ComparePage,entry:JSONObject,q:String,accepted:()->Unit):Boolean {
            if (rejectEntry) {
                rejectEntry=false
                rejectedEntries++
                return false
            }
            return super<ComparePort>.openSearch(site,page,entry,q,accepted)
        }
        val headers=mutableListOf<Boolean>()
        var pauseAfterSubmit=false
        var unavailableHeaders=0
        override suspend fun submitSearch(site:Store,page:ComparePage,op:ReadAction,q:String,accepted:()->Unit):Boolean {
            val sent=super<ComparePort>.submitSearch(site,page,op,q,accepted)
            if (sent && pauseAfterSubmit) {
                pauseAfterSubmit=false
                throw CompareHold("滚动","scroll")
            }
            return sent
        }
        override suspend fun searchHeader(site:Store,p:ComparePage,results:Boolean,q:String):ByteArray? {
            assertEquals(if (results) "list" else "search",scene)
            assertEquals("X201",q)
            headers+=results
            return if (headers.size<=unavailableHeaders) null else byteArrayOf(1)
        }
        var unsentTypes=0
        var echo=true
        var focused=true
        val observations=mutableListOf<Boolean>()
        override suspend fun searchFrame(store:Store, immediate:Boolean):ComparePage {
            observations+=immediate
            if (otherTabFrames>0) {
                otherTabFrames--
                return screen(store,++frame,node("首页",20,1820,150,100,true),
                    node("购物车",570,1820,160,100,true),node("我的",800,1820,160,100,true).put("selected",true))
                    .also { assertNotNull(it.find(ReadAction.HOME)) }
            }
            if (pauseAfterRejection && rejectedEntries>0 && !rejectEntry) {
                pauseAfterRejection=false
                throw CompareHold("滚动","scroll")
            }
            return page(store)
        }
        override suspend fun launchSearchHome(store:Store) {
            assertEquals(dest,store)
            searchLaunches++
            scene=launchLanding
            onHome?.invoke()
        }
        var standard = false
        var replay = false
        var planner = false
        var toolbarDelay=0
        var pendingToolbar=0
        var buttonAt=0L
        var ime=false
        var stuck=false
        var unstableFrames=0
        var mixedFrames=0
        var transientResult=false
        var identityEnabled=false
        var popups=false
        var retry=false
        val sourceImages=mutableListOf<String>()
        var unknown=false
        var missingPrice=false
        var quoteMiss=false
        var header=""
        var present = false
        var marked = false
        var checkoutCount = 2
        var loseReply = false
        var near = false
        var incomplete = false
        var adds = 0
        var checks = 0
        var qty = 1
        var color = false
        var size = false
        val journal = mutableSetOf<String>()
        val permissions = mutableListOf<String>()
        fun harness(add:String="same", check:Boolean=true):Pair<CompareRun,CompareHarness> {
            replay=true
            scene="sourceCart"
            val run=CompareRun(orig,dest,CompareClock { 0 },emptyList(),0,true)
            run.replay=CartReplay(add,check,object: ReplayJournal {
                override fun previouslyAdded(run:CompareRun)=priorAdd
                override fun store(operation:String,site:Store,kind:String)=journal.add(operation)
                override fun clear(operation:String) { assertTrue(journal.remove(operation)) }
            })
            return run to CompareHarness(run,this,{n,p -> request(n,p)},{},{})
        }
        var cartVision=false
        var picker=false
        var skuVision=false
        var anonymousSheet=false
        var scrolled=false
        var outOfStock=false
        var obsoleteInspect=false
        var unclearEntry=false
        var firstUnavailable=false
        var otherUnavailable=false
        var confirmedStyle=false
        var stockMismatch=false
        var rechecks=0
        var negotiate=false
        var visualClicks=0
        var resetPicker=false
        var detailPicker=false
        var ordinary=false
        var directOnTap=0
        var missLanding=false
        var interruptLanding=false
        var refreshFirst=false
        val observedAttempts=mutableListOf<Int>()
        var visualPicker=false
        var changePrompt=false
        var needScroll=false
        var seekCount=0
        var inventoryReads=0
        var cartFlow=false
        var scan=false
        var visionOnly=false
        var interruptFirstRead=false
        val actualChoices=listOf("曜石黑","欧码 42")
        var numberedGroup=false
        var auditChange=""
        var longShoe=false
        var middle=false
        var visiblePicks=emptyList<String>()
        var reobserveViews=0
        var refusals=0
        var sentPicks=0
        val pickerSteps=mutableListOf<String>()
        var ocrAdd=false
        var ocrTaps=0
        val scans=mutableListOf<Pair<Int,Boolean>>()
        var refuseSwipe=false
        var rejectInitialSwipe=false
        var changeAfterReject=false
        var finalCheck=false
        var pauseScan=false
        var unreadableRows=false
        var existingSku=false
        var priorAdd=false
        var sourceMissing=0
        var missingInPicker=false
        var specGap=""
        var movingStock=false
        var stockFrames=0
        val order=mutableListOf<String>()
        var brokenPanel=false
        var linkedSizes=false
        var sceneRetry=false
        val pickerReceipts=mutableListOf<String>()
        var inlineSpecs = false
        var inlineOnly = false
        var hideCart = false
        var partialPanel = false
        var missing = false
        var different = false
        var skip = false
        val opened = mutableListOf<Store>()
        var frame = 0L
        var sorted = false
        val actions = mutableListOf<ReadAction>()
        val calls = mutableListOf<String>()
        var text = ""
        val entryReads=mutableListOf<Store>()
        override suspend fun cartEntry(site:Store):ComparePage {
            entryReads+=site
            return page(site)
        }

        override fun page(store: Store): ComparePage {
            frame++
            return when (scene) {
                "verification" -> screen(store,frame,node("安全验证",120,420))
                "sheet" -> if (anonymousSheet) screen(store,frame,node("2",470,440,50,54,true))
                    else screen(store,frame,node("X201运动鞋",60,330),node("跑鞋旗舰店",100,412),
                    node("颜色",45,504),node("曜石黑",120,600,270,80,true).put("selected",color),
                    node("尺码",45,780),node(if (linkedSizes && color) "欧码42" else "EU42",120,870,200,70,true).put("selected",size),
                    node("数量",45,1430),node("−",600,1430,80,60,true),node(qty.toString(),700,1430,60,60),
                    node("+",785,1430,80,60,true),node(if (picker) "确定" else "加入购物车",120,1760,740,120,true)).let { sheet ->
                        if (!popups || store!=dest) sheet else {
                            val targets=sheet.state.getJSONArray("targets")
                            for (index in 0 until targets.length()) targets.getJSONObject(index).put("parentRef","dialog")
                            targets.put(node("",0,300,1000,1700).put("className","SkuDialog").put("ref","dialog"))
                            ComparePage(sheet.state,frame)
                        }
                    }
                "item" -> if (ordinary || visualPicker || needScroll && seekCount==0) {
                    screen(store,frame,node("X201运动鞋",60,330),node("跑鞋旗舰店",100,412),
                        node(if (ordinary) "下单立减" else "",70,510),
                        node(if (ordinary) "倒计时 $frame" else "",70,615),
                        node(if (refreshFirst && observedAttempts.isNotEmpty()) "新标签" else "",60,690),
                        node("",0,110,1000,1540).put("verticalScroll",true).put("scrollForward",true),
                        node("加入购物车",240,1750,340,80,!ocrAdd),node("购物车",60,1750,120,80,true),
                        node("立即购买",600,1750,370,80,true))
                } else if (inlineOnly) {
                    screen(store,frame,node("X201运动鞋",60,330),node("跑鞋旗舰店",100,412),
                        node("颜色",45,504),node("曜石黑",120,600,270,80,true),
                        node("尺码",45,780),node("EU42",120,870,200,70,true),
                        node("加入购物车",240,1750,340,80,true).put("skuPopup",picker && !skuVision)
                            .put("skuChoice",picker && skuVision),
                        node(if (hideCart) "" else "购物车",60,1750,120,80,true))
                } else if (pendingToolbar>0) {
                    pendingToolbar--
                    screen(store,frame,node("X201运动鞋",60,330),node("加入购物车",240,1750,340,80,true))
                } else screen(store,frame,node("X201运动鞋",60,330),node("跑鞋旗舰店",100,412),
                    node("选规格",120,650,780,90,true),node("加入购物车",240,1750,340,80,true),
                    node("购物车",60,1750,120,80,true),
                    node(if (inlineSpecs) "尺码" else "",48,610))
                "source","detail" -> screen(store,frame,node("X201运动鞋黑色42码",50,400),
                    node("加入购物车",240,1750,340,80,true),node("购物车",60,1750,120,80,true))
                "sourceCart" -> sampleCart(store,frame,sku="黑色 42")
                "targetCart" -> sampleCart(store,frame,"1158")
                "home" -> screen(store,frame,node("搜索栏",90,90,750,86,true),
                    node("首页",20,1820,150,100,true).put("selected",true),
                    node("购物车",570,1820,160,100,true),node("我的",800,1820,160,100,true))
                "ad" -> screen(store,frame,node("",50,300,900,1050).put("className","Dialog"),
                    node("关闭广告",780,350,60,60,true).put("parentRef","n0"))
                "search" -> screen(store,frame,node("搜索",800,105,120,60,frame>=buttonAt),
                    node(text,100,105,650,60).put("editable",true).put("focused",focused).put("value",text).put("imeEnter",ime))
                "list" -> {
                    if (empty) return screen(store,frame,node("无搜索结果",120,450))
                    val rows = mutableListOf(node("综合",32,182))
                    if (mixedFrames>0) {
                        mixedFrames--
                        rows+=node("店内活动",80,260)
                    }
                    if (header.isNotEmpty()) rows+=node("搜索栏内容 "+header,100,90,600)
                    val order = if (sorted) listOf(2,1) else listOf(1,2)
                    for ((i,num) in order.withIndex()) {
                        val top = 320+i*525
                        val ref = "n"+rows.size
                        rows += node("",20,top,900,480,true)
                        rows += node("跑鞋品牌X201款",100,top+130,500).put("parentRef",ref)
                        rows += node("￥599",150,top+225).put("parentRef",ref)
                        rows += node(if (num==1) "跑鞋旗舰店" else "星空专卖店",120,top+310,340).put("parentRef",ref)
                    }
                    screen(store,frame,*rows.toTypedArray())
                }
                else -> error("invalid state")
            }
        }
        override suspend fun waitPage(store: Store, ready: (ComparePage) -> Boolean) =
            page(store).also {
                if (interruptLanding && scene=="targetCart" && pickerReceipts.isNotEmpty()) {
                    interruptLanding=false
                    throw CompareHold("paused")
                }
                if (missLanding && scene=="item" && pickerReceipts.isNotEmpty() && !ready(it))
                    throw CompareHold("timeout","wait_timeout")
                assertTrue(scene,ready(it))
            }
        override suspend fun launch(store: Store) {
            assertEquals(dest,store)
            scene=if (standard) "targetCart" else "search"
        }
        override suspend fun back(site: Store) {
            assertEquals(dest,site)
            if (scene=="sheet" && resetPicker) { scrolled=false; size=false }
            if (scene=="sheet") pendingToolbar=toolbarDelay
            scene=when (scene) {
                "targetCart","sheet" -> "item"
                "item" -> "list"
                else -> error("unexpected back")
            }
        }
        override suspend fun inventory(site: Store,target: CartTarget): Inventory {
            assertEquals(dest,site)
            assertEquals("targetCart",scene)
            inventoryReads++
            order+="inventory"
            if (unreadableRows) throw CompareHold("unreadable",site.code+"_inventory_unreadable")
            val box=Box(50,85,410,154)
            val row=SkuRow("X201跑鞋","曜石黑 EU42","跑鞋旗舰店",if (marked) checkoutCount else 0,box,box,null)
            return Inventory(if (present) CartMark(row,box,marked) else null,if(marked) checkoutCount else 0,!present && !incomplete)
        }
        override suspend fun targetScene(site:Store):CartScene {
            val p=sampleCart(site,123,count=0,selected=false)
            return CartScene.prepare(site,p.window,p.width,p.height,p.cells,true,{ null },{ byteArrayOf(3) })
        }
        override suspend fun bindTarget(site:Store,target:CartTarget,focus:CartRowFocus):Inventory? {
            val p=sampleCart(site,124,count=if (marked) 2 else 0,qty=9,selected=marked)
            return focus.bind(p.width,p.height,p.cells,target)
        }
        override suspend fun addOne(site: Store,target: CartTarget,sheet: ReplaySheet): Boolean {
            assertEquals(dest,site)
            assertEquals("add",permissions.last())
            assertEquals(1,journal.size)
            assertEquals(2,qty)
            assertTrue(color && size)
            assertEquals(picker,sheet.fromPicker)
            if (anonymousSheet) {
                val visual=requireNotNull(sheet.visual)
                val latest=requireNotNull(readPicker(site,page(site)))
                if (visionOnly) {
                    assertEquals(actualChoices,sheet.selected)
                    assertNotNull(visual.boundSubmit(latest,sheet.qty))
                } else assertTrue(visual.sameButton(latest,sheet.qty))
                assertEquals("加入购物车",visual.footer?.label)
            } else assertEquals(sheet,page(site).binding(target,sheet.options,sheet.proof,sheet.fromPicker))
            adds++
            order+="add"
            present=true
            scene="item"
            if (loseReply) throw CompareHold("lost")
            return true
        }
        override suspend fun checkOne(site: Store,target: CartTarget,mark: CartMark): Boolean {
            assertEquals(dest,site)
            assertEquals("check",permissions.last())
            assertEquals(1,journal.size)
            assertFalse(mark.checked)
            marked=true
            checks++
            return true
        }
        override suspend fun act(site: Store, old: ComparePage, op: ReadAction, n: JSONObject?, q: String): Boolean {
            actions += op
            when (op) {
                ReadAction.DISMISS_AD -> {
                    assertEquals("关闭广告",old.label(n!!))
                    if (!stuck) scene=if (popups) "list" else "search"
                }
                ReadAction.CART -> { assertEquals("购物车",n?.optString("text")); scene=if (site==orig) "sourceCart" else "targetCart" }
                ReadAction.SEARCH -> {
                    assertEquals("home",scene)
                    assertEquals("搜索栏",n?.optString("text"))
                    scene="search"
                }
                ReadAction.TYPE -> {
                    assertEquals(dest,site)
                    if (unsentTypes>0) { unsentTypes--; return false }
                    if (echo) text=q
                }
                ReadAction.SUBMIT,ReadAction.IME -> { assertEquals(text,q); if (!stuck) scene=if (popups) "ad" else "list" }
                ReadAction.DETAIL -> {
                    val first=actions.count { it==ReadAction.DETAIL }==1
                    assertEquals(if (firstUnavailable && first) 320 else 845,n!!.box().top)
                    if (firstUnavailable) {
                        outOfStock=first
                        size=first
                        scrolled=first
                    }
                    scene=if (replay) "item" else "detail"
                }
                ReadAction.PANEL -> {
                    assertEquals(if (picker) "加入购物车" else "选规格",old.label(n!!))
                    if (picker) {
                        assertSame(n,SkuEntry.picker(old))
                        assertTrue(permissions.isEmpty())
                        pickerReceipts+=scene
                    }
                    if (directOnTap==pickerReceipts.size && picker) {
                        present=true
                        scene="targetCart"
                    } else if (!missLanding) scene="sheet"
                }
                ReadAction.OPTION -> when (old.label(n!!)) {
                    "曜石黑" -> color=true
                    "EU42" -> size=true
                    "欧码42" -> size=true
                    else -> error("wrong control")
                }
                ReadAction.MORE -> { assertEquals("+",old.label(n!!));qty++ }
                ReadAction.FORWARD -> {
                    if (!needScroll || scene!="item") return false
                    assertTrue(permissions.isEmpty())
                    assertTrue(SkuEntry.canSeek(old))
                    assertSame(n,old.scrollNode(true))
                    assertEquals(1,++seekCount)
                }
                else -> error("not permitted: "+op.name)
            }
            return true
        }
        override suspend fun cartScene(site:Store,entry:ComparePage):CartScene {
            assertTrue(cartVision && entry.isCartSurface())
            return CartScene.prepare(site,entry.window,1000,2000,entry.cells,
                { if (it.rect.top==452) Box(611,470,626,478) else null },{ byteArrayOf(9) })
        }
        override suspend fun cartEvidence(site: Store,progress: (String)->Unit,entry:ComparePage?):CartEvidence {
            if (!cartVision) {
                assertEquals(site.pkg,requireNotNull(entry).pkg)
                assertTrue(entry.isCartSurface())
            }
            assertEquals(if (site==orig)"sourceCart" else "targetCart",scene)
            opened+=site
            val sku=if (site==orig)"黑色 42" else "曜石黑 EU42"
            val box=Box(50,85,410,154)
            val row=SkuRow("X201跑鞋",sku,"跑鞋旗舰店",2,box,box,null)
            return CartEvidence(row,byteArrayOf(2),byteArrayOf(3),listOf(sku),listOf("尺码","颜色"),
                panelPhotos=if (scan) listOf(byteArrayOf(3),byteArrayOf(4)) else emptyList())
        }
        override suspend fun cartTotal(site:Store,row:SkuRow): Long? {
            if (missingPrice && site==orig) return null
            assertEquals(site,opened.last())
            if (quoteMiss) { quoteMiss=false; throw CompareHold("未看到勾选","check_missing") }
            return if(site==orig)119800L else 115800L
        }
        override suspend fun product(site: Store,p: ComparePage) = ProductRead(byteArrayOf(5),listOf("X201","黑色42"))
        override suspend fun readPicker(site:Store,p:ComparePage):PickerFrame? {
            if (scene!="sheet" || !anonymousSheet) return null
            if (visionOnly) {
                if (interruptFirstRead) {
                    interruptFirstRead=false
                    throw CompareHold("interrupted","test_pause")
                }
                // No native variant controls or detectable highlights. A stock
                // notice for an unrelated variant must not veto the visual audit.
                val changed="preadd" in calls
                val count=if (changed && auditChange=="count") 1 else qty
                val button=if (changed && auditChange=="checkout") "去结算" else "加入购物车"
                val lines=listOf(Cell(button,Box(326,1780,671,1840)),Cell("数量：$count",Box(500,413,650,479)),
                    Cell("该规格无货",Box(220,1560,410,1620)))
                val view=pickerSteps.size+if (changed && auditChange=="pixels") 1 else 0
                return VisualPicker.visionFrame(p,lines,byteArrayOf((50+view).toByte())) { x,y ->
                    if ((x/15+y/21+view)%2==0) 0x333333 else 0xeeeeee
                }.also { assertTrue(it.options.isEmpty()); assertTrue(it.highlights.isEmpty()); assertNull(it.jd) }
            }
            val lines=mutableListOf(Cell("编号："+if (size) "10227198014789" else "10227198014786",Box(250,320,710,374)),
                Cell("颜色（21）",Box(44,550,219,610)),Cell("曜石黑",Box(90,660,210,705)),
                Cell("加入购物车",Box(326,1780,671,1840)))
            if (visiblePicks.isNotEmpty()) {
                lines[2]=Cell("IM4136-603",Box(90,660,350,705),selected=sentPicks==0)
                if (scans.isEmpty()) lines+=Cell("IM4136-001",Box(90,610,350,651))
                lines+=Cell("IM4136-405",Box(550,660,810,705))
                lines+=Cell("尺码",Box(40,800,141,845))
                lines+=Cell("EU42",Box(90,912,226,970))
                return VisualPicker.frame(p,lines,byteArrayOf(6),true) { _,_->0 }
            }
            if (auditChange.isNotEmpty()) {
                val waiting="preadd" !in calls
                val tip=if (waiting) "破损包退换" else "7天无理由退货"
                lines+=Cell(tip,Box(75,1080,396,1140))
                val count=if (!waiting && auditChange=="count") 1 else qty
                lines+=Cell("数量：$count",Box(500,413,650,479))
                if (!waiting && auditChange=="sku") lines[0]=lines[0].copy(text="编号：10227198014999")
            }
            if (scrolled) lines+=listOf(Cell("尺码",Box(40,800,141,845)),Cell("EU42",Box(90,912,226,970)))
            if (longShoe) {
                if (changeAfterReject && pickerSteps.isNotEmpty())
                    lines[0]=lines[0].copy(text="编号：10227198014999")
                lines+=Cell("数量 2",Box(500,413,650,479))
                lines[2]=lines[2].copy(text="AB1234-300黑色",selected=true)
                if (!scrolled) {
                    lines[1]=Cell("更多系列",Box(55,542,238,600))
                    lines[2]=Cell("运动系列",Box(50,635,318,695),selected=true)
                    lines+=Cell("颜色（23）",Box(50,810,262,870))
                } else if (middle) {
                    lines[1]=lines[1].copy(text="颜色（23）")
                    lines.removeAll { it.label=="尺码" || it.label=="EU42" }
                } else lines.removeAt(1)
            }
            if (numberedGroup) {
                lines[1]=lines[1].copy(text="规格（2）")
                if (scrolled) lines+=Cell("优选服务",Box(50,1200,280,1280))
            }
            if (otherUnavailable) lines+=Cell("无货",Box(711,912,812,970))
            if (size && outOfStock) {
                if (movingStock) {
                    when (++stockFrames) {
                        1 -> lines+=Cell("浅灰",Box(300,660,420,705))
                        2 -> throw CompareHold("切换中","window_switch")
                    }
                } else lines+=Cell("该商品在该地区无货",Box(120,458,815,508))
            }
            return VisualPicker.frame(p,lines,byteArrayOf(6),longShoe) { _,y -> if (size && y>900) 0xff0000 else 0 }
        }
        override suspend fun movePicker(site:Store,move:PickerMove):Boolean {
            assertTrue(anonymousSheet && scene=="sheet" && permissions.isEmpty())
            if (visionOnly) {
                val touch=move.touch
                if (touch!=null) {
                    assertNotNull(touch.point(move.before,requireNotNull(readPicker(site,page(site)))))
                    assertEquals("欧码 42",touch.target)
                    size=true
                } else {
                    assertTrue(move.visualMotion && move.motion?.forward==true)
                    scrolled=true
                }
                pickerSteps+=touch?.target ?: "scroll"
                move.dispatched=true
                return true
            }
            if (visiblePicks.isNotEmpty()) {
                pickerSteps+=move.label ?: "scroll"
                if (refusals>0) { refusals--; return false }
                if (++sentPicks==visiblePicks.size) throw CompareHold("interrupted","test_pause")
                return true
            }
            if (longShoe) {
                pickerSteps+=move.label ?: if (move.motion?.forward==true) "next" else "back"
                if (rejectInitialSwipe && pickerSteps.size==1) return false
                middle=!rejectInitialSwipe && pickerSteps.size==1
                if (middle) {
                    scrolled=true
                    throw CompareHold("interrupted","test_pause")
                }
            }
            when (move.label) {
                null -> {
                    if (scan && refuseSwipe) return false
                    scrolled=move.motion?.forward ?: true
                }
                "EU42" -> { assertTrue(scrolled); visualClicks++; size=true }
                else -> error("wrong visual option")
            }
            return true
        }
        override suspend fun entryProduct(site:Store,p:ComparePage):ProductRead {
            assertTrue(skuVision)
            assertNotNull(CompareImages.toolbarBox(p,p.cells,CompareMask(Box(0,0,p.width,p.height),emptyList())))
            val prompt=if (!visualPicker) null else SkuEntry.visualPrompt(p,listOf(
                Cell("加入购物车",Box(260,1760,540,1820)),
                Cell(if (changePrompt && inventoryReads>0) "请选择颜色" else "请选择尺码",Box(70,900,450,970))))
            val label=if (ocrAdd) SkuEntry.toolbarAdd(p,listOf(Cell("加入购物车",Box(260,1760,540,1820)))) else null
            return product(site,p).copy(toolbar=byteArrayOf(6),prompt=prompt,addLabel=label)
        }
        override suspend fun tapDetailAdd(site:Store,old:ComparePage,label:Cell,accepted:()->Unit):Boolean {
            assertTrue(ocrAdd && old.detail && permissions.isEmpty())
            assertEquals("加入购物车",label.label)
            assertEquals(1,++ocrTaps)
            pickerReceipts+=scene
            accepted()
            scene="sheet"
            return true
        }
        override suspend fun cards(site: Store,p: ComparePage,cards: List<Listing>):List<Candidate> {
            if (unstableFrames>0) {
                unstableFrames--
                if (transientResult) mixedFrames=2
                throw CompareHold("moving","result_moving")
            }
            return cards.map { Candidate(it,byteArrayOf(1)) }
        }
        override suspend fun readCart(site: Store,p: ComparePage,target: CartTarget) =
            CartReader.read(p.frame,site,target,p.cells,p.width,p.height)
        override fun encode(bytes: ByteArray) = if (visionOnly && bytes.singleOrNull()?.toInt() in 50..59) "frame"+bytes.single() else "reference"
        override fun pair(images: List<ByteArray>,first: Int) = "pair"
        fun request(name:String,payload:JSONObject):JSONObject {
            if (name=="start_compare" && standard) assertEquals("cartSku",payload.getString("mode"))
            if (name=="start_compare" && replay) assertEquals("cartReplay",payload.getString("mode"))
            if (planner && name=="start_compare") return JSONObject().put("ok",true)
                .put("toolPlan",1).put("platformPlan",1).put("platformCalls",0)
                .put("searchLink",if (onLink!=null) 1 else 0)
                .put("identityPlan",if (identityEnabled) 1 else 0)
                .put("cartVision",if (cartVision) 1 else 0)
                .put("skuVision",if (skuVision) 1 else 0)
                .put("detailPicker",if (detailPicker) 1 else 0)
                .put("visualPicker",if (anonymousSheet || cartFlow) 1 else 0)
                .put("panelScan",if (scan) payload.getInt("panelScan") else 0)
                .put("imageMatch",if (visionOnly || visiblePicks.isNotEmpty() || specGap.isNotEmpty()) payload.getInt("imageMatch") else 0)
                .put("visionPicker",if (visionOnly) payload.getInt("visionPicker") else 0)
                .put("pickerGroups",if (numberedGroup || longShoe) 1 else 0)
                .put("calls",0).put("pickerReadBudget",if (scan) 18 else if (negotiate) 4 else 0).put("pickerReads",0)
                .put("cartFlow",if (cartFlow) payload.getInt("cartFlow") else 0)
                .put("popupPlan",if (popups) 1 else 0)
            if (name!="compare_vision") {
                if (payload.optString("action")=="prepare") {
                    assertTrue(journal.contains(payload.getString("operation")))
                    permissions+=payload.getString("kind")
                }
                return JSONObject().put("ok",true).put("operation",payload.optString("operation"))
            }
            val stage = payload.getString("stage")
            calls += stage
            order+=stage
            if (popups && stage=="popup") {
                val o=payload.getJSONObject("context")
                val sku=scene=="sheet"
                assertEquals(sku,o.getInt("candidate")>0)
                assertEquals(0,payload.getJSONArray("crops").length())
                val tool=if (sku) "READ_SKU" else "DISMISS_AD"
                assertTrue(o.getJSONArray("tools").toString().contains(tool))
                if (sku) assertFalse(o.getJSONArray("tools").toString().contains("DISMISS_AD"))
                return JSONObject().put("protocol",2).put("ok",true).put("task",payload.getString("task"))
                    .put("revision",payload.getInt("revision")).put("calls",calls.size)
                    .put("platformCalls",calls.count { it=="popup" })
                    .put("assessment",if (sku) "VERIFY" else "RECOVER").put("plan",JSONArray(listOf(tool)))
            }
            if (planner && stage=="platform") {
                plannerHistory=payload.getJSONObject("context").getJSONArray("history")
                if (scene in setOf("search","list")) {
                    val ctx=payload.getJSONObject("context")
                    val isList=scene=="list"
                    assertEquals(if (isList) "RESULTS" else "EDITOR",ctx.getString("surface"))
                    assertTrue("SEARCH_HEADER" in ctx.getJSONArray("facts").toString())
                    assertEquals(1,payload.getJSONArray("crops").length())
                    assertEquals("reference",payload.getJSONArray("crops").getString(0))
                    return JSONObject().put("protocol",2).put("ok",true).put("task",payload.getString("task"))
                        .put("revision",payload.getInt("revision")).put("calls",calls.size)
                        .put("platformCalls",calls.count { it=="platform" }).put("assessment","VERIFY")
                        .put("plan",JSONArray(listOf(if (isList) "READ_RESULTS" else "TYPE")))
                }
                assertEquals("home",scene)
                assertEquals("HOME",payload.getJSONObject("context").getString("surface"))
                assertEquals(0,payload.getJSONArray("crops").length())
                return JSONObject().put("protocol",2).put("ok",true).put("task",payload.getString("task"))
                    .put("revision",payload.getInt("revision")).put("calls",calls.size).put("platformCalls",1)
                    .put("assessment","SEARCH").put("plan",JSONArray(listOf("OPEN_SEARCH","TYPE","SUBMIT","READ_RESULTS")))
            }
            if (auditChange=="retry" && stage=="preadd" && calls.count { it=="preadd" }==1)
                return JSONObject().put("ok",true).put("calls",calls.size).put("retryPreadd",true)
            if (pauseScan && stage=="preadd") {
                pauseScan=false
                throw CompareHold("interrupted","test_pause")
            }
            if (scan && stage in setOf("panel","preadd","selection","cart_match")) {
                val n=payload.getJSONObject("context").getInt("panelPages")
                if (visionOnly && stage in setOf("panel","preadd")) {
                    assertEquals(1,n)
                    val ctx=payload.getJSONObject("context")
                    val controls=if (stage=="panel") ctx.getJSONArray("controls") else ctx.getJSONArray("selected")
                    assertEquals(actualChoices.size,controls.length())
                    actualChoices.forEachIndexed { i,word ->
                        if (stage=="panel") {
                            val control=controls.getJSONObject(i)
                            assertTrue(control.getBoolean("selected"))
                            assertEquals(i+1,control.getInt("id"))
                            assertEquals(word,control.getString("label"))
                        } else assertEquals(word,controls.getString(i))
                    }
                    assertEquals("frame52",payload.getJSONArray("crops").getString(1))
                } else assertEquals(2,n)
                assertEquals(n+if (stage=="cart_match") 2 else 1,payload.getJSONArray("crops").length())
                if (stage=="panel" || stage=="preadd") assertTrue(finalCheck)
            }
            if (replay && stage=="selection") {
                if (planner) assertFalse(payload.getBoolean("allowRead"))
                assertFalse(payload.getJSONObject("context").has("detailTitles"))
                val crops=payload.getJSONArray("crops")
                assertEquals(if (scan) 3 else 2,crops.length())
                sourceImages+=crops.toString()
                if (sourceMissing>0) {
                    sourceMissing--
                    return JSONObject().put("retrySelection",true).put("calls",calls.size)
                        .put("issue","missing_spec").put("missingSpec","尺码")
                }
                if (retry && calls.size==1) return JSONObject().put("retrySelection",true).put("calls",1).put("issue","model_unknown")
            }
            if (standard) {
                val data=payload.getJSONObject("context")
                assertEquals("cartSku",data.getString("mode"))
                assertEquals(2,data.getInt("qty"))
                assertEquals(if(stage=="selection") 2 else 3,payload.getJSONArray("crops").length())
                if (stage=="cart_match") {
                    assertEquals(listOf("黑色","42"),data.getJSONObject("source").specs())
                    assertEquals("曜石黑 EU42",data.getString("rowSpec"))
                }
            }
            fun product()=JSONObject().put("shop","跑鞋旗舰店").put("item","X201")
            if (linkedSizes && color && stage=="panel") assertTrue(payload.getJSONObject("context").getBoolean("optionsChanged"))
            if (brokenPanel && stage=="panel" && calls.count { it=="panel" }==1)
                return JSONObject().put("calls",calls.size).put("retryPanel",true).put("field","optionIds")
            val value = when (stage) {
                "cart_row" -> {
                    val cells=payload.getJSONObject("context").getJSONArray("cells").objects()
                    fun id(test:(JSONObject)->Boolean)=cells.single(test).getInt("id")
                    JSONObject().put("action","FOUND").put("mark",id { it.getString("kind")=="unchecked" })
                        .put("shop",id { it.getString("text").contains("旗舰店") })
                        .put("title",id { it.getString("text").contains("X201") })
                        .put("spec",id { it.getString("text").contains("EU42") })
                }
                "cart_locate" -> {
                    assertEquals(1,payload.getInt("cartVision"))
                    assertEquals(1,payload.getJSONArray("crops").length())
                    val cells=payload.getJSONObject("context").getJSONArray("cells").objects()
                    fun id(test:(JSONObject)->Boolean)=cells.single(test).getInt("id")
                    if (sceneRetry && calls.size==1) JSONObject().put("action","REOBSERVE")
                    else JSONObject().put("action","OPEN_SPEC")
                        .put("mark",id { it.getString("kind")=="checked" })
                        .put("title",id { it.getString("text").contains("X201") })
                        .put("spec",id { it.getString("kind")=="arrow" })
                }
                "sku_view" -> if (visionOnly) {
                    val ctx=payload.getJSONObject("context")
                    assertEquals(1,ctx.getInt("visionPicker"))
                    assertEquals(0,ctx.getJSONArray("options").length())
                    assertEquals(if (size) "欧码 42" else "",ctx.getString("previousTap"))
                    val action=if (!scrolled) "SCROLL" else if (!size) "PICK" else "READY"
                    finalCheck=action=="READY"
                    JSONObject().put("action",action).put("confirmed",true)
                        .put("target",if (action=="PICK") "欧码 42" else "")
                        .put("box",JSONArray(if (action=="PICK") listOf(140,400,360,470) else listOf(0,0,0,0)))
                        .put("selected",if (finalCheck) JSONArray(actualChoices) else JSONArray())
                } else {
                    if (scan) {
                        val ctx=payload.getJSONObject("context")
                        val pages=ctx.getInt("panelPages")
                        finalCheck=ctx.getBoolean("atBottom")
                        scans+=pages to finalCheck
                        val reference=visiblePicks.isNotEmpty() || specGap.isNotBlank()
                        assertEquals(pages+(if (reference) 1 else 0),payload.getJSONArray("crops").length())
                        if (reference) assertEquals("reference",payload.getJSONArray("crops").getString(0))
                    } else assertEquals(1,payload.getJSONArray("crops").length())
                    assertFalse(payload.has("toolPlan"))
                    if (payload.getJSONObject("context").optBoolean("stockConflict")) rechecks++
                    val action=when {
                        middle -> "SCROLL"
                        scan && !scrolled -> "READY" // First screen is a false positive.
                        !scrolled -> "SCROLL"
                        stockMismatch -> "READY"
                        !size -> "PICK"
                        outOfStock -> "OUT"
                        else -> "READY"
                    }
                    if (scans.size in 1..reobserveViews) JSONObject().put("action","REOBSERVE")
                    else if (visiblePicks.isNotEmpty()) {
                        val options=payload.getJSONObject("context").getJSONArray("options")
                        val pick=visiblePicks.getOrNull(sentPicks) ?: visiblePicks.last()
                        val index=(0 until options.length()).single { options.getString(it)==pick }
                        JSONObject().put("action","PICK").put("option",index+1)
                    } else if (numberedGroup && scrolled) {
                        assertEquals(2,payload.getJSONObject("context").getInt("groupCount"))
                        assertFalse(finalCheck)
                        finalCheck=true
                        JSONObject().put("action","READY").put("option",2).put("groupVerified",true)
                    } else if (missingInPicker) JSONObject().put("action","MISSING").put("missingSpec","尺码")
                    else JSONObject().put("action",action).put("option",if (action=="PICK") 2 else 0)
                }
                "sku_entry" -> {
                    val ctx=payload.getJSONObject("context")
                    assertEquals(if (skuVision) 3 else 2,payload.getJSONArray("crops").length())
                    if (skuVision) {
                        assertTrue(ctx.getBoolean("toolbar"))
                        assertEquals(seekCount>0,ctx.getBoolean("sought"))
                        val entry=when {
                            ordinary -> "plain"
                            visualPicker -> "visual"
                            picker && (!needScroll || seekCount>0) -> "choice"
                            else -> "plain"
                        }
                        assertEquals(entry,ctx.getString("entry"))
                        if (visualPicker) assertTrue(ctx.getJSONArray("visible").toString().contains("请选择尺码"))
                    } else assertFalse(ctx.has("entry"))
                    if (detailPicker) {
                        assertTrue(ctx.getBoolean("detailPicker"))
                        observedAttempts+=ctx.getInt("attempt")
                    }
                    if (scan) assertEquals(listOf("OPEN_ADD_PICKER","REOBSERVE","SKIP"),
                        (0 until ctx.getJSONArray("choices").length()).map { ctx.getJSONArray("choices").getString(it) })
                    val action=if (!scan && needScroll && seekCount==0) "FIND_SPEC" else if (picker) "OPEN_ADD_PICKER" else "OPEN_SPEC"
                    assertTrue(payload.getJSONObject("context").getJSONArray("choices").toString().contains(action))
                    if (unclearEntry) return JSONObject().put("calls",calls.size)
                        .put("result",JSONObject().put("action","SKIP").put("verdict","UNKNOWN"))
                    if (obsoleteInspect) assertFalse(ctx.getJSONArray("choices").toString().contains("INSPECT"))
                    JSONObject().put("action",if (obsoleteInspect) "INSPECT" else action).put("verdict","MATCH")
                }
                "page_identity" -> {
                    assertTrue(identityEnabled)
                    assertTrue(payload.getJSONObject("context").getBoolean("sheet"))
                    assertFalse(payload.getJSONObject("context").has("source"))
                    assertEquals(2,payload.getJSONArray("crops").length())
                    JSONObject().put("verdict","MATCH")
                }
                "selection" -> product().put("qty",2).put("unit","双").put("name","运动鞋").put("query","X201")
                    .put("modelKnown",!unknown).put("styleConfirmed",confirmedStyle).put("reason","已选黑色42和商品款式一致").put("origin","selected").put("specs",JSONArray(listOf("黑色","42")))
                "cart_match" -> product().put("match","same").put("origin","selected").put("qty",2)
                    .put("specs",JSONArray(listOf("曜石黑",if (different) "EU41" else "EU42")))
                    .put("equivalent",true).put("reason","按选中项核对").put("evidence","两边均有已选标志")
                "rank" -> {
                    assertEquals(2,payload.getJSONObject("context").getJSONArray("cards").length())
                    assertEquals(2,payload.getJSONArray("crops").length())
                    sorted=true
                    JSONObject().put("items",JSONArray((if (firstUnavailable) listOf(2,1) else listOf(1,2)).map {
                        JSONObject().put("id",it).put("match",if (outOfStock && it==2) "skip" else "same").put("reason","测试候选")
                    }))
                }
                "preadd" -> JSONObject().put("match",if(near) "near" else "same").put("qty",qty)
                    .put("alreadyInCart",existingSku)
                    .put("confirmed",color && size).put("specs",JSONArray(listOf("曜石黑","EU42")))
                "panel" -> product().put("match",if(near || partialPanel) "near" else "same").put("specs",JSONArray(listOf("曜石黑","EU42")))
                    .put("needsEvidence",partialPanel)
                    .put("equivalent",true).put("optionIds",if (replay) JSONArray(listOf(1,2)) else JSONArray()).put("reason","尺码对应").put("evidence","款号和颜色一致")
                else -> error("unexpected model")
            }
            if (longShoe && stage=="selection") value.put("name","运动鞋 AB1234-300")
            if (visiblePicks.isNotEmpty() && stage=="selection") value.put("name","运动鞋 IM4136-405")
            if (skip && stage=="cart_match") value.put("match","skip").put("equivalent",false)
            if (specGap.isNotEmpty() && stage in setOf("panel","preadd")) {
                value.put("specGap",specGap).put("match","near").put("reason",specGap)
                if (stage=="panel") value.put("equivalent",false)
            }
            if (missing && stage=="selection") value.put("specs",JSONArray())
            return JSONObject().put("result",value).put("calls",calls.size).put("requestId","model"+calls.size)
                .apply {
                    if (scan) put("pickerReadBudget",18).put("pickerReads",calls.count { it=="sku_view" })
                    else if (negotiate) put("pickerReadBudget",4).put("pickerReads",minOf(4,calls.count { it=="sku_view" }))
                    if (planner && payload.optInt("toolPlan")==1) put("nextAction",when(stage) {
                        "selection" -> "CONFIRM"
                        "rank" -> "INSPECT"
                        "panel" -> "EVALUATE"
                        else -> error("unexpected decision")
                    })
                }
        }
    }
    @Test fun launchDoesNotUseAnOldEditorOrResultsAndResumeDoesNotRelaunch() = runBlocking {
        for (landing in listOf("search","list","sheet")) {
            val phone=Replay(Store.TB,Store.JD,true).apply { launchLanding=landing }
            val (r,h)=phone.harness("off",false)
            h.confirm(r)
            try { h.execute(); fail("unverified landing") }
            catch (e:CompareHold) { assertEquals("home_not_reached",e.observation) }
            assertTrue(phone.actions.isEmpty())
            phone.scene="home"
            h.execute()
            assertEquals(1,phone.searchLaunches)
            assertEquals(listOf(ReadAction.SEARCH,ReadAction.TYPE,ReadAction.SUBMIT),phone.actions)
        }
    }

    @Test fun onlyUnsentFieldWritesCanRebindImmediately() = runBlocking {
        val phone=Replay(Store.TB,Store.JD,true).apply { unsentTypes=1 }
        val (r,h)=phone.harness("off",false)
        h.confirm(r)
        h.execute()
        assertEquals(listOf(ReadAction.SEARCH,ReadAction.TYPE,ReadAction.TYPE,ReadAction.SUBMIT),phone.actions)
        assertEquals(listOf(true,true,true,true,true),phone.observations)
        assertEquals(1,r.searchState.types)
    }

    @Test fun directTypingDoesNotRequireASecondFocusTap() = runBlocking {
        for (target in listOf(Store.TB,Store.JD,Store.TM)) {
            val phone=Replay(if (target==Store.JD) Store.TB else Store.JD,target,true).apply { focused=false }
            val (r,h)=phone.harness("off",false)
            h.confirm(r)
            h.execute()
            assertEquals(listOf(ReadAction.SEARCH,ReadAction.TYPE,ReadAction.SUBMIT),phone.actions)
        }
    }

    @Test fun delayedEchoDoesNotRetypeEvenAcrossHolds() = runBlocking {
        val phone=Replay(Store.JD,Store.TB,true).apply { echo=false }
        val (r,h)=phone.harness("off",false)
        h.confirm(r)
        try { h.execute(); fail("missing echo") } catch (_:CompareHold) {}
        assertEquals(listOf(ReadAction.SEARCH,ReadAction.TYPE),phone.actions)
        phone.text="X201"
        h.execute()
        assertEquals(listOf(ReadAction.SEARCH,ReadAction.TYPE,ReadAction.SUBMIT),phone.actions)
        assertEquals(1,phone.searchLaunches)
    }

    @Test fun searchDismissesOneVerifiedAdAndNeverRepeatsOnResume() = runBlocking {
        for (stall in listOf(false,true)) {
            val phone=Replay(Store.TB,Store.JD).apply { scene="ad"; stuck=stall }
            val search=ObservedSearch(Store.JD,phone,SearchProgress(),{},{})
            if (stall) {
                repeat(2) {
                    try { search.execute("X201"); fail("unexpected recovery") } catch (_:CompareHold) {}
                }
                assertEquals(listOf(ReadAction.DISMISS_AD),phone.actions)
            } else {
                search.execute("X201")
                assertEquals(listOf(ReadAction.DISMISS_AD,ReadAction.TYPE,ReadAction.SUBMIT),phone.actions)
            }
        }
    }

    @Test fun threeUnstableCapturesRetryWithoutTypingSubmittingOrRankingAgain() = runBlocking {
        val phone=Replay(Store.TB,Store.JD).apply { unstableFrames=3 }
        val (run,harness)=phone.harness(add="off",check=false)
        harness.confirm(run)
        try { harness.execute(); fail("missing manual handoff") }
        catch (hold:CompareHold) { assertTrue(hold.hint,hold.hint.contains("手动加购")) }
        assertEquals(1,phone.actions.count { it==ReadAction.TYPE })
        assertEquals(1,phone.actions.count { it==ReadAction.SUBMIT })
        assertEquals(1,phone.calls.count { it=="rank" })
        assertEquals(0,phone.adds+phone.checks)
    }

    @Test fun delayedButtonImeOrManualResultsDoNotRepeatTyping() = runBlocking {
        for (key in listOf(true,false)) {
            val phone=Replay(Store.TB,Store.JD).apply {
                scene="search"; buttonAt=if (key) Long.MAX_VALUE else 4; ime=key
            }
            ObservedSearch(Store.JD,phone,SearchProgress(),{},{ }).execute("X201")
            assertEquals(listOf(ReadAction.TYPE,if (key) ReadAction.IME else ReadAction.SUBMIT),phone.actions)
        }
        val phone=Replay(Store.TB,Store.JD).apply { scene="search"; text="X201"; buttonAt=Long.MAX_VALUE }
        val search=ObservedSearch(Store.JD,phone,SearchProgress(),{},{})
        try { search.execute("X201"); fail("missing button") }
        catch (e:CompareHold) { assertTrue(e.hint.contains("键盘")) }
        phone.scene="list"
        phone.header="X201 Pro"
        try { search.execute("X201"); fail("different results") } catch (_:CompareHold) {}
        phone.header="X201"
        search.execute("X201")
        assertTrue(phone.actions.isEmpty())
    }

    @Test fun delayedResultsNeverCauseDuplicateDispatchOrOverwrite() = runBlocking {
        val phone=Replay(Store.JD,Store.TB).apply { scene="search"; text="X201"; stuck=true }
        val search=ObservedSearch(Store.TB,phone,SearchProgress(),{},{})
        repeat(2) {
            try { search.execute("X201"); fail("waiting") } catch (e:CompareHold) { assertTrue(e.hint.contains("已提交")) }
        }
        assertEquals(listOf(ReadAction.SUBMIT),phone.actions)
        phone.scene="list"
        phone.header="X201"
        search.execute("X201")
        phone.scene="search"; phone.text="其他商品"
        try { ObservedSearch(Store.TB,phone,SearchProgress(),{},{}).execute("X201"); fail("other query") }
        catch (_:CompareHold) {}
        assertEquals(listOf(ReadAction.SUBMIT),phone.actions)
    }

    @Test fun missingModelGoesStraightToConfirmationWithNoDetailOrWrite() = runBlocking {
        for ((from,to) in listOf(Store.TB to Store.JD,Store.JD to Store.TB)) {
            val phone=Replay(from,to).apply { planner=true; unknown=true }
            val (r,harness)=phone.harness("near",true)
            harness.confirm(r)
            assertEquals(listOf("selection"),phone.calls)
            assertEquals(listOf(from),phone.opened)
            assertFalse(r.replay!!.identified)
            assertTrue(phone.actions.isEmpty())
            assertTrue(phone.permissions.isEmpty())
        }
    }

    @Test fun secondLookOnlyOnceAndResumeAfterMissDoesNotRereadOrWriteUnknownItem() = runBlocking {
        val phone=Replay(Store.TB,Store.JD).apply { retry=true; unknown=true; quoteMiss=true }
        val (r,harness)=phone.harness("near",true)
        try { harness.execute(); fail("miss") } catch(e:CompareHold) { assertFalse(e.restart) }
        assertEquals(CompareStep.CART_SOURCE_TOTAL,r.step)
        harness.confirm(r)
        try { harness.execute(); fail("unknown") } catch(e:CompareHold) { assertTrue(e.hint.contains("原商品身份待核")) }
        assertEquals(listOf("selection","selection","rank","panel"),phone.calls)
        assertEquals(2,phone.sourceImages.size)
        assertEquals(1,phone.sourceImages.distinct().size)
        assertEquals(listOf(Store.TB),phone.opened)
        assertTrue(phone.permissions.isEmpty())
    }

    @Test fun bothDirectionsReacquireSameShopAndUseThreeReads() = runBlocking {
        for ((source,target) in listOf(Store.TB to Store.JD,Store.JD to Store.TB,Store.TM to Store.JD)) {
            val r=CompareRun(source,target,CompareClock { 0 },listOf(),0)
            val phone=Replay(source,target)
            val harness=CompareHarness(r,phone,{ name,payload -> phone.request(name,payload) },{},{})
            assertEquals("比价完成",harness.execute())
            assertEquals(listOf("selection","rank","panel"),phone.calls)
            assertEquals(listOf(ReadAction.CART,ReadAction.SEARCH,ReadAction.TYPE,ReadAction.SUBMIT,
                ReadAction.DETAIL,ReadAction.CART),phone.actions)
            assertTrue(r.result("成功",System.currentTimeMillis()).contains(target.title+" 2双 便宜40"))
        }
    }
    @Test fun standardsOpenBothCartArrowsInEitherDirectionWithoutVisitingDetails() = runBlocking {
        for ((source,target) in listOf(Store.TB to Store.JD,Store.JD to Store.TB,Store.TM to Store.JD,Store.JD to Store.TM)) {
            val r=CompareRun(source,target,CompareClock { 0 },listOf("旧款41码"),1,true)
            val phone=Replay(source,target).apply { standard=true;scene="sourceCart" }
            val harness=CompareHarness(r,phone,{ n,p -> phone.request(n,p) },{},{})
            assertEquals("两边购物车已核对",harness.execute())
            assertEquals(listOf(source,target),phone.opened)
            assertEquals(listOf(source,target),phone.entryReads)
            assertEquals(listOf("selection","cart_match"),phone.calls)
            assertTrue(phone.actions.isEmpty())
            assertTrue(r.result("完成",System.currentTimeMillis()).contains(target.title+" 2双 便宜40"))
        }
    }

    @Test fun cartSelectionMustBeConfirmedBeforeLeavingAndConflictingSizesHaveNoSavings() = runBlocking {
        for (empty in listOf(true,false)) {
            val r=CompareRun(Store.TB,Store.JD,CompareClock { 0 },listOf(),0,true)
            val phone=Replay(r.source,r.target).apply { standard=true;scene="sourceCart";missing=empty;different=true }
            val harness=CompareHarness(r,phone,{ n,p -> phone.request(n,p) },{},{})
            if (empty) {
                try { harness.execute();fail("empty selection") } catch (_: CompareExit) {}
                assertEquals(listOf(Store.TB),phone.opened)
                assertNull(r.selection)
            } else {
                harness.execute()
                assertFalse(r.panel!!.getBoolean("equivalent"))
                assertFalse(r.result("完成",System.currentTimeMillis()).contains("便宜"))
            }
        }
    }

    @Test fun unrelatedTargetIsNotPromotedToSimilarEvenWhenSizeIsDifferent() = runBlocking {
        val r=CompareRun(Store.JD,Store.TB,CompareClock { 0 },listOf(),0,true)
        val phone=Replay(r.source,r.target).apply { standard=true;scene="sourceCart";different=true;skip=true }
        val result=CompareHarness(r,phone,{n,p -> phone.request(n,p)},{},{}).execute()
        assertEquals("另一边勾选的商品不匹配",result)
        assertEquals("skip",r.panel!!.getString("match"))
        assertNull(r.second)
    }

    @Test fun cartReplaySearchesThenSelectsBothDimensionsAndQuantityThenChecksTheFinalArrow() = runBlocking {
        for ((source,target) in listOf(Store.TB to Store.JD, Store.JD to Store.TB, Store.TM to Store.JD)) {
            val phone=Replay(source,target)
            val (run,harness)=phone.harness()
            harness.confirm(run)
            assertEquals("两边购物车已核对",harness.execute())
            assertEquals(listOf("selection","rank","panel","preadd","cart_match"),phone.calls)
            assertEquals(listOf(source,target),phone.opened)
            assertEquals(listOf("add","check"),phone.permissions)
            assertEquals(1,phone.adds)
            assertEquals(1,phone.checks)
            assertTrue(phone.journal.isEmpty())
            assertTrue(run.result("成功",System.currentTimeMillis()).contains(target.title+" 2双 便宜40"))
        }
    }

    @Test fun firstVisionAndPickerThenCheckCartReopenSelectAndWriteOnceInBothDirections() = runBlocking {
        for ((from,to) in listOf(Store.TB to Store.JD,Store.JD to Store.TB)) {
            val phone=Replay(from,to).apply {
                planner=true; cartVision=true; picker=true; inlineOnly=true; brokenPanel=true; sceneRetry=true
            }
            val (run,h)=phone.harness()
            h.confirm(run)
            assertEquals(listOf("cart_locate","cart_locate","selection"),phone.calls)
            assertEquals("两边购物车已核对",h.execute())
            assertEquals(listOf("item","item"),phone.pickerReceipts)
            assertEquals(listOf("add","check"),phone.permissions)
            assertEquals(1,phone.adds)
            assertEquals(1,phone.checks)
            assertEquals(2,phone.calls.count { it=="panel" })
            assertTrue(phone.calls.indexOf("sku_entry") < phone.calls.indexOf("panel"))
            assertTrue(phone.calls.lastIndexOf("panel") < phone.calls.indexOf("preadd"))
            assertEquals("cart_match",phone.calls.last())
            assertTrue(phone.calls.size<=11)
            assertTrue(phone.journal.isEmpty())
        }
    }

    @Test fun plainToolbarOpensOnBothStoresBeforeSkuAuditEvenWithPromoAndClock() = runBlocking {
        for ((from,to) in listOf(Store.TB to Store.JD,Store.JD to Store.TB)) {
            for (unknownSource in listOf(false,true)) {
                val phone=Replay(from,to).apply {
                    planner=true; cartVision=true; skuVision=true; detailPicker=true
                    picker=true; ordinary=true; unknown=unknownSource
                }
                val (run,h)=phone.harness(add="near")
                h.confirm(run)
                if (unknownSource) {
                    try { h.execute(); fail("unknown source") }
                    catch (e:CompareHold) { assertTrue(e.hint.contains("原商品身份待核")) }
                } else assertEquals("两边购物车已核对",h.execute())
                assertEquals(listOf(1),phone.observedAttempts)
                assertEquals(if (unknownSource) 1 else 2,phone.pickerReceipts.size)
                assertEquals(if (unknownSource) 0 else 1,phone.adds)
                assertEquals(if (unknownSource) 0 else 1,phone.checks)
                assertFalse(run.replay!!.pickerPending)
                assertTrue("panel" in phone.calls)
                assertTrue(phone.journal.isEmpty())
            }
        }
    }

    @Test fun bothStoresOnlyReadTheCartAfterUnexpectedDirectAddOrTimeout() = runBlocking {
        for ((from,to) in listOf(Store.TB to Store.JD,Store.JD to Store.TB)) {
            for (tap in 0..2) {
                val phone=Replay(from,to).apply {
                    planner=true; cartVision=true; skuVision=true; detailPicker=true
                    picker=true; ordinary=true; directOnTap=tap; missLanding=tap==0
                }
                val (run,h)=phone.harness()
                h.confirm(run)
                try { h.execute(); fail("must reconcile") }
                catch (e:CompareExit) { assertTrue(e.hint.contains("购物车")) }
                assertEquals(tap.coerceAtLeast(1),phone.pickerReceipts.size)
                assertEquals(tap.coerceAtLeast(1),phone.inventoryReads)
                assertFalse(run.canSkip)
                assertTrue(run.written)
                assertTrue(phone.permissions.isEmpty())
                assertFalse("preadd" in phone.calls)
                assertEquals(0,phone.checks+phone.adds)
            }
        }
    }

    @Test fun interruptedOrdinaryTapCannotSkipOrReopenTheCandidate() = runBlocking {
        for ((from,to) in listOf(Store.TB to Store.JD,Store.JD to Store.TB)) {
            val phone=Replay(from,to).apply {
                planner=true; cartVision=true; skuVision=true; detailPicker=true
                picker=true; ordinary=true; directOnTap=1; interruptLanding=true
            }
            val (run,h)=phone.harness()
            h.confirm(run)
            try { h.execute(); fail("pause") } catch (e:CompareHold) { assertEquals("paused",e.hint) }
            assertFalse(run.canSkip)
            assertTrue(run.checkpoint().getBoolean("visitPending"))
            try { h.execute(); fail("cart only") } catch (e:CompareExit) { assertTrue(e.hint.contains("购物车")) }
            assertEquals(1,phone.pickerReceipts.size)
            assertEquals(1,phone.inventoryReads)
            assertEquals(0,phone.checks+phone.adds)
        }
    }

    @Test fun anonymousSheetReadsScrollsSelectsAndChecksTheCartInBothDirections() = runBlocking {
        for ((from,to) in listOf(Store.TB to Store.JD, Store.JD to Store.TB)) {
            val phone=Replay(from,to).apply {
                planner=true; cartVision=true; skuVision=true; detailPicker=true
                picker=true; ordinary=true; anonymousSheet=true; qty=2; color=true; resetPicker=to==Store.TB
            }
            val (run,h)=phone.harness()
            h.confirm(run)
            assertEquals("两边购物车已核对",h.execute())
            assertEquals(if (phone.resetPicker) 2 else 1,phone.visualClicks)
            assertEquals(1,phone.adds)
            assertEquals(2,phone.pickerReceipts.size)
            assertTrue(phone.calls.indexOf("sku_view")<phone.calls.indexOf("panel"))
            assertTrue(phone.calls.indexOf("panel")<phone.calls.indexOf("preadd"))
            assertTrue(phone.calls.size<=11)
        }
    }

    private fun visualReplay(from:Store,to:Store)=Replay(from,to).apply {
        planner=true; cartVision=true; skuVision=true; detailPicker=true
        picker=true; anonymousSheet=true; qty=2; color=true; negotiate=true
    }

    @Test fun visionBothDirectionsReachCartOnceWithoutLocalVariantOrStockVeto()=runBlocking {
        for ((from,to) in listOf(Store.TB to Store.JD,Store.JD to Store.TB)) {
            val phone=visualReplay(from,to).apply {
                cartFlow=true; scan=true; ordinary=true; visionOnly=true; interruptFirstRead=true
                specGap="鞋宽未标明"
            }
            val (run,h)=phone.harness("near")
            h.confirm(run)
            assertTrue(run.visionPicker)
            try { h.execute(); fail("expect interrupted entry") }
            catch (e:CompareHold) { assertEquals("test_pause",e.observation) }
            assertTrue(run.replay!!.pickerPending)
            run.revision+=2
            assertEquals("两边购物车已核对",h.execute())
            assertEquals(listOf("scroll","欧码 42"),phone.pickerSteps)
            assertEquals(1,phone.pickerReceipts.size)
            assertEquals(1,phone.adds)
            assertEquals(1,phone.checks)
            assertEquals(1,phone.calls.count { it=="preadd" })
            assertTrue(run.record("done").getString("detail").contains(phone.specGap))
        }
    }

    @Test fun visionAuditDoesNotGrantAWriteOnQuantityButtonOrImageDrift()=runBlocking {
        for (change in listOf("count","checkout","pixels")) {
            val phone=visualReplay(Store.JD,Store.TB).apply {
                cartFlow=true; scan=true; ordinary=true; visionOnly=true; auditChange=change
            }
            val (run,h)=phone.harness()
            h.confirm(run)
            try { h.execute(); fail(change) }
            catch (e:CompareHold) { assertEquals("复核后选择已变，未加购",e.hint) }
            assertTrue(phone.permissions.isEmpty())
            assertEquals(0,phone.adds)
        }
    }

    @Test fun scanBothDirectionsIgnoresEarlyReadyAndStartsFreshAfterPicking() = runBlocking {
        for ((from,to) in listOf(Store.TB to Store.JD,Store.JD to Store.TB)) {
            val phone=visualReplay(from,to).apply {
                cartFlow=true; scan=true; ordinary=true; needScroll=true; ocrAdd=to==Store.TB
            }
            val (run,h)=phone.harness()
            h.confirm(run)
            assertEquals("两边购物车已核对",h.execute())
            assertEquals(listOf(1 to false,2 to false,1 to false,1 to false,2 to false,2 to true),phone.scans)
            assertEquals(0,phone.seekCount)
            assertEquals(if (to==Store.TB) 1 else 0,phone.ocrTaps)
            assertEquals(1,phone.pickerReceipts.size)
            assertEquals(1,phone.visualClicks)
            assertEquals(1,phone.adds)
            assertEquals(1,phone.checks)
            assertTrue(phone.order.indexOf("preadd")<phone.order.indexOf("add"))
            assertTrue(phone.order.indexOf("add")<phone.order.indexOf("inventory"))
        }
    }

    @Test fun bothDirectionsBindTheLastLiveReadToTheAuditedSelection() = runBlocking {
        for ((from,to) in listOf(Store.TB to Store.JD,Store.JD to Store.TB)) {
            for (change in listOf("tip","retry","count","sku")) {
                val phone=visualReplay(from,to).apply {
                    cartFlow=true; scan=true; ordinary=true; needScroll=true; ocrAdd=to==Store.TB
                    auditChange=change
                }
                val (run,h)=phone.harness()
                h.confirm(run)
                if (change=="tip" || change=="retry") {
                    assertEquals("两边购物车已核对",h.execute())
                    assertEquals(if (change=="retry") 2 else 1,phone.calls.count { it=="preadd" })
                    assertEquals(1,phone.adds)
                } else {
                    try { h.execute(); fail(change) }
                    catch (e:CompareHold) { assertEquals("复核后选择已变，未加购",e.hint) }
                    assertEquals(0,phone.adds)
                    assertTrue(phone.permissions.isEmpty())
                }
            }
        }
    }

    @Test fun completeNumberedGroupSkipsServiceSweepButStillAuditsAndAddsOnce() = runBlocking {
        val phone=visualReplay(Store.TB,Store.JD).apply {
            cartFlow=true; scan=true; ordinary=true; size=true; needScroll=true; numberedGroup=true
        }
        val (run,h)=phone.harness()
        h.confirm(run)
        assertEquals("两边购物车已核对",h.execute())
        assertEquals(listOf(1 to false,2 to false),phone.scans)
        assertEquals(1,phone.adds)
        assertEquals(1,phone.checks)
        assertTrue(phone.order.indexOf("preadd") in 0 until phone.order.indexOf("add"))
        assertTrue(phone.order.indexOf("add")<phone.order.indexOf("inventory"))
    }

    @Test fun missingDimensionKeepsTheActualCartPriceAndDifferenceEvenWithAShortCartSummary() = runBlocking {
        for ((from,to) in listOf(Store.TB to Store.JD,Store.JD to Store.TB)) {
            val phone=visualReplay(from,to).apply {
                cartFlow=true; scan=true; ordinary=true; needScroll=true; specGap="来源未提供鞋宽"
            }
            val (run,h)=phone.harness("near")
            h.confirm(run)
            assertTrue(run.imageMatch)
            assertEquals("两边购物车已核对",h.execute())
            assertEquals(1,phone.adds)
            assertEquals(1,phone.checks)
            assertTrue(phone.journal.isEmpty())
            assertNotNull(run.first)
            assertNotNull(run.second)
            val now=System.currentTimeMillis()
            assertFalse(run.exact(now))
            assertEquals("near",run.panel!!.getString("match"))
            assertTrue(run.record("done",now=now).getString("detail").contains(phone.specGap))
            val receipt=CompareReceipt.from(run,now,"核价完成")
            assertNull(receipt.saving)
            assertTrue(receipt.details.contains(phone.specGap))
        }
    }

    @Test fun reobserveReplacesTheOptionTableOnceWithoutScrollingPast405() = runBlocking {
        for (unclear in 1..2) {
            val phone=visualReplay(Store.TB,Store.JD).apply {
                cartFlow=true; scan=true; ordinary=true; visiblePicks=listOf("IM4136-405"); reobserveViews=unclear
            }
            val (run,h)=phone.harness("near")
            h.confirm(run)
            try { h.execute(); fail("expected pause") }
            catch (e:CompareHold) { assertEquals(if (unclear==1) "test_pause" else "picker_unresolved",e.observation) }
            assertEquals(listOf(1 to false,1 to false),phone.scans)
            assertEquals(if (unclear==1) listOf("IM4136-405") else emptyList(),phone.pickerSteps)
            assertEquals(0,phone.adds)
            assertTrue(phone.permissions.isEmpty())
        }
    }

    @Test fun currentImageDeterminesOrderAndOnlyDefinitelyUnsentChoicesMayRetry() = runBlocking {
        for (order in listOf(listOf("IM4136-405","EU42"),listOf("EU42","IM4136-405"))) {
            val phone=visualReplay(Store.TB,Store.JD).apply {
                cartFlow=true; scan=true; ordinary=true; visiblePicks=order; refusals=2
            }
            val (run,h)=phone.harness("near")
            h.confirm(run)
            assertTrue(run.imageMatch)
            try { h.execute(); fail("both dispatches refused") }
            catch (e:CompareHold) { assertEquals("picker_changed",e.observation) }
            assertTrue(run.visit.picker!!.moves.isEmpty())
            run.revision+=2
            try { h.execute(); fail("last dispatch interrupted") }
            catch (e:CompareHold) { assertEquals("test_pause",e.observation) }
            run.revision+=2
            try { h.execute(); fail("do not repeat possibly dispatched option") }
            catch (e:CompareHold) { assertEquals("picker_unchanged",e.observation) }
            assertEquals(listOf(order.first(),order.first())+order,phone.pickerSteps)
            assertEquals(1,phone.pickerReceipts.size)
            assertEquals(0,phone.adds)
            assertTrue(phone.permissions.isEmpty())
        }
    }

    @Test fun jdRejectedOpeningSwipeReobservesAndRetriesForwardWithoutReopening() = runBlocking {
        for (case in listOf("recover","stuck","changed")) {
            val phone=visualReplay(Store.TB,Store.JD).apply {
                cartFlow=true; scan=true; ordinary=true; needScroll=true; longShoe=true
                rejectInitialSwipe=true; refuseSwipe=case=="stuck"; changeAfterReject=case=="changed"
            }
            val (run,h)=phone.harness()
            h.confirm(run)
            if (case=="recover") {
                assertEquals("两边购物车已核对",h.execute())
                assertEquals(listOf("next","next","EU42"),phone.pickerSteps.take(3))
                assertEquals(1,phone.adds)
                assertEquals(1,phone.visualClicks)
            } else {
                try { h.execute(); fail(case) }
                catch (e:CompareHold) {
                    assertEquals(if (case=="stuck") "panel_incomplete" else "picker_changed",e.observation)
                }
                assertEquals(List(if (case=="stuck") 2 else 1) { "next" },phone.pickerSteps)
                assertEquals(0,phone.adds)
                assertTrue(phone.permissions.isEmpty())
            }
            assertEquals(1,phone.pickerReceipts.size)
        }
    }

    @Test fun sameJdColorResumesForwardUntilSizeThenRechecksTheWholeSelectionOnce() = runBlocking {
        val phone=visualReplay(Store.TB,Store.JD).apply {
            cartFlow=true; scan=true; ordinary=true; needScroll=true; longShoe=true
        }
        val (run,h)=phone.harness()
        h.confirm(run)
        try { h.execute(); fail("expected interrupted swipe") }
        catch (e:CompareHold) { assertEquals("test_pause",e.observation) }
        assertTrue(phone.permissions.isEmpty())
        run.revision+=2
        assertEquals("两边购物车已核对",h.execute())
        assertTrue(run.groupChecks)
        assertEquals("AB1234-300",PickerEvidence.article(requireNotNull(run.brief)))
        assertEquals(listOf("next","next","EU42","back"),phone.pickerSteps.take(4))
        assertEquals(1,phone.pickerReceipts.size)
        assertEquals(1,phone.visualClicks)
        assertEquals(1,phone.adds)
        assertEquals(1,phone.scans.count { it.second })
        assertTrue(phone.order.indexOf("preadd") in 0 until phone.order.indexOf("add"))
    }

    @Test fun pausedAuditRescansSameSheetWithoutAnotherEntryTap() = runBlocking {
        val phone=visualReplay(Store.TB,Store.JD).apply {
            cartFlow=true; scan=true; ordinary=true; pauseScan=true; size=true
        }
        val (run,h)=phone.harness()
        h.confirm(run)
        try { h.execute(); fail("expected pause") }
        catch (e:CompareHold) { assertEquals("test_pause",e.observation) }
        assertEquals(CompareStep.RESTORE,run.step)
        assertEquals(0,phone.adds)
        run.revision+=2
        assertEquals("两边购物车已核对",h.execute())
        assertEquals(2,phone.scans.count { it.second })
        assertEquals(1,phone.pickerReceipts.size)
        assertEquals(1,phone.adds)
    }

    @Test fun automaticJdRescansAreBoundedAcrossResumesOfTheSamePicker() = runBlocking {
        val phone=visualReplay(Store.TB,Store.JD).apply {
            cartFlow=true; scan=true; ordinary=true; refuseSwipe=true; longShoe=true
        }
        val (run,h)=phone.harness()
        h.confirm(run)
        repeat(3) {
            try { h.execute(); fail("rejected swipe") }
            catch (e:CompareHold) { assertEquals(if (it==0) "test_pause" else "panel_incomplete",e.observation) }
            run.revision+=2
        }
        assertEquals(2,run.visit.picker!!.rescans)
        val attempts=phone.pickerSteps.size
        try { h.execute(); fail("still unable to scroll") }
        catch (e:CompareHold) { assertEquals("panel_incomplete",e.observation) }
        assertEquals(attempts+1,phone.pickerSteps.size)
        assertEquals(1,phone.pickerReceipts.size)
        assertTrue(phone.permissions.isEmpty())
    }

    @Test fun rejectedSwipeIsNotProofOfBottomOrPermissionToSubmit() = runBlocking {
        val phone=visualReplay(Store.JD,Store.TB).apply {
            cartFlow=true; scan=true; ordinary=true; refuseSwipe=true
        }
        val (run,h)=phone.harness()
        h.confirm(run)
        try { h.execute(); fail("expected incomplete scan") }
        catch (e:CompareHold) { assertEquals("panel_incomplete",e.observation) }
        assertEquals(1,phone.pickerReceipts.size)
        assertTrue(phone.permissions.isEmpty())
        assertFalse(phone.order.contains("panel"))
        assertEquals(0,phone.adds)
    }

    @Test fun bothPlatformsSubmitInTheSamePickerThenResolveTheCartWithoutPreflight() = runBlocking {
        for ((from,to) in listOf(Store.TB to Store.JD,Store.JD to Store.TB)) {
            val phone=visualReplay(from,to).apply {
                cartFlow=true; ordinary=true; resetPicker=true; unreadableRows=true; sourceMissing=1
            }
            val (run,h)=phone.harness()
            h.confirm(run)
            assertEquals(listOf("cart_locate","selection","cart_locate","selection"),phone.calls)
            assertEquals("两边购物车已核对",h.execute())
            assertEquals(listOf("item"),phone.pickerReceipts)
            assertEquals(1,phone.visualClicks)
            assertEquals(1,phone.adds)
            assertEquals(1,phone.checks)
            assertEquals(1,phone.inventoryReads)
            assertEquals(listOf("preadd","add","inventory","cart_row","cart_locate","cart_match"),
                phone.order.takeLast(6))
            assertTrue(phone.journal.isEmpty())
        }
    }

    @Test fun nativePickerCanConfirmWithoutClosingOnBothStores() = runBlocking {
        for ((from,to) in listOf(Store.TB to Store.JD,Store.JD to Store.TB)) {
            val phone=visualReplay(from,to).apply {
                cartFlow=true; ordinary=true; anonymousSheet=false; color=false; qty=1
            }
            val (run,h)=phone.harness()
            h.confirm(run)
            assertEquals("两边购物车已核对",h.execute())
            assertEquals(1,phone.pickerReceipts.size)
            assertEquals(2,phone.actions.count { it==ReadAction.OPTION })
            assertEquals(listOf("add","check"),phone.permissions)
            assertTrue(phone.order.indexOf("add")<phone.order.indexOf("inventory"))
        }
    }

    @Test fun defaultSelectionRequiresAnAuditButNoExtraPickAndNeverChangesMergedQuantity() = runBlocking {
        val phone=visualReplay(Store.TB,Store.JD).apply {
            cartFlow=true; ordinary=true; size=true; scrolled=true; checkoutCount=3
        }
        val (run,h)=phone.harness()
        h.confirm(run)
        try { h.execute(); fail("merged quantity") }
        catch (e:CompareHold) { assertEquals("cart_checkout_count",e.observation) }
        assertEquals(0,phone.visualClicks)
        assertEquals(1,phone.calls.count { it=="preadd" })
        assertEquals(1,phone.adds)
        assertFalse("cart_match" in phone.calls)
        assertFalse(phone.actions.any { it==ReadAction.MORE || it==ReadAction.LESS })
        assertNull(run.second)
    }

    @Test fun missingSourceAttributeNeverUsesAnUnrelatedDefaultOrMovesToSecondCandidate() = runBlocking {
        for (early in listOf(true,false)) {
            val phone=visualReplay(Store.TB,Store.JD).apply {
                cartFlow=true; ordinary=true; sourceMissing=if (early) 2 else 0; missingInPicker=!early
            }
            val (run,h)=phone.harness()
            if (early) {
                try { h.execute(); fail("missing source") }
                catch (e:CompareHold) { assertEquals("source_missing",e.observation); assertTrue("尺码" in e.hint) }
            } else {
                h.confirm(run)
                try { h.execute(); fail("missing dimension") }
                catch (e:CompareExit) { assertTrue("尺码" in e.hint) }
            }
            assertEquals(0,run.index)
            assertEquals(0,phone.adds+phone.checks+phone.inventoryReads+phone.visualClicks)
        }
    }

    @Test fun previousRunWithAnUnresolvedAddNeedsFreshCartEvidenceNotAnotherAdd()=runBlocking {
        val phone=visualReplay(Store.TB,Store.JD).apply {
            cartFlow=true; ordinary=true; priorAdd=true; present=true; marked=true
        }
        val (run,h)=phone.harness()
        h.confirm(run)
        assertEquals("两边购物车已核对",h.execute())
        assertEquals(0,phone.adds+phone.checks)
        assertTrue(phone.permissions.isEmpty())
        assertEquals(1,phone.inventoryReads)
        assertTrue(phone.calls.contains("cart_match"))
    }

    @Test fun explicitExistingSkuAndLostDispatchNeverSubmitAgain() = runBlocking {
        for (already in listOf(true,false)) {
            val phone=visualReplay(Store.JD,Store.TB).apply {
                cartFlow=true; ordinary=true; existingSku=already; present=already; loseReply=!already
            }
            val (run,h)=phone.harness()
            h.confirm(run)
            if (!already) {
                try { h.execute();fail("lost receipt") } catch (e:CompareHold) { assertEquals("lost",e.hint) }
                assertEquals(CompareStep.RECONCILE,run.step)
            }
            assertEquals("两边购物车已核对",h.execute())
            assertEquals(if (already) 0 else 1,phone.adds)
            assertEquals(1,phone.checks)
            assertEquals(1,phone.pickerReceipts.size)
        }
    }

    @Test fun inlineSummaryAndOtherSizesSoldOutStillReachTheCartOnTheFirstCandidate() = runBlocking {
        for ((from,to) in listOf(Store.TB to Store.JD,Store.JD to Store.TB)) {
            val phone=visualReplay(from,to).apply {
                inlineOnly=true; obsoleteInspect=true; otherUnavailable=true
                unknown=true; confirmedStyle=true; brokenPanel=true
            }
            val (run,h)=phone.harness()
            h.confirm(run)
            assertEquals("两边购物车已核对",h.execute())
            assertEquals(0,run.index)
            assertEquals(1,phone.actions.count { it==ReadAction.DETAIL })
            assertEquals(1,phone.calls.count { it=="sku_entry" })
            assertEquals(2,phone.calls.count { it=="panel" })
            assertEquals(0,phone.rechecks)
            assertEquals(1,phone.adds)
            assertEquals("cart_match",phone.calls.last())
        }
    }

    @Test fun unclearIdentityObservesTheSameCandidateTwiceWithoutSkippingOrOpening() = runBlocking {
        for ((from,to) in listOf(Store.TB to Store.JD,Store.JD to Store.TB)) {
            val phone=visualReplay(from,to).apply { ordinary=true; unclearEntry=true }
            val (run,h)=phone.harness()
            h.confirm(run)
            try { h.execute(); fail("unresolved identity") }
            catch (e:CompareHold) { assertEquals("entry_unresolved",e.observation) }
            assertEquals(listOf(1,2),phone.observedAttempts)
            assertEquals(0,run.index)
            assertEquals(1,phone.actions.count { it==ReadAction.DETAIL })
            assertTrue(phone.pickerReceipts.isEmpty())
            assertTrue(phone.permissions.isEmpty())
        }
    }

    @Test fun unresolvedStockConflictRechecksAndResumesTheSameSheetWithoutAnotherEntryTap() = runBlocking {
        for ((from,to) in listOf(Store.TB to Store.JD,Store.JD to Store.TB)) {
            val phone=visualReplay(from,to).apply {
                ordinary=true; scrolled=true; size=true; outOfStock=true; stockMismatch=true
            }
            val (run,h)=phone.harness()
            h.confirm(run)
            try { h.execute(); fail("stock conflict") }
            catch (e:CompareHold) { assertEquals("stock_unresolved",e.observation) }
            assertEquals(1,phone.rechecks)
            assertEquals(0,run.index)
            assertEquals(1,phone.pickerReceipts.size)
            assertEquals(0,phone.adds+phone.checks+phone.inventoryReads)
            phone.outOfStock=false
            run.revision++
            assertEquals("两边购物车已核对",h.execute())
            assertEquals(1,phone.calls.count { it=="sku_entry" })
            assertEquals(1,phone.actions.count { it==ReadAction.DETAIL })
            assertEquals(2,phone.pickerReceipts.size) // Initial sheet and restore after checking the cart.
            assertEquals(1,phone.adds)
        }
    }

    @Test fun secondCandidateCanSelectAndVerifyAfterAnExplicitlyUnavailableFirst() = runBlocking {
        for ((from,to) in listOf(Store.TB to Store.JD,Store.JD to Store.TB)) {
            val phone=visualReplay(from,to).apply { ordinary=true; firstUnavailable=true }
            val (run,h)=phone.harness()
            h.confirm(run)
            assertEquals("两边购物车已核对",h.execute())
            assertEquals(1,run.index)
            assertTrue(run.lastSkip.contains("无货"))
            assertEquals(2,phone.actions.count { it==ReadAction.DETAIL })
            assertEquals(1,phone.visualClicks)
            assertEquals(1,phone.adds)
            assertEquals(1,phone.checks)
            assertEquals("cart_match",phone.calls.last())
            assertTrue(phone.calls.size in 12..15)
        }
    }

    @Test fun changingOptionCountAndATransientWindowRequireAStableStockRecheckBeforeSkipping() = runBlocking {
        val phone=visualReplay(Store.TB,Store.JD).apply {
            cartFlow=true; ordinary=true; firstUnavailable=true; movingStock=true
        }
        val (run,h)=phone.harness()
        h.confirm(run)
        assertEquals("两边购物车已核对",h.execute())
        assertEquals(1,run.index)
        assertEquals(2,phone.rechecks)
        assertEquals(2,phone.pickerReceipts.size)
        assertEquals(1,phone.adds)
        assertEquals(1,phone.checks)
        assertTrue(phone.order.indexOf("add")<phone.order.indexOf("inventory"))
    }

    @Test fun outOfStockAfterPickingNeverDispatchesTheFooterOrInventory() = runBlocking {
        for ((from,to) in listOf(Store.TB to Store.JD, Store.JD to Store.TB)) {
            val phone=Replay(from,to).apply {
                planner=true; cartVision=true; skuVision=true; detailPicker=true
                picker=true; ordinary=true; anonymousSheet=true; qty=2; color=true; outOfStock=true
            }
            val (run,h)=phone.harness()
            h.confirm(run)
            h.execute()
            assertEquals(1,phone.visualClicks)
            assertEquals(1,phone.pickerReceipts.size)
            assertEquals(0,phone.adds+phone.checks+phone.inventoryReads)
            assertTrue(phone.permissions.isEmpty())
            assertFalse("preadd" in phone.calls)
        }
    }

    @Test fun authorizedPickerTakesPriorityOverSearchEvenAsDecorationLoads() = runBlocking {
        for ((from,to) in listOf(Store.TB to Store.JD,Store.JD to Store.TB)) {
            val phone=Replay(from,to).apply {
                planner=true; cartVision=true; skuVision=true; detailPicker=true
                needScroll=true; refreshFirst=true; ordinary=true; picker=true
            }
            val (run,h)=phone.harness()
            h.confirm(run)
            assertEquals("两边购物车已核对",h.execute())
            assertEquals(listOf(1),phone.observedAttempts)
            assertEquals(0,phone.seekCount)
            assertEquals(2,phone.pickerReceipts.size)
            assertEquals(1,phone.adds)
        }
    }

    @Test fun bothStoresSeeAndRecheckTheVisualRequirementAfterInventory() = runBlocking {
        for ((from,to) in listOf(Store.TB to Store.JD,Store.JD to Store.TB)) {
            for (changed in listOf(false,true)) {
                val phone=Replay(from,to).apply {
                    planner=true; cartVision=true; skuVision=true; picker=true
                    visualPicker=true; changePrompt=changed
                }
                val (run,h)=phone.harness()
                h.confirm(run)
                if (changed) {
                    try { h.execute(); fail("stale visual cue") }
                    catch (hold:CompareHold) { assertEquals("picker_changed",hold.observation) }
                    assertEquals(1,phone.pickerReceipts.size)
                    assertTrue(phone.permissions.isEmpty())
                    assertEquals(0,phone.adds)
                } else {
                    assertEquals("两边购物车已核对",h.execute())
                    assertEquals(2,phone.pickerReceipts.size)
                    assertEquals(listOf("add","check"),phone.permissions)
                    assertEquals(1,phone.adds)
                }
                assertEquals(0,phone.seekCount)
            }
        }
    }

    @Test fun bothStoresSeeToolbarSeekOnceIfNeededThenReopenAndAddOnlyAfterAudit() = runBlocking {
        for ((from,to) in listOf(Store.TB to Store.JD,Store.JD to Store.TB)) {
            for (usePicker in listOf(false,true)) {
                val phone=Replay(from,to).apply {
                    planner=true; cartVision=true; skuVision=true; picker=usePicker; inlineOnly=usePicker
                    needScroll=true
                }
                val (run,h)=phone.harness()
                h.confirm(run)
                assertEquals("两边购物车已核对",h.execute())
                assertEquals(1,phone.seekCount)
                assertEquals(2,phone.calls.count { it=="sku_entry" })
                assertTrue(phone.calls.indexOf("panel") < phone.calls.indexOf("preadd"))
                assertEquals(listOf("add","check"),phone.permissions)
                assertEquals(1,phone.adds)
                assertEquals(1,phone.checks)
                assertEquals(if (usePicker) 2 else 0,phone.pickerReceipts.size)
                assertTrue(phone.journal.isEmpty())
                assertEquals("cart_match",phone.calls.last())
            }
        }
    }

    @Test fun openingThePickerDoesNotAuthorizeWritesForUncertainSourceOrAnExistingRow() = runBlocking {
        for ((from,to) in listOf(Store.TB to Store.JD,Store.JD to Store.TB)) {
            for (exists in listOf(false,true)) {
                val phone=Replay(from,to).apply {
                    planner=true; cartVision=true; skuVision=true; picker=true; inlineOnly=true
                    unknown=!exists; present=exists; marked=exists
                }
                val (run,h)=phone.harness()
                h.confirm(run)
                if (exists) assertEquals("两边购物车已核对",h.execute())
                else try { h.execute(); fail("uncertain product") } catch (hold:CompareHold) {
                    assertTrue(hold.hint.contains("原商品身份待核"))
                }
                assertEquals(1,phone.pickerReceipts.size)
                assertEquals(1,phone.inventoryReads)
                assertEquals(0,phone.adds+phone.checks)
                assertTrue(phone.permissions.isEmpty())
                assertFalse("preadd" in phone.calls)
            }
        }
    }

    @Test fun existingTargetWithADifferentCheckoutCountNeverChangesQuantityNorRepeatsACheck() = runBlocking {
        for ((from,to) in listOf(Store.TB to Store.JD,Store.JD to Store.TB)) {
            for (alreadyChecked in listOf(false,true)) {
                val phone=Replay(from,to).apply {
                    planner=true; cartVision=true; picker=true; inlineOnly=true
                    present=true; marked=alreadyChecked; checkoutCount=3
                }
                val (run,h)=phone.harness()
                h.confirm(run)
                repeat(2) {
                    try { h.execute(); fail("wrong checkout count") }
                    catch (e:CompareHold) { assertEquals("cart_checkout_count",e.observation) }
                }
                assertEquals(0,phone.adds)
                assertEquals(if (alreadyChecked) 0 else 1,phone.checks)
                assertFalse(phone.actions.any { it in setOf(ReadAction.MORE,ReadAction.LESS,ReadAction.FORWARD) })
                assertFalse("cart_match" in phone.calls)
            }
        }
    }

    @Test fun changedOptionsUseANewObservationAndNeverRepeatASelectedChoice() = runBlocking {
        val phone=Replay(Store.TB,Store.JD).apply {
            planner=true; cartVision=true; picker=true; inlineOnly=true; linkedSizes=true
        }
        val (r,h)=phone.harness()
        h.confirm(r)
        assertEquals("两边购物车已核对",h.execute())
        assertEquals(2,phone.calls.count { it=="panel" })
        assertEquals(2,phone.actions.count { it==ReadAction.OPTION })
        assertEquals(2,phone.pickerReceipts.size)
        assertEquals(1,phone.adds)
    }

    @Test fun existingItemNeverReopensPickerOrAddsAgain() = runBlocking {
        for ((from,to) in listOf(Store.TB to Store.JD,Store.JD to Store.TB)) {
            val phone=Replay(from,to).apply {
                planner=true; cartVision=true; picker=true; inlineOnly=true; present=true; marked=true
            }
            val (run,h)=phone.harness()
            h.confirm(run)
            assertEquals("两边购物车已核对",h.execute())
            assertEquals(1,phone.pickerReceipts.size)
            assertEquals(0,phone.adds+phone.checks)
            assertTrue(phone.permissions.isEmpty())
        }
    }
    @Test fun inlineSpecsDoNotSendBackFromDetailToSearchInEitherDirection() = runBlocking {
        for ((source,target) in listOf(Store.TB to Store.JD,Store.JD to Store.TB)) {
            for (partial in listOf(false,true)) {
                val phone=Replay(source,target).apply {
                    planner=true; inlineSpecs=true; partialPanel=partial; identityEnabled=target==Store.JD
                }
                val (r,harness)=phone.harness("near",true)
                harness.confirm(r)
                if (partial) {
                    val error=try { harness.execute(); fail("missing evidence"); null } catch(e:CompareHold) { e }
                    assertTrue(error!!.hint.contains("规格仍待确认"))
                    assertEquals("targetCart",phone.scene)
                    assertEquals(0,phone.adds+phone.checks)
                    assertTrue(phone.permissions.isEmpty())
                } else {
                    assertEquals("两边购物车已核对",harness.execute())
                    assertEquals(listOf("add","check"),phone.permissions)
                    assertEquals(1,phone.adds)
                    assertEquals(1,phone.checks)
                }
                assertEquals(1,phone.actions.count { it==ReadAction.DETAIL })
                assertTrue(phone.actions.indexOf(ReadAction.PANEL) in 1 until phone.actions.indexOf(ReadAction.CART))
            }
        }
    }

    @Test fun inferredSheetWithoutASeparatePanelNeverBacksIntoSearchResults() = runBlocking {
        for (hidden in listOf(false,true)) {
            val phone=Replay(Store.TB,Store.JD).apply {
                planner=true; inlineOnly=true; identityEnabled=true; partialPanel=true; hideCart=hidden
            }
            val (r,harness)=phone.harness("near",true)
            harness.confirm(r)
            try { harness.execute(); fail("no verified variant") } catch(e:CompareHold) {
                if (hidden) assertEquals("cart_sheet_uncertain",e.observation)
                else assertTrue(e.hint.contains("规格仍待确认"))
            }
            assertEquals(if (hidden) "item" else "targetCart",phone.scene)
            assertEquals(if (hidden) 0 else 1,phone.actions.count { it==ReadAction.CART })
            assertFalse(ReadAction.PANEL in phone.actions)
            assertTrue(phone.permissions.isEmpty())
        }
    }

    @Test fun existingCartSkipsWritesAndUnknownInventoryWillNotAdd() = runBlocking {
        for (existing in listOf(true,false)) {
            val phone=Replay(Store.JD,Store.TB).apply { present=existing; marked=existing; incomplete=!existing }
            val (run,harness)=phone.harness()
            harness.confirm(run)
            if (existing) {
                harness.execute()
                assertEquals(listOf("selection","rank","panel","cart_match"),phone.calls)
            } else {
                try { harness.execute();fail("unknown inventory") } catch (e:CompareHold) {
                    assertTrue(e.hint.contains("还没确认"))
                }
            }
            assertTrue(phone.permissions.isEmpty())
        }
    }

    @Test fun pauseAfterDispatchReconcilesWithoutASecondAdd() = runBlocking {
        val phone=Replay(Store.JD,Store.TB).apply { loseReply=true }
        val (run,harness)=phone.harness()
        harness.confirm(run)
        try { harness.execute();fail("lost receipt") } catch (e:CompareHold) { assertEquals("lost",e.hint) }
        assertFalse(run.canSkip)
        assertEquals(CompareStep.RECONCILE,run.step)
        assertEquals(1,phone.journal.size)
        harness.execute()
        assertEquals(1,phone.adds)
        assertTrue(phone.journal.isEmpty())
    }

    @Test fun startActionSearchesBothWaysAndOnlyQuotesANearMatchAsReference() = runBlocking {
        for ((from,to) in listOf(Store.TB to Store.JD,Store.JD to Store.TB,Store.JD to Store.TM)) {
            val phone=Replay(from,to).apply { near=true }
            val (run,harness)=phone.harness()
            run.replay=CartReplay.start(run.replay!!.journal,"")
            assertEquals(LogoState.ACTIVE,CompareRibbon.from(run).source)
            assertEquals(LogoState.WAITING,CompareRibbon.from(run).target)
            harness.execute()
            assertEquals(1,phone.searchLaunches)
            assertEquals(listOf("add","check"),phone.permissions)
            assertEquals(1,phone.adds)
            assertEquals(1,phone.checks)
            assertNotNull(run.first)
            assertNotNull(run.second)
            assertFalse(run.exact(System.currentTimeMillis()))
            assertFalse(run.headline(System.currentTimeMillis()).contains("便宜"))
            assertEquals(2,CompareRibbon.from(run,true).count)
        }
    }

    @Test fun missingSourcePriceCannotGrantAWriteOrSkipReview() = runBlocking {
        val phone=Replay(Store.JD,Store.TB).apply { missingPrice=true }
        val (run,harness)=phone.harness()
        run.replay=CartReplay.start(run.replay!!.journal,"")
        try { harness.execute(); fail("unverified source") }
        catch (e:CompareHold) { assertEquals("confirm_source",e.observation) }
        assertTrue(phone.permissions.isEmpty())
        assertFalse(run.advanceVerifiedSource())
        assertEquals(0,phone.searchLaunches)
    }

    @Test fun independentPermissionsAndNearResults() = runBlocking {
        for ((scope,check) in listOf("off" to true,"same" to true,"near" to false,"near" to true)) {
            val phone=Replay(Store.TB,Store.JD).apply { near=true }
            val (run,harness)=phone.harness(scope,check)
            harness.confirm(run)
            try { harness.execute();assertTrue(scope=="near" && check) } catch (_:CompareHold) {
                assertTrue(scope!="near" || !check)
            }
            assertEquals(if(scope=="near") 1 else 0,phone.adds)
            assertEquals(if(scope=="near" && check) 1 else 0,phone.checks)
            assertFalse(run.result("成功",System.currentTimeMillis()).contains("便宜"))
        }
    }

    @Test fun emptyListNeverCallsRank() = runBlocking {
        val phone = Replay(Store.TB,Store.JD,true)
        val r=CompareRun(phone.orig,phone.dest,CompareClock { 0 },listOf(),0)
        val done=CompareHarness(r,phone,{ n,p -> phone.request(n,p) },{},{}).execute()
        assertEquals("没有找到可核对的商品",done)
        assertEquals(listOf("selection"),phone.calls)
        assertNotNull(r.first)
        assertNull(r.second)
    }
}
