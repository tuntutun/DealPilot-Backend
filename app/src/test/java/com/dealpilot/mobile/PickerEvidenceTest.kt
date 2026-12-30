package com.dealpilot.mobile

import org.junit.Assert.*
import org.junit.Test
import org.json.JSONObject
import org.json.JSONArray

class PickerEvidenceTest {
    private fun text(value:String,y:Int,selected:Boolean=false)=Cell(value,Box(80,y,640,y+52),selected=selected)
    private val add=text("加入购物车",1790)
    private fun frame(vararg rows:Cell)=VisualPicker.frame(screen(Store.JD,1),rows.toList()+add,
        byteArrayOf(4),true) { _,_ ->0 }
    @Test fun earlierSizesAndAnotherSeriesCannotProveTargetStock() {
        val series=frame(text("更多系列",560),text("IM4136-100",660,true),text("IM4136-501",760),
            text("颜色 (1)",880),text("100白黑",980,true))
        val sizes=frame(text("尺码",750),text("39 无货",840),text("41",950,true))
        assertEquals(listOf("IM4136-100","IM4136-501","100白黑"),series.options.map { it.label })
        assertEquals(false,PickerEvidence.series(listOf(series,sizes),"IM4136-501"))
        assertNull(PickerEvidence.series(listOf(sizes),"IM4136-501"))
        val after=frame(text("款号",560),text("IM4136-100",660),text("IM4136-501",760,true))
        assertEquals(true,PickerEvidence.series(listOf(after,sizes),"IM4136-501"))
        assertNotNull(VisualPicker.rebound(series,series,"IM4136-501"))
        assertNull(VisualPicker.rebound(series,sizes,"IM4136-501"))
    }
    @Test fun overlappingNineBundlesMayGoToReviewButServicesAndPricesAreNotTargets() {
        val first=frame(text("更多系列",542),text("喂食器+饮水机",620,true),text("规格 (9)",710),
            *(1..5).map { text("组合第${it}代 ￥99.99",740+it*99) }.toTypedArray())
        val last=frame(*(3..9).map { text("组合第${it}代 ￥99.99",550+it*90,it==9) }.toTypedArray(),
            text("优选服务",1490),text("两年延保",1590))
        assertEquals(7,last.options.size)
        assertEquals("组合第9代",last.selected.single())
        assertEquals(9,PickerEvidence.complete(listOf(first,last)))
        assertNull(PickerEvidence.complete(listOf(last)))
        assertNull(PickerEvidence.complete(listOf(first,last.copy(unavailable=true))))
        for (g in listOf(last.group.copy(ended=false),last.group.copy(blocked=true),
            last.group.copy(labels=last.group.labels.dropLast(1)))) {
            assertNull(PickerEvidence.complete(listOf(first,last.copy(group=g))))
        }
    }
    @Test fun rejectFlatPlaceholderAndRecognizeOnlyUnambiguousArticles() {
        assertTrue(PickerEvidence.placeholder(Box(0,0,490,500)) { _,_-> 0xe9e9e9 })
        assertFalse(PickerEvidence.placeholder(Box(0,0,490,500)) { x,_-> if(x>55) 0x222222 else 0xffffff })
        assertEquals(listOf("IM4136-501"),PickerEvidence.codes("鞋 IM4136-501 君王紫 im4136-501"))
        assertTrue(PickerEvidence.codes("39 码 2026-12-29").isEmpty())
    }
    @Test fun supplementalArticlePassKeepsTheSourceAndBudgetWithoutReusingAnySubmission() {
        val r=CompareRun(Store.TB,Store.JD,CompareClock { 1000L },emptyList(),1,true)
        r.selection=JSONObject().put("name","跑鞋").put("item","IM4136").put("query","跑鞋")
            .put("specs",JSONArray(listOf("IM4136-501","39"))).put("qty",1)
        r.brief=SourceProduct.from(r)
        r.step=CompareStep.RANK
        r.replay=CartReplay("off",false,object:ReplayJournal {
            override fun store(operation:String,site:Store,kind:String):Boolean=error("unexpected write")
            override fun clear(operation:String)=error("unexpected write")
        })
        r.platformMemory.turns=2
        r.platformMemory.screens=3
        r.searchState.submitted=true
        r.refineSearch("IM4136-501")
        assertEquals(CompareStep.OPEN,r.step)
        assertEquals(2,r.platformMemory.turns)
        assertEquals(0,r.platformMemory.screens)
        assertFalse(r.searchState.submitted)
        assertEquals("跑鞋",r.brief!!.evidence().getString("query"))
        assertEquals("IM4136-501",r.activeQuery)
        r.step=CompareStep.RANK
        assertThrows(CompareHold::class.java) { r.refineSearch("IM4136-501") }
    }
}
