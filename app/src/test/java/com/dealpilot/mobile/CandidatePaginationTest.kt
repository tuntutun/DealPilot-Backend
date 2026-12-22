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
    private class Results:ComparePort {
        val actions=mutableListOf<ReadAction>()
        var pageIndex=0
        private var frame=0L
        override fun page(store:Store):ComparePage {
            val rows=mutableListOf(node("综合",32,182),node("",0,310,1000,1600)
                .put("verticalScroll",true).put("scrollForward",true).put("scrollBackward",true))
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
}
