package com.dealpilot.mobile

import kotlinx.coroutines.runBlocking
import org.json.JSONArray
import org.json.JSONObject
import org.junit.Assert.*
import org.junit.Test

class CandidatePaginationTest {
    private fun source(size:String="43")=JSONObject().put("item","AB123-405").put("origin","selected")
        .put("modelKnown",true).put("query","AB123-405 绿黑").put("qty",1)
        .put("specs",JSONArray(listOf("AB123-405绿黑",size)))

    @Test fun millimetresRemainSeparateFromShoeSizeAndOtherDigits() {
        for (site in Store.entries) {
            fun found(title:String,size:String="43")=PlatformCandidates.enough(site,source(size),
                listOf(Listing("测试专营店","跑鞋 $title",JSONObject())))
            assertTrue(found("AB123-405绿黑 43 (275mm)耐磨"))
            assertTrue(found("AB123-405绿黑 43（275 毫米）","EU43"))
            assertTrue(found("AB123-405绿黑 43.5 (280mm)","43.5码"))
            for (wrong in listOf("AB123-405蓝色 43 (275mm)","AB123-4050绿黑 43 (275mm)",
                "AB123-405绿黑橙 43 (275mm)","AB123-405黄/绿黑 43 (275mm)",
                "AB123-405绿黑 43.5 (280mm)","AB123-405绿黑 143 (275mm)",
                "AB123-405绿黑 42 (270mm) 43元","AB123-405绿黑 43 (275mm) 42码",
                "AB123-405绿黑 43 (275mm) 42 (270mm)","适用AB123-405绿黑 43 (275mm)鞋垫",
                "AB123-405绿黑 275mm","AB123-405绿黑 43 (275mm) Pro"))
                assertFalse(wrong,found(wrong))
        }
    }

    // Four synthetic result screens. Only card 4 on screen 2 has the exact variant.
    private class Results(private val echo:String?=null):ComparePort {
        val actions=mutableListOf<ReadAction>()
        var pageIndex=0
        private var frame=0L
        override fun page(store:Store):ComparePage {
            val rows=mutableListOf(node("综合",32,182),node("",0,310,1000,1600)
                .put("verticalScroll",true).put("scrollForward",true).put("scrollBackward",true))
            if (echo!=null) rows+=node("搜索栏内容 $echo",110,62,720)
            repeat(2) { i ->
                val id=pageIndex*2+i+1
                val code=if (id==4) "AB123-405" else "AB123-50$id"
                val top=320+i*525
                val parent="n"+rows.size
                rows+=node("",20,top,900,480,true)
                rows+=node("测试跑鞋 ${code}绿黑 43 (275mm)",60,top+80,720).put("parentRef",parent)
                rows+=node("￥599",120,top+215).put("parentRef",parent)
                rows+=node("测试专营店",140,top+310,450).put("parentRef",parent)
            }
            return screen(store,++frame,*rows.toTypedArray())
        }
        override suspend fun act(site:Store,old:ComparePage,op:ReadAction,n:JSONObject?,q:String):Boolean {
            actions+=op
            assertEquals(ReadAction.FORWARD,op)
            pageIndex++
            return true
        }
        override suspend fun cards(site:Store,p:ComparePage,cards:List<Listing>)=cards.mapIndexed { i,card ->
            Candidate(card,byteArrayOf((pageIndex*2+i+1).toByte()))
        }
        override fun pair(images:List<ByteArray>,first:Int):String {
            assertEquals(listOf(first,first+1),images.map { it.single().toInt() })
            return "pair-$first"
        }
        override suspend fun dispatchVisit(site:Store,old:ComparePage,op:ReadAction,node:JSONObject,
                                           accepted:()->Unit):Boolean {
            actions+=op
            assertEquals(ReadAction.DETAIL,op)
            assertSame(old.listings().last().node,node)
            accepted()
            throw CompareHold("end of replay")
        }
        override suspend fun waitPage(store:Store,ready:(ComparePage)->Boolean):ComparePage=error("unexpected wait")
        override suspend fun launch(store:Store)=error("unexpected launch")
        override suspend fun back(site:Store)=error("unexpected back")
        override suspend fun product(site:Store,p:ComparePage):ProductRead=error("unexpected product read")
        override suspend fun readCart(site:Store,p:ComparePage,target:CartTarget):Observation=error("unexpected cart")
    }

    private fun planned(site:Store)=CompareRun(if (site==Store.JD) Store.TB else Store.JD,site,
        CompareClock { 0L },emptyList(),0,true).also { r ->
        r.toolPlan=true
        r.clock.switch()
        r.selection=source().put("modelKnown",false)
        r.reference="original"
        r.brief=SourceProduct.from(r)
        r.step=CompareStep.COLLECT
        r.replay=CartReplay("off",false,object:ReplayJournal {
            override fun store(operation:String,site:Store,kind:String):Boolean=error("unexpected write")
            override fun clear(operation:String)=error("unexpected write")
        })
    }

    private fun submitted(site:Store)=planned(site).apply {
        platformPlan=true
        step=CompareStep.SEARCH
        platformMemory.submission=brief
        searchState.apply { entrySent=true; types=1; readBack=true; submitted=true }
    }

    private fun CompareRun.collectPlan(vararg tools:String)=token().put("ok",true)
        .put("calls",calls+1).put("platformCalls",platformMemory.turns).put("assessment","COLLECT").put("plan",JSONArray(tools.toList()))

    @Test fun e0ed172ca0TaobaoHandoffRebindsTheRefreshedJdFeedAndObservesSearchResults()=runBlocking {
        val r=planned(Store.JD).apply {
            platformPlan=true
            step=CompareStep.OPEN
            platformMemory.turns=5 // A verified local search must not need another model turn.
        }
        val query=r.selection!!.getString("query")
        val results=Results(query)
        val feed=JdFeedOverlapTest()
        val actions=mutableListOf<ReadAction>()
        val phone=object:ComparePort by results {
            var frame=2L
            override suspend fun launchSearchHome(store:Store) {
                assertEquals(Store.TB,r.source)
                assertEquals(Store.JD,store)
            }
            override suspend fun jdLandingFrame(immediate:Boolean)=feed.home(first=true)
            override suspend fun openSearch(site:Store,page:ComparePage,entry:JSONObject,q:String,accepted:()->Unit):Boolean {
                assertTrue(actions.isEmpty())
                val fresh=feed.home()
                val live=requireNotNull(fresh.rebind(page,entry,ReadAction.SEARCH,q))
                val hit=requireNotNull(fresh.actionHit(ReadAction.SEARCH,live))
                assertTrue(hit.gesture)
                assertEquals(Box(867,365,868,366),hit.area)
                actions+=ReadAction.SEARCH
                accepted()
                return true
            }
            override suspend fun searchFrame(store:Store,immediate:Boolean):ComparePage {
                if (actions.last()==ReadAction.SUBMIT) return results.page(store)
                val typed=actions.last()==ReadAction.TYPE
                val state=recordedSearchState(if (typed) "jd-search-parent-20261208" else "jd-search-input-idle-091")
                if (typed) state.getJSONArray("targets").objects().single { it.optBoolean("editable") }
                    .put("text",query).put("value",query)
                return ComparePage(state,++frame)
            }
            override suspend fun submitSearch(site:Store,page:ComparePage,op:ReadAction,q:String,accepted:()->Unit)=
                act(site,page,op,q=q).also { if (it) accepted() }
            override suspend fun act(site:Store,old:ComparePage,op:ReadAction,n:JSONObject?,q:String):Boolean {
                assertEquals(query,q)
                assertEquals(if (actions.size==1) ReadAction.TYPE else ReadAction.SUBMIT,op)
                if (op==ReadAction.SUBMIT) assertTrue(r.searchState.readBack)
                assertNotNull(searchFrame(site,true).rebind(old,requireNotNull(n),op,q))
                actions+=op
                return true
            }
        }
        val agent=JdReproductionAgent(ComparisonSession(r,phone,{ _,_ -> error("unexpected model call") },{},{}))
        agent.start()
        assertNull(agent.executeStep())
        assertEquals(listOf(ReadAction.SEARCH,ReadAction.TYPE,ReadAction.SUBMIT),actions)
        assertEquals(listOf("OPEN_SEARCH","TYPE","SUBMIT"),r.platformMemory.history().objects()
            .filter { it.getString("outcome")=="VERIFIED" }.map { it.getString("tool") })
        assertEquals(0,r.platformMemory.inspections)
        assertEquals(CompareStep.RANK,r.step)
        assertEquals(2,r.cards.size)
    }

    @Test fun platformUsesReadFeedbackToChooseBetweenRankingAndPaging()=runBlocking {
        for (site in listOf(Store.JD,Store.TB)) for (moves in 0..2) {
            val r=submitted(site)
            val phone=Results(r.selection!!.getString("query"))
            val stages=mutableListOf<String>()
            val session=ComparisonSession(r,phone,{ fn,req ->
                assertEquals("compare_vision",fn)
                val stage=req.getString("stage")
                stages+=stage
                val context=req.getJSONObject("context")
                when (stage) {
                    "platform" -> {
                        assertEquals("RESULTS",context.getString("surface"))
                        val tools=context.getJSONArray("tools")
                        val available=(0 until tools.length()).map { tools.getString(it) }
                        assertFalse("READ_RESULTS" in available)
                        val feedback=context.getJSONArray("history").objects().last()
                        assertEquals("READ_RESULTS",feedback.getString("tool"))
                        assertEquals("NEW_CARDS",feedback.getString("outcome"))
                        assertTrue("SCROLL" in available && "RANK" in available)
                        when (moves) {
                            0 -> r.collectPlan("RANK")
                            1 -> r.collectPlan("SCROLL","READ_RESULTS","RANK")
                            else -> {
                                // After the second scroll the local limit must force ranking.
                                assertTrue(stages.size<=2)
                                r.collectPlan("SCROLL")
                            }
                        }
                    }
                    "rank" -> {
                        assertFalse(req.getBoolean("allowRead"))
                        val rows=context.getJSONArray("cards").objects()
                        assertEquals((1..2*(moves+1)).toList(),rows.map { it.getInt("id") })
                        val items=rows.map { JSONObject().put("id",it.getInt("id")).put("match","near") }
                        r.token().put("ok",true).put("calls",r.calls+1).put("nextAction","INSPECT")
                            .put("result",JSONObject().put("items",JSONArray(items)))
                    }
                    else -> error("unexpected stage $stage")
                }
            },{},{})
            val agent=if (site==Store.JD) JdReproductionAgent(session) else TaobaoReproductionAgent(session)
            assertNull(agent.executeStep())
            assertEquals(CompareStep.RANK,r.step)
            assertTrue(r.order.isEmpty())
            assertEquals(List(moves) { ReadAction.FORWARD },phone.actions)
            assertNull(agent.executeStep())
            assertEquals(CompareStep.NEXT,r.step)
            assertEquals(2*(moves+1),r.order.size)
            assertEquals(List(if (moves==2) 2 else 1) { "platform" }+"rank",stages)
        }
    }

    @Test fun jdPopupDuringScrollPlanningDiscardsTheEntireOldPlan()=runBlocking {
        val r=submitted(Store.JD).apply { popupPlan=true }
        val results=Results(r.selection!!.getString("query"))
        var covered=false
        val phone=object:ComparePort by results {
            override suspend fun searchFrame(store:Store,immediate:Boolean)=if (covered)
                screen(store,2,node("",50,300,900,1050).put("className","Dialog"),
                    node("正在加载",80,450).put("parentRef","n0"))
                else results.page(store)
        }
        val stages=mutableListOf<String>()
        val session=ComparisonSession(r,phone,{ _,req ->
            val context=req.getJSONObject("context")
            stages+=req.getString("stage")
            when (stages.size) {
                1 -> {
                    covered=true
                    r.collectPlan("SCROLL","READ_RESULTS","RANK")
                }
                2 -> {
                    assertEquals("POPUP",context.getString("surface"))
                    assertEquals(0,context.getInt("candidate"))
                    assertFalse(context.getJSONArray("tools").toString().contains("DISMISS_AD"))
                    covered=false
                    r.collectPlan("WAIT").put("assessment","REOBSERVE")
                }
                3 -> {
                    val feedback=context.getJSONArray("history").objects().last()
                    assertEquals("WAIT",feedback.getString("tool"))
                    assertEquals("CHANGED",feedback.getString("outcome"))
                    r.collectPlan("RANK")
                }
                else -> error("unexpected extra turn")
            }
        },{},{})
        PlatformLoop(session).execute()
        assertEquals(listOf("platform","popup","platform"),stages)
        assertEquals(2,r.cards.size)
        assertTrue(results.actions.isEmpty())
    }

    @Test fun newViewportDuringPlanningIsCollectedWithoutSkippingItOrScrollingAgain()=runBlocking {
        for (site in listOf(Store.JD,Store.TB)) {
            val r=submitted(site)
            val phone=Results(r.selection!!.getString("query"))
            val session=ComparisonSession(r,phone,{ _,req ->
                assertEquals("platform",req.getString("stage"))
                if (r.cards.size==2) {
                    phone.pageIndex++ // The list moved during the model request.
                    r.collectPlan("SCROLL","READ_RESULTS")
                } else r.collectPlan("RANK")
            },{},{})
            PlatformLoop(session).execute()
            assertEquals(4,r.cards.size)
            assertEquals(2,r.platformMemory.screens)
            assertTrue(phone.actions.isEmpty())
        }
    }

    @Test fun filtersAndShiftedCardsDoNotBlockResultsButAnActualPickerStillDoes() {
        for (site in listOf(Store.JD,Store.TB)) {
            val query="品牌 跑鞋"
            val results=Results(query)
            val before=results.page(site)
            val batch=before.listings()
            val state=results.page(site).state
            val rows=state.getJSONArray("targets")
            rows.put(node("颜色",250,200).put("ref","color"))
            rows.put(node("已选品牌",470,200).put("ref","filter"))
            rows.put(node("加入购物车",670,610,120,60,true).put("ref","add"))
            for (n in rows.objects()) {
                val box=n.getJSONObject("bounds")
                if (box.getInt("top")>=300) {
                    box.put("top",box.getInt("top")+48).put("bottom",box.getInt("bottom")+48)
                }
                if (n.optString("text").contains("AB123-502")) n.put("text","其他款跑鞋 AB123-999")
            }
            val after=ComparePage(state,3)
            assertFalse(after.sheet)
            assertTrue(before.sameResultPage(after,query))
            assertTrue(SearchHeader.same(before,after,true,query))
            val (fresh,region)=after.resultRegions(batch).single()
            assertEquals(batch.first().key,fresh.key)
            assertEquals(Box(20,368,920,800),region)
            val scroll=requireNotNull(before.scrollNode(true))
            assertSame(after.scrollNode(true),after.rebind(before,scroll,ReadAction.FORWARD,query))
            assertNull(after.rebind(before,scroll,ReadAction.FORWARD,"别的商品"))
            assertNull(after.rebind(before,batch.last().node,ReadAction.DETAIL,""))
            val other=Results("其他词").page(site)
            assertFalse(before.sameResultPage(other,query))
            assertFalse(before.sameResultPage(ComparePage(results.page(site).state.put("windowId",9876),4),query))
            rows.put(node("确定",300,1720,500,150,true).put("ref","confirm"))
            val picker=ComparePage(state,5)
            assertTrue(picker.sheet)
            assertFalse(before.sameResultPage(picker,query))
            assertNull(picker.rebind(before,scroll,ReadAction.FORWARD,query))
        }
    }

    @Test fun recycledViewportResamplesWithoutRepeatingAScrollOrDroppingTheFirstScreen()=runBlocking {
        for (site in listOf(Store.JD,Store.TB)) for (recover in listOf(true,false)) {
            val r=submitted(site)
            val results=Results(r.selection!!.getString("query"))
            var retries=0
            val phone=object:ComparePort by results {
                override suspend fun cards(site:Store,p:ComparePage,cards:List<Listing>):List<Candidate> {
                    if (results.pageIndex>0 && (++retries<3 || !recover)) return emptyList()
                    return results.cards(site,p,cards)
                }
            }
            PlatformLoop(ComparisonSession(r,phone,{ _,_ ->
                r.collectPlan("SCROLL","READ_RESULTS","RANK")
            },{},{})).execute()
            assertEquals(if (recover) 4 else 2,r.cards.size)
            assertEquals(if (recover) 3 else RESULT_READ_LIMIT,retries)
            assertEquals(listOf(ReadAction.FORWARD),results.actions)
        }
    }

    @Test fun resumedPlatformRequiresTheConfirmedQueryBeforeCollection()=runBlocking {
        for (site in listOf(Store.JD,Store.TB)) for (echo in listOf(null,"other")) {
            val r=submitted(site)
            r.step=CompareStep.COLLECT
            val phone=Results(echo)
            val session=ComparisonSession(r,phone,{ _,_ -> error("unbound results reached model") },{},{})
            try { PlatformLoop(session).execute(); fail("unbound result") }
            catch (hold:CompareHold) {
                assertNull(echo)
                assertEquals("header_unreadable",hold.observation)
            } catch (stop:CompareExit) {
                assertNotNull(echo)
                assertTrue(stop.hint.contains("不符"))
            }
            assertTrue(r.cards.isEmpty() && phone.actions.isEmpty())
        }
    }

    @Test fun agentCanChooseAnEarlyCandidateOrOneMoreScreen()=runBlocking {
        for (site in Store.entries) for (more in listOf(true,false)) {
            val phone=Results()
            val r=planned(site)
            val counts=mutableListOf<Int>()
            val session=ComparisonSession(r,phone,{ _,req ->
                val cards=req.getJSONObject("context").getJSONArray("cards").objects()
                counts+=cards.size
                assertEquals(1,req.getInt("toolPlan"))
                assertEquals(counts.size==1,req.getBoolean("allowRead"))
                val response=JSONObject().put("calls",counts.size)
                if (more && counts.size==1) response.put("nextAction","MORE")
                else response.put("nextAction","INSPECT").put("result",JSONObject().put("items",
                    JSONArray(cards.map { JSONObject().put("id",it.getInt("id")).put("match","near") })))
            },{},{})
            val agent=if (site==Store.JD) JdReproductionAgent(session) else TaobaoReproductionAgent(session)
            agent.executeStep()
            if (more) {
                assertTrue(r.order.isEmpty())
                assertEquals(CompareStep.RANK,r.step)
                agent.executeStep()
            }
            assertEquals(CompareStep.NEXT,r.step)
            assertEquals(if (more) listOf(4,6) else listOf(4),counts)
            assertEquals(counts.last(),r.order.size)
            assertEquals(List(counts.size) { ReadAction.FORWARD },phone.actions)
        }
    }

    @Test fun legacyMoreRequestReusesNewlyVisibleResultsWithAConfirmedQuery()=runBlocking {
        for (site in listOf(Store.TB,Store.JD)) {
            val r=planned(site)
            val phone=Results(r.selection!!.getString("query"))
            val session=ComparisonSession(r,phone,{ _,_ ->
                phone.pageIndex++
                JSONObject().put("calls",1).put("nextAction","MORE")
            },{},{})
            val agent=if (site==Store.JD) JdReproductionAgent(session) else TaobaoReproductionAgent(session)
            agent.executeStep()
            assertEquals(6,r.cards.size)
            assertEquals(CompareStep.RANK,r.step)
            assertEquals(listOf(ReadAction.FORWARD),phone.actions)
        }
    }

    @Test fun staleOrUnboundDecisionCannotScrollOrClick()=runBlocking {
        for (change in listOf("revision","wrong_action","page","locked")) {
            val phone=Results()
            val r=planned(Store.JD)
            val agent=JdReproductionAgent(ComparisonSession(r,phone,{ _,_ ->
                when(change) {
                    "revision" -> r.revision++
                    "page" -> phone.pageIndex++
                    "locked" -> r.replay!!.locked=true
                }
                JSONObject().put("calls",1).put("nextAction",if (change=="wrong_action") "ADD" else "MORE")
            },{},{}))
            try { agent.executeStep(); fail(change) } catch (_:CompareHold) {}
            assertTrue(r.order.isEmpty())
            assertEquals(listOf(ReadAction.FORWARD),phone.actions)
        }
    }

    @Test fun resumeAfterLaunchOnlyObserves()=runBlocking {
        val r=planned(Store.JD)
        r.step=CompareStep.OPEN
        r.searchState.dispatched=SearchLaunch.HOME
        JdReproductionAgent(ComparisonSession(r,Results(),{ _,_ -> error("request") },{},{})).start()
        assertTrue(r.searchState.requireHome)
        assertEquals(CompareStep.SEARCH,r.step)
    }

    @Test fun screenTwoStopsBeforeExtraScrollAndRanksEveryCapturedCardOnce()=runBlocking {
        for (site in Store.entries) for (known in listOf(true,false)) {
            val phone=Results()
            val run=CompareRun(if (site==Store.JD) Store.TB else Store.JD,site,CompareClock { 0L },emptyList(),0)
            run.clock.switch()
            run.selection=source().put("modelKnown",known)
            run.reference="original"
            run.brief=SourceProduct.from(run)
            run.step=CompareStep.COLLECT
            val count=if (known) 4 else 8
            val session=ComparisonSession(run,phone,{ _,req ->
                assertEquals("rank",req.getString("stage"))
                val rows=req.getJSONObject("context").getJSONArray("cards").objects()
                assertEquals((1..count).toList(),rows.map { it.getInt("id") })
                assertTrue(rows[3].getString("title").contains("AB123-405"))
                val images=listOf("original")+(1..count step 2).map { "pair-$it" }
                assertEquals(JSONArray(images).toString(),req.getJSONArray("crops").toString())
                val items=rows.sortedBy { it.getInt("id")!=4 }.map {
                    JSONObject().put("id",it.getInt("id")).put("match","same")
                }
                JSONObject().put("calls",1).put("result",JSONObject().put("items",JSONArray(items)))
            },{},{})
            val agent=if (site==Store.JD) JdReproductionAgent(session) else TaobaoReproductionAgent(session)
            assertNull(agent.executeStep())
            assertEquals(CompareStep.RANK,run.step)
            assertEquals(List(count/2-1) { ReadAction.FORWARD },phone.actions)
            assertNull(agent.executeStep())
            assertEquals(CompareStep.NEXT,run.step)
            if (known) {
                try { agent.executeStep(); fail("expected stop at detail") }
                catch (hold:CompareHold) { assertEquals("end of replay",hold.hint) }
                assertEquals(listOf(ReadAction.FORWARD,ReadAction.DETAIL),phone.actions)
            }
        }
    }

    @Test fun jdOutOfStockReturnFindsNextRankOnTheFollowingScreen()=runBlocking {
        val r=submitted(Store.JD)
        val phone=Results(r.activeQuery)
        val session=ComparisonSession(r,phone,{ _,_-> error("no search or write") },{},{})
        session.readBatch(phone.page(Store.JD),1,1)
        phone.pageIndex=1
        session.readBatch(phone.page(Store.JD),2,1)
        assertEquals(listOf(1,1,2,2),r.cards.values.map { it.screen })
        // Rank 1 was a first-screen visit. JD returned there after its 39 was out of stock.
        phone.pageIndex=0
        r.order=listOf(2,4).map { JSONObject().put("id",it).put("match","near") }
        r.candidate=r.order.first()
        r.skip("39 当前无货或不可选")
        try { JdReproductionAgent(session).executeStep(); fail("expected fresh detail dispatch") }
        catch (e:CompareHold) { assertEquals("end of replay",e.hint) }
        assertEquals(listOf(ReadAction.FORWARD,ReadAction.DETAIL),phone.actions)
        assertEquals(4,r.candidate!!.getInt("id"))
        assertFalse(r.written)
    }

    @Test fun jdChangedQueryNeverUsesRecordedScreenAsClickAuthority()=runBlocking {
        val r=submitted(Store.JD)
        val phone=Results("新商品")
        val session=ComparisonSession(r,phone,{ _,_-> error("no search") },{},{})
        val original=Results(r.activeQuery)
        session.readBatch(original.page(Store.JD),1,1)
        original.pageIndex=1
        session.readBatch(original.page(Store.JD),2,1)
        r.step=CompareStep.NEXT
        r.order=listOf(JSONObject().put("id",4).put("match","near"))
        try { JdReproductionAgent(session).executeStep(); fail("wrong search") }
        catch (e:CompareHold) { assertTrue(e.hint.contains("搜索列表")) }
        assertTrue(phone.actions.isEmpty())
    }

    private fun collapsed(phone:Results,store:Store,otherTab:Boolean=false):ComparePage {
        val origin=phone.page(store)
        val tiles=origin.nodes.filterNot { it.optString("text")=="综合" || it.optString("text").startsWith("搜索栏内容") }
        val row=listOf(node("全部",65,115), node("天猫",410,115).put("selected",otherTab),node("店铺",750,115))
        // Preserve the original parent references by appending tabs and hiding the old header.
        val keep=origin.nodes.map { if (it in tiles) it else node("",0,0) }
        return screen(store,origin.frame,*(keep+row).toTypedArray())
    }

    @Test fun taobaoScrollWithoutSortBarStillReadsTheSecondScreen()=runBlocking {
        val r=submitted(Store.TB)
        val results=Results(r.activeQuery)
        val phone=object:ComparePort by results {
            override suspend fun searchFrame(store:Store,immediate:Boolean)=
                if (results.pageIndex==0) results.page(store) else collapsed(results,store)
        }
        val session=ComparisonSession(r,phone,{ _,_->r.collectPlan("SCROLL","RANK") },{},{})
        TaobaoReproductionAgent(session).executeStep()
        assertEquals(CompareStep.RANK,r.step)
        assertEquals(4,r.cards.size)
        assertEquals(listOf(ReadAction.FORWARD),results.actions)
        assertFalse(r.platformMemory.awaitingBatch)
        assertFalse(collapsed(results,Store.JD).resultsHeader)
        assertFalse(collapsed(results,Store.TB,true).resultsHeader)
        assertFalse(SearchHeader.available(collapsed(results,Store.TB),true))
    }

    @Test fun taobaoPausedAfterScrollRevealsHeaderOnceAndNeverSubmitsAgain()=runBlocking {
        for (case in listOf("same","changed","stillHidden","unbound")) {
            val r=submitted(Store.TB)
            val results=Results(if(case=="changed") "另一个词" else r.activeQuery)
            var hidden=true
            val phone=object:ComparePort by results {
                override suspend fun searchFrame(store:Store,immediate:Boolean)=
                    if (hidden) collapsed(results,store) else results.page(store)
                override suspend fun act(site:Store,old:ComparePage,op:ReadAction,n:JSONObject?,q:String):Boolean {
                    assertEquals(ReadAction.BACKWARD,op)
                    assertEquals(r.activeQuery,q)
                    assertNotNull(old.rebind(old,requireNotNull(n),op,q))
                    results.actions+=op
                    hidden=case=="stillHidden"
                    return true
                }
            }
            val session=ComparisonSession(r,phone,{ _,_->error("no new search or blind planning") },{},{})
            session.readBatch(Results(r.activeQuery).page(Store.TB),1,1)
            r.step=CompareStep.COLLECT
            r.platformMemory.apply {
                scrolls=1
                screens=1
                awaitingBatch=true
                taobaoScrollWindow=if (case=="unbound") 99 else 1
            }
            val agent=TaobaoReproductionAgent(session)
            try { agent.executeStep();assertEquals("same",case);assertEquals(CompareStep.RANK,r.step) }
            catch (e:CompareHold) {
                assertTrue(case in setOf("unbound","stillHidden"))
                assertEquals("taobao_header_hidden",e.observation)
                try { agent.executeStep();fail("did not preserve reveal limit") }
                catch (again:CompareHold) { assertEquals("taobao_header_hidden",again.observation) }
            }
            catch (e:CompareExit) { assertEquals("changed",case) }
            assertEquals(if (case=="unbound") emptyList() else listOf(ReadAction.BACKWARD),results.actions)
            assertEquals(2,r.cards.size)
        }
    }
}
