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

    @Test fun jd405GridOmitsThumbnailNoiseButRetainsRealSizesAndBindsTaps() {
        fun grid(tip:String,token:String,offset:Int=0)=frame(
            text("编号：10239387695877",358),text("数量 1",522),text(tip,601),
            text("颜色(9)",748),text(token,836),text("正品保证",914),text("售后无忧",981),
            Cell("IM4136-603",Box(90,1100,335,1148),selected=true),
            Cell("IM4136-405",Box(570,1100+offset,810,1148+offset)),
            text("尺码",1270),text("43",1400),text("L",1520))
        val first=grid("赠品甲","L7")
        val live=grid("赠品乙","C")
        assertEquals(listOf("IM4136-603","IM4136-405","43","L"),first.options.map { it.label })
        assertEquals(listOf("IM4136-603"),first.selected)
        assertTrue(first.sameScrollPosition(live))
        assertNotNull(VisualPicker.rebound(first,live,"IM4136-405"))
        assertNull(VisualPicker.rebound(first,grid("赠品乙","C",90),"IM4136-405"))
        val progress=JdPickerProgress()
        progress.rememberFirst(first)
        assertTrue(progress.atStart(live))
        assertFalse(progress.atStart(live.copy(sku="99999999")))
    }

    @Test fun dispenserMayReachTheAuditWithoutAnArticleOrSizeButNeverWithAnExtraService() {
        val fixed=frame(text("规格（2）",700),text("饮水机 2L",838,true),text("饮水机 3L",970),
            text("数量 1",1100),text("优选服务",1280),text("两年延保",1480))
        assertEquals(listOf("饮水机 2L"),fixed.selected)
        assertTrue(PickerEvidence.reviewable(listOf(fixed),1))
        assertFalse(PickerEvidence.reviewable(listOf(fixed),2))
        val extra=frame(text("规格（2）",700),text("饮水机 2L",838,true),text("优选服务",1280),text("两年延保",1480,true))
        assertFalse(PickerEvidence.reviewable(listOf(extra),1))
        assertFalse(PickerEvidence.informational(text("正品保证",770,true)))
        assertFalse(PickerEvidence.informational(text("升级版·售后无忧",790)))
    }
    @Test fun jdSeriesPositionIgnoresOnlyTheBannerForSwipesAndRecognizesTheOpeningOffset() {
        fun top(banner:String,y:Int=860,qty:Int=1,chosen:Boolean=true,back:Boolean=false):PickerFrame {
            val p=screen(Store.JD,1,node("",0,500,1000,1220)
                .put("verticalScroll",true).put("scrollBackward",back))
            val rows=listOf(text("编号：12345678900",357),text("数量 $qty",535),text(banner,677),
                text("更多系列",y),text("系列A",y+120,chosen),text("颜色 (23)",y+380),
                text("AB1234-100",y+488),add)
            return VisualPicker.frame(p,rows,byteArrayOf(4),true) { _,_ ->0 }
        }
        val first=top("赠品甲")
        val live=top("赠品乙",back=true)
        assertTrue(live.viewport.canGoUp)
        assertFalse(first.viewport.samePlace(live.viewport))
        assertTrue(first.sameScrollPosition(live))
        val progress=JdPickerProgress()
        assertFalse(progress.atStart(live))
        progress.rememberFirst(first)
        assertTrue(progress.atStart(live))
        for (changed in listOf(top("赠品乙",y=742),top("赠品乙",qty=2),top("赠品乙",chosen=false),
            live.copy(sku="22222222"))) {
            assertFalse(first.sameScrollPosition(changed))
            assertFalse(progress.atStart(changed))
        }
    }

    @Test fun jdResumeBindsTheSheetAndCountWithoutDecidingSourceIdentity() {
        val serial=text("编号：12345678900",357)
        val one=Cell("1",Box(430,550,495,605))
        val limit=Cell("限购1件",Box(650,550,850,605))
        val top=frame(serial,one,limit,text("更多系列",741),text("系列A",880,true),text("颜色 (23)",1050))
        val live=frame(serial,one,limit,text("AB1234-300绿",868,true),text("AB1234-301蓝",980))
        val progress=JdPickerProgress()
        val goal="AB1234-300"
        assertEquals(1,top.jd?.quantity)
        assertEquals(goal,live.jd?.article)
        assertNull(live.jd?.selectedSize)
        assertFalse(progress.resume(live,1))
        progress.rememberFirst(top)
        assertTrue(progress.atStart(top))
        assertFalse(progress.atStart(live))
        assertFalse(progress.resume(live,2))
        assertFalse(progress.resume(live.copy(sku="000000000"),1))
        val switched=ComparePage(screen(Store.JD,3).state.put("windowId",90),3)
        assertFalse(progress.resume(live.copy(page=switched),1))
        assertFalse(progress.resume(live.copy(group=GroupFrame(blocked=true)),1))
        assertFalse(progress.resume(live.copy(jd=live.jd!!.copy(series="系列B")),1))
        assertFalse(progress.resume(live.copy(jd=live.jd.copy(colors="颜色 (21)")),1))
        assertFalse(progress.resume(frame(serial,limit,text(goal,940,true)),1))
        assertTrue(progress.consistent(frame(serial,one,limit,text(goal,940)),1))
        assertTrue(progress.consistent(frame(serial,one,limit,text("AB1234-301蓝",940,true)),1))
        assertTrue(progress.resume(live,1))
        assertFalse(progress.resume(live,1))
        val sizes=frame(serial,one,limit,text("尺码",800),text("43",910),text("44.5",1040,true))
        assertEquals("44.5",sizes.jd?.selectedSize)
        assertTrue(progress.consistent(sizes,1))
        assertTrue(PickerEvidence.reviewable(listOf(top,live),1))
        val full=listOf(top,live,sizes)
        assertTrue(PickerEvidence.reviewable(full,1))
        assertFalse(PickerEvidence.reviewable(full,2))
        assertFalse(PickerEvidence.reviewable(full+sizes.copy(group=GroupFrame(ended=true,blocked=true)),1))
        val other=frame(serial,one,limit,text("AB1234-401",720),text("AB1234-402",810))
        assertEquals(false,PickerEvidence.series(listOf(other),goal))
        assertEquals(true,PickerEvidence.series(listOf(live,other),goal))
        assertEquals(false,PickerEvidence.series(listOf(live,other.copy(sku="00000000")),goal))
        progress.clear()
        assertFalse(progress.consistent(sizes,1))
        assertFalse(progress.atStart(top))
    }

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
