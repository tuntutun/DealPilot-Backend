package com.dealpilot.mobile

import kotlinx.coroutines.runBlocking
import org.json.JSONObject
import org.junit.Assert.*
import org.junit.Test

/** The source sheet stays open while the model names each step; the reader only
 * scrolls, waits or leaves. Recorded case: run bfb6b2c8, one 产品颜色 group. */
class SheetActionFlowTest {
    private class Cart:CartReadPort {
        val calls=mutableListOf<String>()
        val item=SkuRow("可沸水清洁饮水机MAX2","【耐高温版】智能饮水机MAX2","小佩宠物用品旗舰店",1,
            Box(100,420,970,660),Box(860,500,880,520),48400,Box(400,430,940,470))
        private var frame=0L
        private var photo=0
        override suspend fun stableRow(site:Store,saved:SkuRow?,entry:ComparePage?):CartFrame {
            calls+="cart"
            return CartFrame(sampleCart(site,++frame),item,item.copy(),byteArrayOf(1),listOf(item.title))
        }
        override suspend fun openCartVisit(site:Store,frame:CartFrame,kind:CartVisit,sent:()->Unit) {
            calls+="tap $kind"
            sent()
        }
        private fun sheet(site:Store)=CartVisitRead(screen(site,++frame,node("产品颜色（8）",48,705)),
            options=OptionsRead(emptyList(),listOf("【耐高温版】智能饮水机MAX2","滤芯三盒"),byteArrayOf((10+ ++photo).toByte())))
        override suspend fun observeVisit(site:Store,kind:CartVisit,row:SkuRow):CartVisitRead {
            calls+="observe $kind"
            return sheet(site)
        }
        override suspend fun scrollVisit(site:Store,kind:CartVisit,row:SkuRow,read:CartVisitRead):CartVisitRead {
            calls+="scroll"
            return sheet(site)
        }
        override suspend fun leaveVisit(site:Store,read:CartVisitRead,sent:()->Unit) {
            calls+="back"
            sent()
        }
    }

    private val chosen=JSONObject().put("item","可沸水清洁饮水机MAX2").put("specs",listOf("【耐高温版】智能饮水机MAX2"))

    private fun flow(steps:List<SheetStep>, asked:MutableList<Pair<CartEvidence,List<String>>> = mutableListOf(),
                     waited:MutableList<Long> = mutableListOf()) = CartReadFlow().apply {
        val queue=ArrayDeque(steps)
        sheetActions=true
        judge={ e, choices -> asked+=e to choices; queue.removeFirst() }
        pause={ waited+=it }
    }

    @Test fun scrollThenDoneSelectsWhileTheSheetIsOpenAndLeavesOnce() = runBlocking {
        val cart=Cart()
        val asked=mutableListOf<Pair<CartEvidence,List<String>>>()
        val e=flow(listOf(SheetStep.Scroll,SheetStep.Done(chosen)),asked).read(cart,Store.TB,{})
        assertEquals(listOf("cart","tap OPTIONS","observe OPTIONS","scroll","back","cart"),cart.calls)
        assertSame(chosen,e.selection)
        assertEquals(listOf("DONE","SCROLL","WAIT","NOT_SHEET","UNCLEAR"),asked[0].second)
        // Even one frame is sent as one panel page (run f1086a23 was denied without it).
        assertEquals(listOf(11),asked[0].first.panelPhotos.map { it.single().toInt() })
        assertEquals(listOf(11,12),asked[1].first.panelPhotos.map { it.single().toInt() })
        assertEquals(listOf("DONE","SCROLL","WAIT","NOT_SHEET","UNCLEAR"),asked[1].second)
        assertEquals(2,e.panelPhotos.size)
        assertArrayEquals(byteArrayOf(1),e.rowPhoto)
    }

    @Test fun anAlreadyVisibleSelectionNeedsNoScroll() = runBlocking {
        val cart=Cart()
        val e=flow(listOf(SheetStep.Done(chosen))).read(cart,Store.JD,{})
        assertEquals(listOf("cart","tap OPTIONS","observe OPTIONS","back","cart"),cart.calls)
        assertSame(chosen,e.selection)
        assertEquals(1,e.panelPhotos.size)
    }

    @Test fun scrollingStopsAfterTwoAndIsNoLongerOffered() = runBlocking {
        val cart=Cart()
        val asked=mutableListOf<Pair<CartEvidence,List<String>>>()
        val reader=flow(listOf(SheetStep.Scroll,SheetStep.Scroll,SheetStep.Scroll),asked)
        try { reader.read(cart,Store.TB,{}); fail("third scroll") }
        catch (e:CompareHold) { assertEquals("sheet_scroll_limit",e.observation) }
        assertEquals(2,cart.calls.count { it=="scroll" })
        assertFalse("SCROLL" in asked[2].second)
        assertFalse("back" in cart.calls)
    }

    @Test fun waitReplacesTheLoadingFrameAndRespectsItsLimit() = runBlocking {
        val cart=Cart()
        val waited=mutableListOf<Long>()
        val asked=mutableListOf<Pair<CartEvidence,List<String>>>()
        val e=flow(listOf(SheetStep.Wait,SheetStep.Done(chosen)),asked,waited).read(cart,Store.TB,{})
        assertEquals(listOf(600L),waited)
        assertEquals(2,cart.calls.count { it=="observe OPTIONS" })
        assertEquals(listOf(12),e.panelPhotos.map { it.single().toInt() })
        assertEquals(12,asked[1].first.sheetPhoto.single().toInt())
        assertEquals(listOf("DONE","SCROLL","WAIT","NOT_SHEET","UNCLEAR"),asked[1].second)
        val again=flow(listOf(SheetStep.Wait,SheetStep.Wait,SheetStep.Wait),waited=waited)
        try { again.read(Cart(),Store.TB,{}); fail("third wait") }
        catch (h:CompareHold) { assertEquals("sheet_wait_limit",h.observation) }
    }

    @Test fun aStopKeepsTheVisitPendingAndAResumeNeverTapsAgain() = runBlocking {
        val cart=Cart()
        val reader=flow(listOf(SheetStep.Stop("当前不是该商品的规格面板，请核对后继续","sheet_not_found"),SheetStep.Done(chosen)))
        try { reader.read(cart,Store.TB,{}); fail("not a sheet") }
        catch (e:CompareHold) { assertEquals("sheet_not_found",e.observation) }
        assertFalse("back" in cart.calls)
        val e=reader.read(cart,Store.TB,{})
        assertEquals(1,cart.calls.count { it=="tap OPTIONS" })
        assertEquals(2,cart.calls.count { it=="observe OPTIONS" })
        assertSame(chosen,e.selection)
    }

    @Test fun fallbackOrNoJudgeLeavesTheOldPath() = runBlocking {
        val cart=Cart()
        assertNull(flow(listOf(SheetStep.Fallback)).read(cart,Store.TB,{}).selection)
        assertEquals(listOf("cart","tap OPTIONS","observe OPTIONS","back","cart"),cart.calls)
        val plain=CartReadFlow().apply { judge={ _,_ -> fail("not admitted"); SheetStep.Fallback } }
        assertFalse(plain.judging)
        assertNull(plain.read(Cart(),Store.TB,{}).selection)
        val unset=CartReadFlow().apply { sheetActions=true }
        assertFalse(unset.judging)
    }
}
