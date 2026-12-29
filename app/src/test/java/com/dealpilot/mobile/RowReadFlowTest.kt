package com.dealpilot.mobile

import kotlinx.coroutines.runBlocking
import org.json.JSONObject
import org.junit.Assert.*
import org.junit.Test

/** The source row is read first; the model decides whether to open its spec arrow.
 * Recorded case: run 251e3833, the Taobao row already shows 【耐高温版】智能饮水机MAX2. */
class RowReadFlowTest {
    private class Cart(val flow:CartReadFlow):CartReadPort {
        val calls=mutableListOf<String>()
        val summary=SkuRow("可沸水清洁饮水机MAX2","【耐高温版】智能饮水机MAX2","小佩宠物用品旗舰店",1,
            Box(100,420,970,660),Box(400,500,840,520),48400,Box(400,430,940,470),summaryOnly=true)
        val arrow=summary.copy(arrow=Box(860,500,880,520),summaryOnly=false)
        private var frame=0L
        override suspend fun stableRow(site:Store,saved:SkuRow?,entry:ComparePage?):CartFrame {
            val row=if (flow.focused(site)?.readOnly==true) summary else arrow
            calls+=if (row.summaryOnly) "row" else "cart"
            return CartFrame(sampleCart(site,++frame),row,row.copy(),byteArrayOf(frame.toByte()),listOf(row.title))
        }
        override suspend fun openCartVisit(site:Store,frame:CartFrame,kind:CartVisit,sent:()->Unit) {
            calls+="tap $kind"
            sent()
        }
        override suspend fun observeVisit(site:Store,kind:CartVisit,row:SkuRow):CartVisitRead {
            calls+="observe $kind"
            return CartVisitRead(screen(site,++frame,node("产品颜色（8）",48,705)),
                options=OptionsRead(emptyList(),listOf("【耐高温版】智能饮水机MAX2"),byteArrayOf(90)))
        }
        override suspend fun leaveVisit(site:Store,read:CartVisitRead,sent:()->Unit) {
            calls+="back"
            sent()
        }
    }

    private val chosen=JSONObject().put("item","可沸水清洁饮水机MAX2").put("specs",listOf("【耐高温版】智能饮水机MAX2"))

    private fun reader(openable:Boolean, rows:List<SheetStep>, sheets:List<SheetStep> = emptyList(),
                       asked:MutableList<List<String>> = mutableListOf()) = CartReadFlow().apply {
        focus=CartFocus(Store.TB,1,"可沸水清洁饮水机MAX2","【耐高温版】智能饮水机MAX2",true,openable)
        val r=ArrayDeque(rows)
        val s=ArrayDeque(sheets)
        rowJudge={ _, choices -> asked+=choices; r.removeFirst() }
        sheetActions=sheets.isNotEmpty()
        if (sheetActions) judge={ _, _ -> s.removeFirst() }
    }

    @Test fun aCompleteRowIsSelectedWithoutTouchingTheArrow() = runBlocking {
        val asked=mutableListOf<List<String>>()
        val flow=reader(true,listOf(SheetStep.Done(chosen)),asked=asked)
        val cart=Cart(flow)
        val e=flow.read(cart,Store.TB,{})
        assertEquals(listOf("row","row"),cart.calls)
        assertSame(chosen,e.selection)
        assertTrue(e.row.summaryOnly)
        assertEquals(listOf("DONE","OPEN_SPEC","UNCLEAR"),asked.single())
    }

    @Test fun theModelCanStillAskToOpenTheSheet() = runBlocking {
        val flow=reader(true,listOf(SheetStep.OpenSheet),listOf(SheetStep.Done(chosen)))
        val cart=Cart(flow)
        val e=flow.read(cart,Store.TB,{})
        assertEquals(listOf("row","row","cart","tap OPTIONS","observe OPTIONS","back","cart"),cart.calls)
        assertFalse(e.row.summaryOnly)
        assertSame(chosen,e.selection)
        assertFalse(requireNotNull(flow.focus).readOnly)
    }

    @Test fun aRowWithoutAnArrowIsNeverOfferedOpening() = runBlocking {
        val asked=mutableListOf<List<String>>()
        val flow=reader(false,listOf(SheetStep.Stop("没能从购物车行读清已选规格，请核对后继续","row_unclear")),asked=asked)
        val cart=Cart(flow)
        try { flow.read(cart,Store.TB,{}); fail("unclear row") }
        catch (e:CompareHold) { assertEquals("row_unclear",e.observation) }
        assertEquals(listOf("DONE","UNCLEAR"),asked.single())
        assertFalse(cart.calls.any { it.startsWith("tap") })
    }

    @Test fun withoutTheServerModeTheRowIsReturnedForTheUsualSelection() = runBlocking {
        val flow=CartReadFlow().apply {
            focus=CartFocus(Store.TB,1,"可沸水清洁饮水机MAX2","【耐高温版】智能饮水机MAX2",true,true)
        }
        val e=flow.read(Cart(flow),Store.TB,{})
        assertNull(e.selection)
        assertTrue(e.row.summaryOnly)
    }
}
