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
            assertSame(if (op==ReadAction.DETAIL) old.listings().single().node else old.find(ReadAction.PANEL),node)
            actions+=op
            accepted() // Android accepted the click, then the animation wait was cancelled.
            if (op==cancelAfter) throw CancellationException("interrupted after dispatch")
            scene=if (op==ReadAction.PANEL) Scene.SHEET else Scene.DETAIL
            return true
        }

        // Recreate the platform agent after each pause. Only the run survives.
        suspend fun nextStep() {
            task.pause=""
            val session=ComparisonSession(task,this,{ _,_ -> error("unexpected RPC") },{},{ events+=it })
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

        override suspend fun act(site:Store, old:ComparePage, op:ReadAction, n:JSONObject?, q:String):Boolean =
            error("unexpected action $op")
        override suspend fun back(site:Store) = error("unexpected back")
        override suspend fun launch(store:Store) = error("unexpected launch")
        override suspend fun product(site:Store,p:ComparePage):ProductRead = error("unexpected product read")
        override suspend fun cards(site:Store,p:ComparePage,cards:List<Listing>):List<Candidate> = error("unexpected search")
        override suspend fun readCart(site:Store,p:ComparePage,target:CartTarget):Observation = error("unexpected cart read")
    }

    @Test fun b57e300bccBlockedCandidateStaysBlockedAfterUserReturnsToResults() = runBlocking {
        for (activity in listOf("VideoLiveRoomActivity","JDRiskHandleActivity")) {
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

    @Test fun interruptedDetailOrPanelCanOnlyResumeByReadingTheMatchingSheet() = runBlocking {
        for (site in Store.entries) for (op in listOf(ReadAction.DETAIL,ReadAction.PANEL)) {
            val phone=Phone(site,op)
            phone.interrupted()
            for (scene in listOf(Scene.LIST,Scene.MOVED,Scene.DETAIL,Scene.WRONG_SHEET)) {
                phone.scene=scene
                phone.resumeAndHold()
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
            try { phone.nextStep(); fail("wrong item reached panel read") }
            catch (e:CompareHold) { assertEquals("candidate_unbound",e.observation) }
        }
    }

    @Test fun sentPanelCannotBeReplayedEvenWithStrongEvidence() = runBlocking {
        val phone=Phone(Store.JD,ReadAction.PANEL,"男子运动训练篮球鞋 IM4136-501 43","运动官方旗舰店")
        phone.interrupted()
        phone.scene=Scene.DETAIL
        phone.visibleTitle="新款 IM4136-501"
        repeat(6) { assertEquals("panel_sent",phone.resumeAndHold().observation) }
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
        assertEquals("candidate_unbound",phone.resumeAndHold().observation)
        phone.visibleShop=phone.shop
        for (label in listOf("IM4136","IM4136-5010","IM4136-100","IM4136-501 IM4136-100",
            "IM4136-501 Pro","适用 IM4136-501 鞋带","男子运动训练篮球鞋")) {
            phone.visibleTitle=label
            assertEquals("candidate_unbound",phone.resumeAndHold().observation)
        }
        assertEquals(listOf(ReadAction.DETAIL),phone.actions)
    }
}
