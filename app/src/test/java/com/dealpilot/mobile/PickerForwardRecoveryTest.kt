package com.dealpilot.mobile

import kotlinx.coroutines.runBlocking
import org.json.JSONArray
import org.json.JSONObject
import org.junit.Assert.*
import org.junit.Test

/** Synthetic JD sheet. A single visible colour row cannot establish a first-screen landmark. */
class PickerForwardRecoveryTest {
    private companion object {
        const val COLOR = "IM4136-405 绿黑"
        const val SIZE = "42.5"
    }

    private class Sheet(val backwardFlag:Boolean, var refusals:Int=0, val updates:Boolean=true,
                        val unconfirmedSwipe:Boolean=false):ComparePort {
        val actions=mutableListOf<String>()
        var pageIndex=0
        var taps=0
        private var frame=0L
        private val selected get()=updates && taps>0

        override fun page(store:Store)=screen(store,++frame,
            node("",0,520,1000,1240).put("verticalScroll",true)
                .put("scrollForward",pageIndex==0).put("scrollBackward",backwardFlag && taps==0),
            node("加入购物车",200,1800,550,90,true))

        override suspend fun readPicker(site:Store,p:ComparePage):PickerFrame {
            val y=if (pageIndex==0) 1480 else 900
            val rows=mutableListOf(
                Cell("编号：123456",Box(120,330,480,382)),Cell("数量 1",Box(470,405,620,460)),
                Cell("颜色（1）",Box(36,550,240,608)),Cell(COLOR,Box(55,650,456,710),selected=true),
                Cell("尺码",Box(34,y-96,170,y-40)),Cell("42",Box(55,y,175,y+60),selected=!selected),
                Cell("加入购物车",Box(326,1820,671,1870)))
            if (pageIndex==0) {
                // The next row is clipped. Stock badges belong to individual variants.
                repeat(5) { i -> rows+=Cell("无货",Box(38+190*i,1640,137+190*i,1680)) }
            } else {
                rows+=Cell(SIZE,Box(250,y,395,y+60),selected=selected)
                rows+=Cell("优选服务",Box(36,1300,315,1350))
            }
            val view=if (selected) 2 else pageIndex
            return VisualPicker.frame(p,rows,byteArrayOf(view.toByte()),true) { _,_->0 }.also {
                assertTrue(it.panel)
                assertFalse(it.unavailable)
                assertTrue(COLOR in it.selected)
                assertEquals(if (selected) SIZE else "42",it.jd?.selectedSize)
                if (pageIndex==0) {
                    assertTrue(it.viewport.canContinue(true))
                    assertEquals(backwardFlag,it.viewport.canGoUp)
                    assertFalse(it.options.any { option -> option.label==SIZE })
                }
            }
        }

        override suspend fun movePicker(site:Store,move:PickerMove):Boolean {
            if (move.label!=null) {
                assertEquals(SIZE,move.label)
                assertEquals(1,pageIndex)
                assertEquals(1,++taps)
                assertEquals("42",move.before.jd?.selectedSize)
                actions+=SIZE
            } else {
                val motion=requireNotNull(move.motion)
                assertNull(motion.expand)
                // A complete audit after the tap may revisit the start of the panel.
                if (taps==0) {
                    assertTrue("reversed before reaching the target",motion.forward)
                    actions+="forward"
                    if (unconfirmedSwipe) {
                        move.dispatched=true
                        return false
                    }
                    if (refusals>0) {
                        refusals--
                        move.dispatched=false
                        return false
                    }
                    pageIndex++
                }
            }
            move.dispatched=true
            return true
        }

        override fun encode(bytes:ByteArray)="view-"+bytes.single()
        override suspend fun waitPage(store:Store,ready:(ComparePage)->Boolean):ComparePage=error("unexpected wait")
        override suspend fun act(site:Store,old:ComparePage,op:ReadAction,n:JSONObject?,q:String):Boolean=error("unexpected tap")
        override suspend fun launch(store:Store)=error("unexpected launch")
        override suspend fun back(site:Store)=error("unexpected back")
        override suspend fun product(site:Store,p:ComparePage):ProductRead=error("unexpected product")
        override suspend fun cards(site:Store,p:ComparePage,cards:List<Listing>):List<Candidate> =error("unexpected search")
        override suspend fun readCart(site:Store,p:ComparePage,target:CartTarget):Observation=error("unexpected cart")
    }

    private suspend fun exercise(sheet:Sheet) {
        val run=CompareRun(Store.TB,Store.JD,CompareClock { 0L },emptyList(),0,true)
        run.clock.switch()
        run.step=CompareStep.NEXT
        run.selection=JSONObject().put("item","IM4136").put("origin","selected").put("modelKnown",true)
            .put("qty",1).put("unit","双").put("specs",JSONArray(listOf(COLOR,SIZE)))
        run.reference="source"
        run.brief=SourceProduct.from(run)
        run.candidate=JSONObject().put("id",1)
        run.visit.accepted(ReadAction.DETAIL)
        run.visit.accepted(ReadAction.PANEL)
        val replay=CartReplay("near",true,object:ReplayJournal {
            override fun store(operation:String,site:Store,kind:String):Boolean=error("unexpected write")
            override fun clear(operation:String)=error("unexpected receipt")
        })
        run.replay=replay
        run.capabilities(JSONObject().put("toolPlan",1).put("cartVision",1).put("skuVision",1)
            .put("detailPicker",1).put("visualPicker",1).put("panelScan",1).put("pickerGroups",1)
            .put("cartFlow",1).put("imageMatch",1).put("pickerReadBudget",SCAN_READ_BUDGET)
            .put("pickerReads",0).put("calls",0))
        val session=ComparisonSession(run,sheet,{ name,request ->
            assertEquals("compare_vision",name)
            assertEquals("sku_view",request.getString("stage"))
            val context=request.getJSONObject("context")
            val images=request.getJSONArray("crops")
            assertEquals("source",images.getString(0))
            assertEquals(context.getInt("panelPages")+1,images.length())
            val options=context.getJSONArray("options")
            val index=(0 until options.length()).singleOrNull { options.getString(it)==SIZE }
            val latest=images.getString(images.length()-1)
            val result=when {
                index==null -> {
                    assertEquals("view-0",latest)
                    assertFalse(context.getBoolean("atBottom"))
                    JSONObject().put("action","SCROLL").put("option",0)
                }
                latest=="view-2" -> JSONObject().put("action","READY")
                    .put("option",index+1).put("groupVerified",true)
                else -> JSONObject().put("action","PICK").put("option",index+1)
            }
            JSONObject().put("calls",run.calls+1).put("pickerReads",run.calls+1)
                .put("pickerReadBudget",SCAN_READ_BUDGET).put("result",result)
        },{},{})
        val engine=ReplayEngine(run,session.ui,session.request,session.status,session.log)
        suspend fun inspect()=FullPicker(session,engine).inspect(screen(Store.JD,0))
        if (sheet.refusals>0 || sheet.unconfirmedSwipe) {
            try { inspect(); fail("expected a bounded pause") }
            catch (e:CompareHold) { assertEquals("panel_incomplete",e.observation) }
            assertFalse(run.written)
            assertNull(replay.visual)
            if (sheet.unconfirmedSwipe) return
            assertEquals(listOf("forward","forward"),sheet.actions)
            run.revision+=2
        }
        if (sheet.updates) {
            inspect()
            val route=requireNotNull(replay.visual)
            assertEquals(listOf(SIZE),route.labels)
            assertEquals(SIZE,route.chosen.jd?.selectedSize)
            assertTrue(COLOR in route.chosen.evidence())
            assertFalse("42" in route.chosen.evidence())
        } else {
            try { inspect(); fail("the old size was still selected") }
            catch (e:CompareHold) { assertEquals("picker_unchanged",e.observation) }
            assertNull(replay.visual)
        }
        assertEquals(1,sheet.taps)
        assertFalse(run.written)
    }

    @Test fun twoRefusedForwardGesturesResumeAtTheCurrentOptionsWithoutRewinding()=runBlocking {
        for (backward in listOf(false,true)) {
            val sheet=Sheet(backward,refusals=2)
            exercise(sheet)
            assertEquals(listOf("forward","forward","forward",SIZE),sheet.actions)
        }
    }

    @Test fun dispatchedHalfSizeDoesNotProveTheSelectionChanged()=runBlocking {
        val sheet=Sheet(false,updates=false)
        exercise(sheet)
        assertEquals(listOf("forward",SIZE),sheet.actions)
    }

    @Test fun dispatchedSwipeWithoutConfirmationPausesWithoutRetryOrRewind()=runBlocking {
        val sheet=Sheet(false,unconfirmedSwipe=true)
        exercise(sheet)
        assertEquals(listOf("forward"),sheet.actions)
        assertEquals(0,sheet.taps)
    }
}
