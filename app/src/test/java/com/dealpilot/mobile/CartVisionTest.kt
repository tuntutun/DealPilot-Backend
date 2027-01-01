package com.dealpilot.mobile

import kotlinx.coroutines.runBlocking
import org.json.JSONObject
import org.junit.Assert.*
import org.junit.Test

class CartVisionTest {
    private val arrow=Box(611,470,626,478)
    @Test fun compactJdSummaryRequiresModelNominationAndAFreshSingleCheckedRow() {
        val shop="耐克（NIKE）京东自营旗舰店"
        val title="耐克NIKE男子篮球鞋 JA 4 EP减震"
        val sku="IM4136-405，42"
        val wanted=CartTarget(shop,"IM4136-405",listOf("颜色分类：IM4136-405","鞋码：42"),1)
        fun page(line:String=sku,name:String=title,header:String=shop,checked:Boolean=true,count:Int=1):ComparePage {
            val p=sampleCart(Store.JD,1,count=count,qty=1,selected=checked,sku=line)
            p.nodes[1].put("text",header)
            p.nodes[2].put("text",name)
            return ComparePage(p.state,2)
        }
        fun nominate(p:ComparePage,site:Store=Store.JD,target:CartTarget=wanted):CartRowFocus? {
            val scene=CartScene.prepare(site,p.window,p.width,p.height,p.cells,true,{ null },{ byteArrayOf(1) })
            fun id(top:Int)=scene.parts.indexOfFirst { it.cell.rect.top==top }+1
            return scene.targetChoice(JSONObject().put("action","FOUND").put("mark",id(451))
                .put("shop",id(256)).put("title",id(370)).put("spec",id(452)),target)
        }
        val p=page()
        val focus=requireNotNull(nominate(p))
        fun read(cells:List<Cell>)=focus.bind(p.width,p.height,cells,wanted)
        val mark=requireNotNull(read(p.cells)?.mark)
        assertTrue(mark.checked && mark.row.summaryOnly)
        assertTrue(focus.matchesCheckedSku(Store.JD,wanted,mark.row))
        assertFalse(wanted.owns(mark.row))
        assertFalse(wanted.matches(listOf(title,sku)))
        assertFalse(CartRowFocus(Store.JD,p.window,shop,title,sku).matchesCheckedSku(Store.JD,wanted,mark.row))
        assertFalse(focus.matchesCheckedSku(Store.TB,wanted,mark.row))
        assertFalse(focus.matchesCheckedSku(Store.JD,wanted,mark.row.copy(title=title+" 其他款")))
        assertNull(nominate(p,Store.TB))
        assertNull(nominate(page(checked=false,count=0)))
        assertNull(nominate(page(header="其他旗舰店")))
        assertNull(nominate(page(name="其他品牌篮球鞋")))
        assertNull(nominate(page(name=title+" IM4136-406")))
        assertNull(nominate(p,target=wanted.copy(specs=wanted.specs+"尺码：43")))
        for (line in listOf("IM4136-405，42.5","IM4136-405，142","IM4136-405，42，43",
                "IM4136-40542","IM4136-405，4，2","IM4136-4050，42","XIM4136-405，42","IM4136-405")) {
            assertNull(line,nominate(page(line)))
            assertNull(line,read(page(line).cells))
        }
        assertNull(read(page(checked=false,count=0).cells))
        assertNull(read(page(count=2).cells))
        assertNull(read(p.cells+Cell("",Box(45,810,105,875),checked=true)))
    }

    @Test fun nominatedRowCanLackAnArrowButNeedsLocalShopSkuCheckboxAndFooter() {
        for (site in listOf(Store.TB,Store.JD)) {
            val target=CartTarget("跑鞋旗舰店","X201",listOf("曜石黑","EU42"),2)
            val p=sampleCart(site,1,count=0,qty=9,selected=false)
            val focus=CartRowFocus(site,p.window,"跑鞋旗舰店","运动鞋 X201","曜石黑 EU42")
            fun read(cells:List<Cell>)=focus.bind(1000,2000,cells,target)
            val mark=requireNotNull(read(p.cells)?.mark)
            assertFalse(mark.checked)
            assertEquals(0,mark.row.qty)
            assertTrue(mark.row.summaryOnly)
            assertEquals(2,read(sampleCart(site,2,count=2,qty=9).cells)?.mark?.row?.qty)
            assertNull(read(p.cells.filterNot { it.text.contains("结算") }))
            assertNull(read(p.cells.filterNot { it.text.contains("旗舰店") }))
            assertNull(read(p.cells.filterNot { it.checked!=null }))
            assertNull(read(p.cells+Cell("",Box(45,420,105,475),checked=false)))
            assertNull(read(p.cells+Cell("",Box(45,810,105,875),checked=true)))
            assertNull(read(sampleCart(site,3,sku="曜石黑 EU43").cells))
            assertNotEquals(focus.stamp(mark.row) { _,_ -> 0 },focus.stamp(mark.row) { _,_ -> 1 })
        }
    }
    private fun scene(p:ComparePage,hasArrow:Boolean=true)=CartScene.prepare(
        Store.entries.single { it.pkg==p.pkg },p.window,p.width,p.height,p.cells,
        { if (hasArrow && it.rect.top==452) arrow else null },{ byteArrayOf(7) })

    private fun resolve(s:CartScene,read:Boolean=false):JSONObject {
        val cells=s.context(1).getJSONArray("cells").objects()
        fun id(where:(JSONObject)->Boolean)=cells.last(where).getInt("id")
        return JSONObject().put("action",if (read) "READ_ROW" else "OPEN_SPEC")
            .put("mark",id { it.getString("kind")=="checked" })
            .put("title",id { it.getString("text").contains("X201") || it.getString("text").contains("小米") })
            .put("spec",id { it.getString("text").contains("EU42") || it.getString("text").contains("256GB") })
    }

    @Test fun promotionTextOrCrossingTheOldVerticalCutoffDoesNotPreventReading() {
        for (before in listOf("国家补贴 小米手机","国家补贴 运动鞋 X201")) {
            val p=sampleCart(Store.JD,1,sku=if (before.contains("小米")) "蓝色 256GB" else "曜石黑 EU42")
            p.nodes[2].put("text",before)
            val rect=p.nodes[5].getJSONObject("bounds")
            rect.put("top",565).put("bottom",613)
            val list=p.state.getJSONArray("targets")
            list.put(node("",48,258,54,50).put("ref","shop").put("checked",true))
            list.put(node("送至地址 13800001111",420,800).put("ref","secret"))
            val changed=ComparePage(p.state,2)
            val s=scene(changed)
            val ctx=s.context(1).toString()
            assertFalse(ctx.contains("13800001111"))
            assertEquals(2,s.parts.count { it.cell.checked==true })
            val focus=requireNotNull(s.choice(resolve(s)))
            val row=focus.bind(1000,2000,changed.cells) { arrow }
            assertEquals(before,row.title)
            assertEquals("跑鞋旗舰店",row.shop)
            assertEquals(2,row.qty)
            assertEquals(arrow,row.arrow)
            assertEquals(119800L,row.total)
            val shifted=changed.cells.map { c ->
                val b=c.rect
                if (c.y<1000) c.copy(rect=Box(b.left,b.top+100,b.right,b.bottom+100)) else c
            }
            assertEquals(arrow.y+100,focus.bind(1000,2000,shifted) {
                Box(611,570,626,578)
            }.arrow.y)
        }
    }

    @Test fun onlyTheCheckoutButtonSuppliesCountOnBothPlatforms() {
        for (site in listOf(Store.JD,Store.TB)) {
            val p=sampleCart(site,1,count=3,qty=1)
            val s=scene(p)
            assertFalse(s.context(1).has("count"))
            val focus=requireNotNull(s.choice(resolve(s)))
            val without=p.cells.filterNot { it.text=="×1" }
            for (cells in listOf(p.cells,without,without+Cell("2",Box(803,553,853,620)),
                    without+Cell("×201",Box(805,553,920,620)))) {
                assertEquals(3,focus.bind(1000,2000,cells) { arrow }.qty)
            }
            val missing=p.cells.filterNot { "结算" in it.text }
            for (cells in listOf(missing,missing+Cell("结算(7)",Box(700,305,952,390)),
                    sampleCart(site,2,count=0).cells,p.cells+Cell("结算(4)",Box(730,1760,920,1840)))) {
                try { focus.bind(1000,2000,cells) { arrow }; fail("unbound count") }
                catch (e:CompareHold) { assertTrue(e.observation.startsWith("footer_")) }
            }
        }
    }

    @Test fun observationCannotBindAnUnrelatedOrChangedLine() {
        val p=sampleCart(Store.JD,1)
        val s=scene(p)
        assertNull(s.choice(resolve(s).put("spec",0)))
        assertNull(s.choice(resolve(s).put("action","ADD")))
        assertNull(s.choice(resolve(s).put("qty",1)))
        assertNull(s.choice(resolve(s,true)))
        val focus=requireNotNull(s.choice(resolve(s)))
        for (cells in listOf(sampleCart(Store.JD,3,selected=false).cells,
                p.cells+Cell("",Box(48,800,98,850),true),sampleCart(Store.JD,4,sku="白色 EU41").cells)) {
            try { focus.bind(1000,2000,cells) { arrow }; fail("changed evidence") }
            catch (e:CompareHold) { assertTrue(e.observation.startsWith("focus_")) }
        }
    }

    @Test fun absentArrowOnlyReadsAnIndependentSummaryAndNeverTapsTheRow() = runBlocking {
        val p=sampleCart(Store.JD,1)
        val s=scene(p,false)
        assertNull(s.choice(resolve(s)))
        val focus=requireNotNull(s.choice(resolve(s,true)))
        val row=focus.bind(1000,2000,p.cells) { null }
        val port=object:CartReadPort {
            var calls=0
            override suspend fun stableRow(site:Store,saved:SkuRow?,entry:ComparePage?)=
                CartFrame(p,row,row,byteArrayOf((++calls).toByte()),emptyList())
            override suspend fun openCartVisit(site:Store,frame:CartFrame,kind:CartVisit,sent:()->Unit):Unit=error("tap")
            override suspend fun observeVisit(site:Store,kind:CartVisit,row:SkuRow):CartVisitRead=error("sheet")
            override suspend fun leaveVisit(site:Store,read:CartVisitRead,sent:()->Unit):Unit=error("back")
        }
        val flow=CartReadFlow(Store.TB).also { it.focus=focus }
        val result=flow.read(port,Store.JD,{})
        assertEquals(2,port.calls)
        assertTrue(result.row.summaryOnly)
        assertFalse(result.rowPhoto.contentEquals(result.sheetPhoto))
        assertEquals(listOf(row.sku),result.selected)
        flow.clear()
        assertNull(flow.focus)
    }

    @Test fun completeSummaryCanBeReadBesideAnArrowOnlyWhenTheServerOffersIt() {
        val p=sampleCart(Store.TB,1)
        val s=scene(p)
        assertFalse(s.context(1).has("rowRead"))
        assertTrue(s.context(1,true).getBoolean("rowRead"))
        // Older servers still require the arrow to be opened.
        assertNull(s.choice(resolve(s,true)))
        val focus=requireNotNull(s.choice(resolve(s,true),rowRead=true))
        assertTrue(focus.readOnly)
        val row=focus.bind(1000,2000,p.cells) { arrow }
        assertTrue(row.summaryOnly)
        // The summary itself is the evidence box. The arrow is never a dispatch target.
        assertNotEquals(arrow,row.arrow)
        assertTrue(p.cells.any { it.rect==row.arrow && it.text.contains("EU42") })
        assertTrue(focus.openable)
        // OPEN_SPEC still needs an arrow.
        assertNotNull(s.choice(resolve(s),rowRead=true))
        // An elided summary may be tried only while its arrow can still be opened afterwards.
        val elided=sampleCart(Store.TB,2,sku="曜石黑 EU42…")
        for ((hasArrow,read) in listOf(true to true,false to false)) {
            val e=scene(elided,hasArrow)
            val cells=e.context(1).getJSONArray("cells").objects()
            val decision=resolve(e,true).put("spec",cells.last { it.getString("text").contains("EU42") }.getInt("id"))
            assertEquals(read,e.choice(decision,rowRead=true)!=null)
        }
    }

    @Test fun passiveCartMotionOnlyInvalidatesAnInFlightReadAndNeverHidesInput() = runBlocking {
        val run=CompareRun(Store.JD,Store.TB,CompareClock { 0 },emptyList(),0,true)
        run.replay=CartReplay("same",true,object:ReplayJournal {
            override fun store(operation:String,site:Store,kind:String)=true
            override fun clear(operation:String) {}
        })
        run.capabilities(JSONObject().put("toolPlan",1).put("cartVision",1))
        run.step=CompareStep.CART_SOURCE
        val p=sampleCart(Store.JD,1)
        fun scroll(window:Int=1,input:Boolean=false)=run.invalidateOnScroll(Store.JD,window,input,0,-140)
        assertFalse(scroll())
        assertNull(run.observeCurrent(p) {
            assertFalse(scroll(input=true))
            assertFalse(scroll(2))
            assertTrue(scroll())
            "stale"
        })
        assertEquals("new",run.observeCurrent(p) { "new" })
        assertFalse(scroll())
    }

    @Test fun bothCartsStopOnTheFirstMatchingOrAmbiguousScreen() = runBlocking {
        val target=CartTarget("旗舰店","X201",listOf("黑色","42"),1)
        val mark=CartMark(SkuRow("X201","黑色 42","旗舰店",1,arrow,arrow,null),arrow,false)
        val slice=CartSlice(listOf(mark),0,99,false)
        for (site in listOf(Store.TB,Store.JD)) {
            val scan=CartScan(target,store=site)
            assertEquals(mark,scan.inspect(slice,1,{}) { slice }?.mark)
            val unresolved=slice.copy(rows=emptyList(),itemHint=true)
            try { scan.inspect(unresolved,1,{}) { unresolved }; fail("no scroll") }
            catch (e:CompareHold) { assertEquals(site.code+"_inventory_possible",e.observation) }
        }
    }
}
