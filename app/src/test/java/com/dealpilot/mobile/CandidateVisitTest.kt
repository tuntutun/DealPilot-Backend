package com.dealpilot.mobile

import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.runBlocking
import org.json.JSONArray
import org.json.JSONObject
import org.junit.Assert.*
import org.junit.Test

/** Synthetic b57e300bcc transition replay. The original eight card titles
 * were not retained. Rank 1 deliberately points at a non-first card ID. */
class CandidateVisitTest {
    private enum class Scene { LIST, MOVED, DETAIL, WRONG_SHEET, SHEET }

    private class Phone(val site:Store, val cancelAfter:ReadAction,
                        val title:String="测试跑鞋 X201",val shop:String=""):ComparePort {
        val task=CompareRun(if (site==Store.JD) Store.TB else Store.JD,site,CompareClock { 0L },emptyList(),0,true)
        val actions=mutableListOf<ReadAction>()
        val events=mutableListOf<String>()
        var scene=Scene.LIST
        private var frame=0L
        var visibleTitle=title
        var visibleShop=shop
        var ocrTitle=""
        var reads=0
        var rebindFailures=0
        var popup:ComparePage?=null
        val popupTurns=mutableListOf<JSONObject>()
        private val choices=ArrayDeque<String>()
        fun planPopup(vararg tools:String) {
            task.popupPlan=true
            choices.addAll(tools)
        }
        var closeWorks=true
        var onCapture:()->Unit={}
        var onFresh:()->Unit={}
        override suspend fun next(store:Store):ComparePage {
            onFresh()
            return page(store)
        }
        override suspend fun recoveryProduct(site:Store,p:ComparePage):ProductRead {
            reads++
            onCapture()
            val cells=if (ocrTitle.isEmpty()) emptyList() else listOf(Cell(ocrTitle,Box(20,350,850,420)))
            return ProductRead(byteArrayOf(42),listOf(ocrTitle),cells)
        }
        override fun encode(bytes:ByteArray)="photo"
        init {
            task.clock.switch()
            task.step=CompareStep.NEXT
            task.selection=JSONObject().put("name","测试跑鞋").put("item","X201").put("query","X201")
                .put("modelKnown",true).put("qty",1).put("unit","双").put("specs",JSONArray(listOf("43")))
            task.brief=SourceProduct.from(task)
            task.replay=CartReplay("off",false,object:ReplayJournal {
                override fun store(operation:String,site:Store,kind:String):Boolean = error("unexpected write")
                override fun clear(operation:String) = error("unexpected receipt")
            })
            val wanted=page(site).listings().single()
            for (id in 1..8) {
                val item=if (id==7) wanted else wanted.copy(title="其他商品 $id")
                task.cards[item.key]=Candidate(item,byteArrayOf())
            }
            task.order=listOf(7,1,2,3,4,5,6,8).map { JSONObject().put("id",it).put("match","same") }
        }

        override fun page(store:Store):ComparePage {
            assertEquals(site,store)
            popup?.let { return it }
            return when (scene) {
                Scene.LIST,Scene.MOVED -> screen(site,++frame,node("综合",32,180),
                    node("",20,320,900,480,true),
                    node(if (scene==Scene.LIST) title else "其他运动鞋 X503",60,400,520).put("parentRef","n1"),
                    node("￥599",120,570).put("parentRef","n1"),
                    node(shop,140,660,450).put("parentRef","n1"),
                    node("",0,310,1000,1600).put("verticalScroll",true)
                        .put("scrollForward",true).put("scrollBackward",true))
                Scene.DETAIL -> screen(site,++frame,node(visibleTitle,60,300,520),node(visibleShop,50,520,420),
                    node("选规格",120,650,780,90,true),node("加入购物车",240,1750,340,80,true))
                Scene.SHEET,Scene.WRONG_SHEET -> screen(site,++frame,
                    node(if (scene==Scene.SHEET) visibleTitle else "其他运动鞋 X503",60,300,520),
                    node(visibleShop,50,520,420),
                    node("尺码",50,790),node("43",100,870),node("加入购物车",240,1750,340,80,true))
            }
        }
        override suspend fun waitPage(store:Store,ready:(ComparePage)->Boolean) =
            page(store).also { assertTrue(ready(it)) }

        override suspend fun dispatchVisit(site:Store,old:ComparePage,op:ReadAction,node:JSONObject,
                                           accepted:()->Unit):Boolean {
            assertEquals(this.site,site)
            if (rebindFailures>0) {
                rebindFailures--
                throw CompareHold("卡片刷新","detail_rebind")
            }
            assertSame(if (op==ReadAction.DETAIL) old.listings().single().node else old.find(ReadAction.PANEL),node)
            actions+=op
            accepted() // Android accepted the click, then the animation wait was cancelled.
            if (op==cancelAfter) throw CancellationException("interrupted after dispatch")
            scene=if (op==ReadAction.PANEL) Scene.SHEET else Scene.DETAIL
            return true
        }

        // Recreate the platform agent after each pause. Only the run survives.
        var skips=0
        suspend fun nextStep() {
            task.pause=""
            val session=ComparisonSession(task,this,serve@{ fn,request ->
                if (fn=="compare_control") {
                    assertEquals("skip",request.getString("action"))
                    skips++
                    return@serve JSONObject().put("protocol",2).put("ok",true).put("task",task.id)
                        .put("revision",task.revision).put("calls",task.calls)
                }
                assertEquals("compare_vision",fn)
                assertEquals("popup",request.getString("stage"))
                assertEquals(0,request.getJSONArray("crops").length())
                val context=request.getJSONObject("context")
                assertEquals(7,context.getInt("candidate"))
                assertEquals("POPUP",context.getString("surface"))
                popupTurns+=context
                val choice=choices.removeFirst()
                JSONObject().put("protocol",2).put("ok",true).put("task",task.id)
                    .put("revision",task.revision).put("calls",task.calls+1)
                    .put("platformCalls",task.platformMemory.turns)
                    .put("assessment",if (choice=="STOP") "STOP" else "RECOVER")
                    .put("plan",JSONArray(choice.split(",")))
            },{},{ events+=it })
            val agent=if (site==Store.JD) JdReproductionAgent(session) else TaobaoReproductionAgent(session)
            assertNull(agent.executeStep())
        }

        suspend fun interrupted() {
            try { nextStep(); fail("dispatch must be interrupted") }
            catch (e:CancellationException) { assertEquals("interrupted after dispatch",e.message) }
            assertTrue(task.visit.detailSent)
            assertEquals(cancelAfter==ReadAction.PANEL,task.visit.panelSent)
            assertEquals(CompareStep.NEXT,task.step)
            task.pause="等待用户确认"
            task.revision++
        }

        suspend fun expectPending(reason:String="待核") {
            try { nextStep(); fail("unverified item advanced") }
            catch (end:CompareExit) {
                assertTrue(end.hint,end.hint.contains(reason))
                assertTrue(end.hint.contains("待核"))
                assertFalse(task.written)
                assertNull(task.replay!!.plan)
                assertEquals(0,task.visit.moves)
                assertEquals(0,task.index)
            }
        }

        suspend fun resumeAndHold():CompareHold {
            try { nextStep(); error("unexpectedly advanced") }
            catch (e:CompareHold) {
                assertEquals(CompareStep.NEXT,task.step)
                assertEquals(0,task.index)
                assertEquals(0,task.visit.moves)
                task.pause=e.hint
                return e
            }
        }

        override suspend fun act(site:Store, old:ComparePage, op:ReadAction, n:JSONObject?, q:String):Boolean {
            if (site==Store.TB && scene==Scene.MOVED && op==ReadAction.BACKWARD) {
                assertTrue(q.isNotBlank())
                assertEquals(task.activeQuery,q)
                assertSame(old.find(op),n)
                assertEquals(1,old.window)
                actions+=op
                scene=Scene.LIST
                return true
            }
            assertEquals(ReadAction.DISMISS_AD,op)
            assertSame(old.find(op),n)
            actions+=op
            if (closeWorks) popup=null
            return true
        }
        override suspend fun back(site:Store) = error("unexpected back")
        override suspend fun launch(store:Store) = error("unexpected launch")
        override suspend fun product(site:Store,p:ComparePage):ProductRead = error("unexpected product read")
        override suspend fun cards(site:Store,p:ComparePage,cards:List<Listing>):List<Candidate> = error("unexpected search")
        override suspend fun readCart(site:Store,p:ComparePage,target:CartTarget):Observation = error("unexpected cart read")
    }

    @Test fun b57e300bccBlockedCandidateStaysBlockedAfterUserReturnsToResults() = runBlocking {
        // A passed 安全验证 is no longer a permanent block (run d82fade8, tests below).
        for (activity in listOf("VideoLiveRoomActivity")) {
            val phone=Phone(Store.JD,ReadAction.DETAIL)
            phone.interrupted()
            val safety=ComparePlatformSafety()
            val stop=requireNotNull(safety.changed(Store.JD.pkg,activity))
            stop.rejectLanding(phone.task)
            safety.changed(Store.JD.pkg,"ProductListActivity")
            assertNull(safety.current(Store.JD))
            for (scene in listOf(Scene.LIST,Scene.MOVED,Scene.SHEET)) {
                phone.scene=scene
                assertEquals("visit_blocked",phone.resumeAndHold().observation)
            }
            assertEquals(listOf(ReadAction.DETAIL),phone.actions)
            assertEquals(1,phone.events.count { it.startsWith("candidate_dispatch id=7 rank=1 op=detail") })
        }
    }

    private suspend fun passedCheck(scene:Scene):Phone {
        val phone=Phone(Store.JD,ReadAction.DETAIL,"男子运动训练篮球鞋 IM4136-501 43","超级店运动官方旗舰店")
        phone.visibleTitle="篮球鞋新款 IM4136 501"
        phone.visibleShop="运动官方旗舰店"
        phone.interrupted()
        val safety=ComparePlatformSafety()
        requireNotNull(safety.changed(Store.JD.pkg,"JDRiskHandleActivity")).rejectLanding(phone.task)
        assertTrue(phone.task.visit.checkBlocked)
        // The user passed the check; resume is only offered once JD is back on a shopping page.
        safety.changed(Store.JD.pkg,if (scene==Scene.DETAIL) "ProductDetailActivity" else "ProductListActivity")
        assertNull(safety.current(Store.JD))
        phone.scene=scene
        return phone
    }

    @Test fun d82fade8PassedCheckOnTheProductPageContinuesWithoutTappingTheCardAgain() = runBlocking {
        val phone=passedCheck(Scene.DETAIL)
        phone.nextStep()
        assertEquals(CompareStep.PANEL,phone.task.step)
        assertEquals(listOf(ReadAction.DETAIL,ReadAction.PANEL),phone.actions)
        assertEquals(1,phone.events.count { it.startsWith("candidate_dispatch id=7 rank=1 op=detail") })
        assertTrue(phone.events.any { it.startsWith("visit_resumed after_check id=7") })
        assertEquals(0,phone.skips)
    }

    @Test fun d82fade8PassedCheckBackOnTheListMovesToTheNextCandidate() = runBlocking {
        for (scene in listOf(Scene.LIST,Scene.MOVED)) {
            val phone=passedCheck(scene)
            phone.nextStep()
            assertEquals(1,phone.skips)
            assertEquals(1,phone.task.index)
            assertEquals(listOf(ReadAction.DETAIL),phone.actions)
            assertTrue(phone.events.any { it.startsWith("visit_skipped after_check id=7") })
        }
    }

    @Test fun d82fade8AnOpenSheetAfterTheCheckStaysBlocked() = runBlocking {
        val phone=passedCheck(Scene.SHEET)
        assertEquals("visit_blocked",phone.resumeAndHold().observation)
        assertEquals(listOf(ReadAction.DETAIL),phone.actions)
    }

    @Test fun interruptedDetailOrPanelCanOnlyResumeByReadingTheMatchingSheet() = runBlocking {
        for (site in Store.entries) for (op in listOf(ReadAction.DETAIL,ReadAction.PANEL)) {
            val phone=Phone(site,op)
            phone.interrupted()
            for (scene in listOf(Scene.LIST,Scene.MOVED,Scene.DETAIL,Scene.WRONG_SHEET)) {
                phone.scene=scene
                if (scene==Scene.LIST || scene==Scene.MOVED) phone.resumeAndHold() else phone.expectPending()
            }
            phone.scene=Scene.SHEET
            phone.nextStep()
            assertEquals(CompareStep.PANEL,phone.task.step)
            val expected=if (op==ReadAction.DETAIL) listOf(op) else listOf(ReadAction.DETAIL,op)
            assertEquals(expected,phone.actions)
            assertEquals(expected.size,phone.events.count { it.startsWith("candidate_dispatch ") })
            assertFalse(phone.task.written)
        }
    }

    @Test fun resumeAfterDetailWithChangedCopyOpensOnlyTheUnsentPanel() = runBlocking {
        for (site in Store.entries) {
            val phone=Phone(site,ReadAction.DETAIL,"男子运动训练篮球鞋 IM4136-501 43","超级店运动官方旗舰店")
            phone.interrupted()
            phone.scene=Scene.DETAIL
            phone.visibleTitle="篮球鞋新款 IM4136 501"
            phone.visibleShop="运动官方旗舰店"
            phone.nextStep()
            assertEquals(CompareStep.PANEL,phone.task.step)
            assertEquals(listOf(ReadAction.DETAIL,ReadAction.PANEL),phone.actions)
            assertEquals(0,phone.task.visit.moves)
            assertFalse(phone.task.written)
            // A second pause, now while reading the sheet, must rebind too.
            phone.task.revision++
            phone.scene=Scene.WRONG_SHEET
            phone.expectPending("型号不一致")
            assertEquals(0,phone.reads)
        }
    }

    @Test fun sentPanelCannotBeReplayedEvenWithStrongEvidence() = runBlocking {
        val phone=Phone(Store.JD,ReadAction.PANEL,"男子运动训练篮球鞋 IM4136-501 43","运动官方旗舰店")
        phone.interrupted()
        phone.scene=Scene.DETAIL
        phone.visibleTitle="新款 IM4136-501"
        phone.expectPending("规格入口已点过")
        assertEquals(0,phone.reads)
        phone.scene=Scene.SHEET
        phone.visibleTitle="运动训练篮球鞋 IM4136-501"
        phone.visibleShop=""
        phone.nextStep()
        assertEquals(CompareStep.PANEL,phone.task.step)
        assertEquals(listOf(ReadAction.DETAIL,ReadAction.PANEL),phone.actions)
    }

    @Test fun conflictingShopAmbiguousModelAndSimilarCodesNeverOpenAResumedPanel() = runBlocking {
        val phone=Phone(Store.JD,ReadAction.DETAIL,"男子运动训练篮球鞋 IM4136-501 43","运动官方旗舰店")
        phone.interrupted()
        phone.scene=Scene.DETAIL
        phone.visibleShop="另一家旗舰店"
        phone.expectPending("店铺不一致")
        assertEquals(0,phone.reads)
        phone.visibleShop=phone.shop
        for (label in listOf("IM4136","IM4136-5010","IM4136-100","IM4136-501 IM4136-100",
            "IM4136-501 Pro","适用 IM4136-501 鞋带","男子运动训练篮球鞋")) {
            phone.visibleTitle=label
            phone.expectPending()
        }
        assertEquals(listOf(ReadAction.DETAIL),phone.actions)
    }

    @Test fun missingTitleGetsOneVisualReadAndATerminalReasonWithoutAnotherClick()=runBlocking {
        for (site in Store.entries) {
            val phone=Phone(site,ReadAction.DETAIL)
            phone.interrupted()
            phone.scene=Scene.SHEET
            phone.visibleTitle="尺码"
            phone.expectPending("缺少可核对")
            assertEquals(1,phone.reads)
            assertEquals(3,phone.events.count { it.startsWith("candidate_resume ") })
            assertEquals(listOf(ReadAction.DETAIL),phone.actions)
        }
    }

    @Test fun settledTitleOrVisualTitleCanRebindButSwitchedWindowCannot()=runBlocking {
        for (site in Store.entries) for (scenario in listOf("settled","ocr","changed","replaced")) {
            val phone=Phone(site,ReadAction.DETAIL,"男子篮球训练跑鞋 IM4136-405 43","6年老店运动专营店")
            phone.interrupted()
            phone.scene=Scene.SHEET
            phone.visibleTitle="尺码"
            phone.visibleShop="运动专营店"
            phone.ocrTitle="男子篮球训练跑鞋 IM4136 405"
            var frames=0
            if (scenario=="settled") phone.onFresh={ if (++frames==2) phone.visibleTitle=phone.ocrTitle }
            if (scenario=="changed" || scenario=="replaced") {
                phone.onCapture={
                    if (scenario=="changed") phone.scene=Scene.LIST else phone.visibleTitle="另一双无型号鞋子"
                }
                assertEquals("candidate_window_changed",phone.resumeAndHold().observation)
            } else {
                phone.nextStep()
                assertEquals(CompareStep.PANEL,phone.task.step)
            }
            assertEquals(if (scenario=="settled") 0 else 1,phone.reads)
            assertEquals(listOf(ReadAction.DETAIL),phone.actions)
        }
    }

    @Test fun recommendationAndReviewTextCannotIdentifyAnUnknownProduct() {
        val phone=Phone(Store.JD,ReadAction.DETAIL)
        phone.scene=Scene.SHEET
        phone.visibleTitle="尺码"
        val p=phone.page(Store.JD)
        for (label in listOf("相似商品 4 件","图文详情","精选商品推荐","商品评价(121)","为你推荐更多")) {
            val lines=listOf(Cell(label,Box(30,400,300,450)),Cell(phone.title,Box(30,470,580,520)))
            assertEquals(CandidateBinding.Evidence.MISSING,CandidateBinding.inspect(
                phone.task.cards.values.elementAt(6).listing,p,lines))
        }
    }

    @Test fun visualProofFailureEndsOnlyForInsufficientEvidence()=runBlocking {
        for (issue in listOf("product_region","jd_verification","window_switch")) {
            val phone=Phone(Store.JD,ReadAction.DETAIL)
            phone.interrupted()
            phone.scene=Scene.SHEET
            phone.visibleTitle="尺码"
            phone.onCapture={ throw CompareHold("模拟中断",issue) }
            if (issue=="product_region") phone.expectPending("规格区域")
            else assertEquals(issue,phone.resumeAndHold().observation)
            assertEquals(listOf(ReadAction.DETAIL),phone.actions)
            assertEquals(1,phone.reads)
        }
    }

    @Test fun jdNumericItemIsComparedByTheModelBeforeThePanel()=runBlocking {
        for (choice in listOf("MATCH","UNCERTAIN","DIFFERENT","CHANGED")) {
            val phone=Phone(Store.JD,ReadAction.DETAIL,"卡骆驰暖棉鞋 215014 蓝 40 420元","官方旗舰店")
            phone.task.identityPlan=true
            phone.interrupted()
            phone.scene=Scene.SHEET
            phone.task.pause=""
            phone.visibleTitle="卡骆驰 215014"
            phone.ocrTitle="215014 深蓝色-410 40"
            val stages=mutableListOf<String>()
            val agent=JdReproductionAgent(ComparisonSession(phone.task,phone,{ method,req ->
                assertEquals("compare_vision",method)
                val stage=req.getString("stage")
                stages+=stage
                val context=req.getJSONObject("context")
                assertEquals(2,req.getJSONArray("crops").length())
                val result=when (stage) {
                    "page_identity" -> {
                        assertEquals(7,context.getInt("id"))
                        assertFalse(context.has("source"))
                        assertTrue(context.getBoolean("sheet"))
                        assertTrue(context.getJSONArray("visible").toString().contains("215014"))
                        if (choice=="CHANGED") phone.scene=Scene.WRONG_SHEET
                        JSONObject().put("verdict",if (choice=="CHANGED") "MATCH" else choice)
                    }
                    "panel" -> JSONObject().put("match","near").put("needsEvidence",true)
                        .put("item","215014").put("specs",JSONArray(listOf("43")))
                        .put("shop","官方旗舰店").put("optionIds",JSONArray())
                    else -> error(stage)
                }
                JSONObject().put("calls",2+stages.size).put("result",result)
            },{},{}))
            try {
                agent.executeStep()
                assertEquals("MATCH",choice)
                agent.executeStep()
                assertEquals(CompareStep.INVENTORY,phone.task.step)
                assertFalse(phone.task.replay!!.verified)
            } catch (e:CompareExit) {
                assertTrue(choice in listOf("DIFFERENT","UNCERTAIN"))
                assertNull(phone.task.replay!!.plan)
            } catch (e:CompareHold) {
                assertEquals("CHANGED",choice)
                assertEquals("identity_stale",e.observation)
            }
            assertEquals(if (choice=="MATCH") listOf("page_identity","panel") else listOf("page_identity"),stages)
            assertEquals(listOf(ReadAction.DETAIL),phone.actions)
            assertEquals(1,phone.reads)
            assertFalse(phone.task.written)
        }
    }

    private fun modal(label:String,x:Int=780)=screen(Store.JD,1,node("综合",30,100),
            node("",50,300,900,1050).put("className","Dialog"),
            node(label,125,450,420,70).put("parentRef","n1"),
            node("关闭",x,350,60,60,true).put("parentRef","n1"))

    @Test fun bothStoresRebindOnlyTheUnsentDetailAfterARowRefresh()=runBlocking {
        for (site in listOf(Store.JD,Store.TB)) {
            val phone=Phone(site,ReadAction.DETAIL).apply { rebindFailures=2 }
            phone.interrupted()
            assertEquals(listOf(ReadAction.DETAIL),phone.actions)
        }
    }

    @Test fun taobaoSeeksTheRankedCardWithItsQueryAndRebindsOnlyBeforeDispatch()=runBlocking {
        fun moved(window:Int)=Phone(Store.TB,ReadAction.DETAIL).apply {
            scene=Scene.MOVED
            val wanted=task.cards.values.elementAt(6)
            task.cards[wanted.listing.key]=wanted.copy(screen=1,resultWindow=window)
            rebindFailures=1
        }
        val phone=moved(1)
        phone.interrupted()
        assertEquals(listOf(ReadAction.BACKWARD,ReadAction.DETAIL),phone.actions)
        val changed=moved(2)
        assertEquals("results_window",changed.resumeAndHold().observation)
        assertTrue(changed.actions.isEmpty())
    }

    @Test fun jdResultPopupGetsOneVerifiedCloseAndUnsentCardCanRebind()=runBlocking {
        val phone=Phone(Store.JD,ReadAction.DETAIL).apply {
            popup=modal("广告"); rebindFailures=2; planPopup("WAIT","DISMISS_AD")
        }
        phone.interrupted()
        assertEquals(listOf(ReadAction.DISMISS_AD,ReadAction.DETAIL),phone.actions)
        val retry=phone.popupTurns.last()
        assertFalse(retry.getJSONArray("tools").toString().contains("WAIT"))
        assertEquals("UNCHANGED",retry.getJSONArray("history").getJSONObject(0).getString("outcome"))
        val stuck=Phone(Store.JD,ReadAction.DETAIL).apply {
            popup=modal("广告"); closeWorks=false; planPopup("DISMISS_AD","STOP","STOP")
        }
        repeat(2) { assertEquals("jd_popup_pending",stuck.resumeAndHold().observation) }
        for (ctx in stuck.popupTurns.drop(1)) {
            assertFalse(ctx.getJSONArray("tools").toString().contains("DISMISS_AD"))
            assertTrue(ctx.getJSONArray("history").toString().contains("UNCHANGED"))
        }
        assertEquals(listOf(ReadAction.DISMISS_AD),stuck.actions)
        for (label in listOf("授权","隐私协议","支付","确认订单")) {
            val protected=Phone(Store.JD,ReadAction.DETAIL).apply { popup=modal(label); planPopup() }
            protected.resumeAndHold()
            assertTrue(protected.popupTurns.isEmpty())
            assertTrue(protected.actions.isEmpty())
        }
        val changing=Phone(Store.JD,ReadAction.DETAIL).apply { rebindFailures=6 }
        assertEquals("results_unstable",changing.resumeAndHold().observation)
        assertTrue(changing.actions.isEmpty())
    }

    @Test fun popupCannotForceAnUnplannedTapOrReuseAStaleClose()=runBlocking {
        for (choice in listOf("STOP","DISMISS_AD,WAIT","TYPE","READ_SKU","legacy")) {
            val phone=Phone(Store.JD,ReadAction.DETAIL).apply {
                popup=modal("广告")
                if (choice!="legacy") planPopup(choice)
            }
            phone.resumeAndHold()
            assertTrue(choice,phone.actions.isEmpty())
        }
        val gone=Phone(Store.JD,ReadAction.DETAIL).apply {
            popup=modal("广告"); planPopup("DISMISS_AD"); onFresh={ popup=null }
        }
        gone.interrupted()
        assertEquals(listOf(ReadAction.DETAIL),gone.actions)
        for (replacement in listOf(modal("广告",500),modal("未知提示"),modal("新人福利"))) {
            val phone=Phone(Store.JD,ReadAction.DETAIL).apply {
                popup=modal("广告"); planPopup("DISMISS_AD","STOP"); onFresh={ popup=replacement }
            }
            assertEquals("jd_popup_pending",phone.resumeAndHold().observation)
            assertEquals(2,phone.popupTurns.size)
            assertTrue(phone.popupTurns.last().getJSONArray("history").toString().contains("CHANGED"))
            assertTrue(phone.actions.isEmpty())
        }
    }

    @Test fun popupStopsOnWindowChangeTakeoverOrBudgetWithoutTapping()=runBlocking {
        for (change in listOf("window","pause","revision","budget","unknown")) {
            val phone=Phone(Store.JD,ReadAction.DETAIL).apply {
                popup=modal(if (change=="unknown") "未知提示" else "广告")
                planPopup("DISMISS_AD")
                if (change=="budget") task.platformMemory.turns=5
                onFresh={
                    when (change) {
                        "window" -> popup=ComparePage(popup!!.state.put("windowId",2),2)
                        "revision" -> task.revision++
                        "pause" -> task.interrupted=true
                        else -> Unit
                    }
                }
            }
            phone.resumeAndHold()
            assertTrue(change,phone.actions.isEmpty())
            if (change=="budget") assertTrue(phone.popupTurns.isEmpty())
            if (change=="unknown") assertFalse(phone.popupTurns.single().toString().contains("未知提示"))
        }
    }

    @Test fun priceRefreshRequiresOneUniqueSameShopAndItem() {
        val card=Listing("店铺粉丝12万官方旗舰店","卡骆驰暖棉鞋 215014 蓝 40 420元,360元,PLUS价",JSONObject())
        val fresh=card.copy(shop="官方旗舰店",title="卡骆驰暖棉鞋 215014 蓝 40 421元,次日达")
        assertSame(fresh,CandidateBinding.refreshedCard(card,listOf(fresh)))
        assertNull(CandidateBinding.refreshedCard(card,listOf(fresh,fresh.copy())))
        assertNull(CandidateBinding.refreshedCard(card,listOf(fresh.copy(shop="其他专卖店"))))
        assertNull(CandidateBinding.refreshedCard(card,listOf(fresh.copy(title=fresh.title.replace("215014","215015")))))
    }

    @Test fun nativeSkuDialogStaysOpenAndAnOverlaidDialogStillBlocks() {
        val sku=screen(Store.JD,1,node("",0,340,1000,1660).put("className","SkuDialog"),
            node("尺码",100,680).put("parentRef","n0"),
            node("数量",100,1380).put("parentRef","n0"),
            node("加入购物车",100,1700,700,100,true).put("parentRef","n0"))
        assertTrue(sku.sheet)
        assertFalse(ComparePopup.blocking(sku))
        assertNull(sku.find(ReadAction.DISMISS_AD))
        val other=node("",60,300,820,850).put("className","Dialog").put("ref","another")
        sku.state.getJSONArray("targets").put(other)
        val covered=ComparePage(sku.state,2)
        assertTrue(ComparePopup.blocking(covered))
        assertNull(covered.find(ReadAction.DISMISS_AD))
    }

    @Test fun recoveredSheetReusesVerifiedImageForExactlyOnePanelRequest()=runBlocking {
        val phone=Phone(Store.JD,ReadAction.DETAIL,"男子篮球训练跑鞋 IM4136-405 43","6年老店运动专营店")
        phone.interrupted()
        phone.scene=Scene.SHEET
        phone.task.pause=""
        phone.visibleTitle="尺码"
        phone.visibleShop="运动专营店"
        phone.ocrTitle="男子篮球训练跑鞋 IM4136 405"
        var calls=0
        val progress=mutableListOf<String>()
        val agent=JdReproductionAgent(ComparisonSession(phone.task,phone,{ method,req ->
            assertEquals("compare_vision",method)
            assertEquals("panel",req.getString("stage"))
            assertEquals("photo",req.getJSONArray("crops").getString(1))
            assertTrue(req.getJSONObject("context").getJSONArray("visible").toString().contains("IM4136"))
            calls++
            JSONObject().put("calls",3).put("result",JSONObject().put("match","same")
                .put("item","IM4136-405").put("shop","运动专营店").put("specs",JSONArray(listOf("43")))
                .put("needsEvidence",true).put("optionIds",JSONArray()))
        },{ progress+=it },{}))
        assertNull(agent.executeStep())
        assertNull(agent.executeStep())
        assertEquals(CompareStep.INVENTORY,phone.task.step)
        assertTrue(progress.any { "核对规格" in it && "目标 X201 43 1双" in it })
        assertFalse(phone.task.replay!!.verified)
        assertEquals(1,calls)
        assertEquals(1,phone.reads)
        assertEquals(listOf(ReadAction.DETAIL),phone.actions)
        assertFalse(phone.task.written)
    }
}
