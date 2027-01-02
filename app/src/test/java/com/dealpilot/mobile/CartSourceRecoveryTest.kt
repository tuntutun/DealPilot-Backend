package com.dealpilot.mobile

import kotlin.math.abs
import kotlinx.coroutines.runBlocking
import org.json.JSONObject
import org.junit.Assert.*
import org.junit.Test

/** D001 787913 / 0763cc. Same visible item, two different OCR ends and one grey chevron. */
class CartSourceRecoveryTest {
    private val title=Cell("新年焕新小佩全自动猫厕所max3",Box(478,673,1098,710))
    private val short=Cell("【爆款新升级MAX3】砂舱大升级",Box(503,748,1080,785))
    private val long=Cell(short.text+"「.",Box(503,748,1130,785))
    private val arrow=Cell(">",Box(1177,757,1191,780))
    private val mark=Cell("",Box(66,766,128,828),true)
    private fun cells(spec:Cell,qty:Int=1)=listOf(title,spec,arrow,mark,
        Cell("结算($qty)",Box(962,2442,1116,2491)),Cell("合计：￥1014",Box(399,2430,788,2490)))

    private fun detect(spec:Cell,down:Boolean=false,ink:Int=0x888888)=CartSpecArrow.find(1280,2772,spec.rect) { x,y ->
        val dy=abs(if (down) x-1184 else y-768)
        val dx=if (down) y-768 else x-1184
        if (dy<=11 && abs(dx-(5-dy))<=1) ink else 0xffffff
    }

    private fun scene(site:Store,items:List<Cell>)=CartScene.prepare(site,1,1280,2772,items,
        { detect(it,site==Store.JD) },{ byteArrayOf(1) })
    private fun decide(s:CartScene,action:String)=JSONObject().put("action",action)
        .put("mark",s.parts.indexOfFirst { it.cell==mark }+1)
        .put("title",s.parts.indexOfFirst { it.cell==title }+1)
        .put("spec",s.parts.indexOfFirst { it.cell==short || it.cell==long }+1)

    @Test fun longSummaryKeepsItsRealArrowAndOnlyTheModelChoosesToOpenIt() {
        for (site in Store.entries) for (spec in listOf(short,long)) {
            val items=cells(spec)
            val s=scene(site,items)
            val first=requireNotNull(s.choice(decide(s,"READ_ROW"),rowRead=true))
            assertTrue(first.openable && first.readOnly)
            assertTrue(first.bind(1280,2772,items) { error("no arrow needed") }.summaryOnly)
            val opened=requireNotNull(s.choice(decide(s,"OPEN_SPEC"),rowRead=true))
            val row=opened.bind(1280,2772,items) { detect(it,site==Store.JD) }
            assertEquals(1184,row.arrow.x)
            assertEquals(1,row.qty)
            assertNull(s.choice(decide(s,"OPEN_SPEC"),rowRead=true,returnCheck=true))
        }
    }

    @Test fun greyPixelsAndAnUnobstructedPathAreRequired() {
        assertNull(detect(short,ink=0xff3000))
        assertNull(detect(short,ink=0xffffff))
        val shifted=short.copy(rect=Box(753,748,1080,785))
        assertNull(detect(shifted))
        assertFalse(CartSpecArrow.aligned(1280,shifted,arrow.rect,cells(shifted)))
        assertFalse(CartSpecArrow.aligned(1280,short,Box(1177,900,1191,923),cells(short)))
        for (text in listOf("￥1014","优惠","删除","2")) {
            val items=cells(short)+Cell(text,Box(1088,748,1176,785))
            val s=scene(Store.TB,items)
            assertNull(s.choice(decide(s,"OPEN_SPEC")))
            assertFalse(requireNotNull(s.choice(decide(s,"READ_ROW"),rowRead=true)).openable)
            val old=CartFocus(Store.TB,1,title.text,short.text,false,true)
            try { old.bind(1280,2772,items) { arrow.rect }; fail("crossed $text") }
            catch (e:CompareHold) { assertEquals("focus_region",e.observation) }
        }
    }

    private inner class Reader(val flow:CartReadFlow,var after:List<Cell>):CartReadPort {
        var taps=0
        var backs=0
        var views=0
        override suspend fun stableRow(site:Store,saved:SkuRow?,entry:ComparePage?):CartFrame {
            val items=if (saved==null) cells(long) else after
            val focus=requireNotNull(flow.focused(site))
            val row=focus.bind(1280,2772,items) {
                check(backs==0)
                detect(it,site==Store.JD)
            }
            return CartFrame(sampleCart(site,1),row,row,byteArrayOf(1),emptyList())
        }
        override suspend fun openCartVisit(site:Store,frame:CartFrame,kind:CartVisit,sent:()->Unit) {
            taps++
            sent()
        }
        override suspend fun observeVisit(site:Store,kind:CartVisit,row:SkuRow):CartVisitRead {
            views++
            return CartVisitRead(sampleCart(site,2),options=OptionsRead(listOf(short.text),listOf(short.text),byteArrayOf(2)))
        }
        override suspend fun leaveVisit(site:Store,read:CartVisitRead,sent:()->Unit) {
            backs++
            sent()
        }
    }

    private val selection=JSONObject().put("item",title.text)
    private fun flow(site:Store)=CartReadFlow().apply {
        focus=CartFocus(site,1,title.text,long.text,false,true)
        sheetActions=true
        judge={ _,_-> SheetStep.Done(selection) }
    }

    @Test fun oneReadOnlyNominationKeepsTheOriginalSheetAndCountOnBothPlatforms() = runBlocking {
        for (site in Store.entries) {
            val flow=flow(site)
            val reader=Reader(flow,cells(short))
            var attempts=0
            flow.returnJudge={
                attempts++
                assertTrue(flow.returning(site))
                val s=scene(site,reader.after)
                s.choice(decide(s,"READ_ROW"),rowRead=true,returnCheck=true)
            }
            val result=flow.read(reader,site,{})
            assertSame(selection,result.selection)
            assertEquals(long.text,result.row.sku)
            assertEquals(1,result.row.qty)
            assertFalse(flow.pending(site))
            assertEquals(listOf(1,1,1,1),listOf(attempts,reader.taps,reader.views,reader.backs))
            val check=requireNotNull(flow.focus)
            assertTrue(check.returnCheck && check.readOnly && !check.openable)
            for (spec in listOf(short,long)) assertTrue(result.row.sameProduct(
                check.bind(1280,2772,cells(spec)) { error("must stay read-only") }))
        }
    }

    @Test fun failedReturnCannotLoopOrAcceptChangedEvidenceAndReselectDropsTheVisit() = runBlocking {
        for (case in listOf("unclear","qty","title","sku","extra","window","digit","suffix")) {
            val site=Store.TB
            val flow=flow(site)
            val reader=Reader(flow,when (case) {
                "qty" -> cells(short,2)
                "extra" -> cells(short)+Cell("",Box(66,1250,128,1312),true)
                else -> cells(short)
            })
            var attempts=0
            flow.returnJudge={
                attempts++
                val next=CartFocus(site,1,title.text,short.text,true)
                when (case) {
                    "unclear" -> null
                    "title" -> next.copy(title=title.text+"Pro")
                    "sku" -> next.copy(summary=short.text+"白色")
                    "digit" -> next.copy(summary=short.text.replace("MAX3","MAX2"))
                    "suffix" -> next.copy(summary=short.text.dropLast(1))
                    "window" -> next.copy(window=2)
                    else -> next
                }
            }
            repeat(2) {
                try { flow.read(reader,site,{}); fail(case) } catch (_:CompareHold) {}
            }
            assertEquals(listOf(1,1,1,1),listOf(attempts,reader.taps,reader.views,reader.backs))
            assertTrue(flow.returning(site))
            flow.clear()
            assertFalse(flow.pending(site))
            assertNull(flow.focused(site))
        }
    }
}
