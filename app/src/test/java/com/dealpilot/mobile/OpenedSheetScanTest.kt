package com.dealpilot.mobile

import kotlinx.coroutines.runBlocking
import org.junit.Assert.*
import org.junit.Test

/** Run bfb6b2c8 (Mi 10, 0.6.37): the opened Taobao sheet fits one screen and moved
 * about 40 px on the first swipe. A rotating tip above it ("235人说…") and the
 * heading sliding under the sticky header changed the OCR lines on every capture,
 * so each swipe looked like movement, the scan never reached a bottom and stopped
 * with "规格面板没有看全". Layout scaled from that screen to the 1000x2000 test page. */
class OpenedSheetScanTest {
    private val area=Box(31,200,969,1920)
    private val options=listOf("【耐高温版】智能饮水机MAX2","【秋冬暖饮必备套装】智能饮水机...",
        "【特制不粘涂层】智能饮水机MAX","【不锈钢托盘版】智能饮水机MAX","饮水机MAX2+滤芯一盒",
        "滤芯三盒","SOLO可视喂食器2+饮水机MAX2","双子星可视喂食器2+饮水机MAX2")

    private fun frame(n:Long, shift:Int, tip:String?, heading:Boolean, shared:Boolean=true):PanelView {
        val cells=buildList {
            if (tip!=null) add(Cell(tip,Box(100,210,440,255)))
            if (heading) add(Cell("产品颜色（8）",Box(45,620-shift,290,662-shift)))
            options.forEachIndexed { i,o -> add(Cell(o,Box(150,800+i*103-shift,700,842+i*103-shift))) }
            add(Cell("确认",Box(460,1855,540,1900)))
        }
        val p=screen(Store.TB,n)
        return PanelView(p,area,cells,shared=shared)
    }

    @Test fun onlyLinesBothCapturesShareDecideWhetherTheSheetMoved() {
        val before=frame(1,0,"235人说\"使用体验好\"",true)
        val scrolled=frame(2,36,"1.2万人说\"出水安静\"",false)
        val still=frame(3,36,"98人说\"好清洗\"",true)
        assertFalse(before.unmoved(scrolled))
        assertTrue(scrolled.unmoved(still))
        assertTrue(still.unmoved(scrolled))
        // The strict comparison counted the tip and the heading as movement.
        assertFalse(scrolled.samePlace(still))
        // A headed panel keeps the strict comparison.
        assertFalse(frame(2,36,"1.2万人说\"出水安静\"",false,shared=false)
            .unmoved(frame(3,36,"98人说\"好清洗\"",true,shared=false)))
    }

    @Test fun aChangedSelectionOrTooLittleSharedTextIsStillMovement() {
        val a=frame(1,0,null,true)
        val b=frame(2,0,null,true)
        assertTrue(a.unmoved(b))
        val p=screen(Store.TB,3)
        val one=PanelView(p,area,listOf(Cell(options[0],Box(150,800,700,842))),shared=true)
        assertFalse(one.unmoved(PanelView(p,area,listOf(Cell(options[0],Box(150,800,700,842))),shared=true)))
        val picked=PanelView(p,area,options.mapIndexed { i,o ->
            Cell(o,Box(150,800+i*103,700,842+i*103),selected=i==1) },shared=true)
        assertFalse(picked.unmoved(PanelView(p,area,options.mapIndexed { i,o ->
            Cell(o,Box(150,800+i*103,700,842+i*103),selected=i==0) },shared=true)))
    }

    @Test fun recordedScanStopsAtTheBottomInsteadOfReportingAnIncompleteSheet()=runBlocking {
        val tips=listOf("235人说\"使用体验好\"","1.2万人说\"出水安静\"","98人说\"好清洗\"")
        val first=frame(1,0,tips[0],true)
        var n=1L
        val scan=PanelScan<PanelView>({ it },{ current,move ->
            n++
            val shift=if (current===first && move.forward) 36 else if (current===first) 0 else 36
            frame(n,shift,tips[(n%3).toInt()],n%2==0L)
        },{})
        val pages=requireNotNull(scan.read(first))
        assertEquals(2,pages.size)
        assertSame(first,pages[0])
    }
}
