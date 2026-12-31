package com.dealpilot.mobile

import org.junit.Assert.*
import org.junit.Test

/** Run 12-30 16:42: a rotating 破损包退换/7天无理由退货 tip changed OCR'd rows between two
 * captures of the same JD sheet; the run held with 规格面板没有看全 although nothing relevant changed. */
class PickerChoiceTest {
    private fun frame(tip:String,chosen:Int=1,qty:String="1"):PickerFrame {
        val page=screen(Store.JD,1,node("编号：100257028040",200,300),node(qty,250,350))
        val options=listOf(Cell(tip,Box(100,200,500,240)),Cell("【京东专供】AI可视饮水机ULTRA",Box(80,560,700,620)),
            Cell("【可沸水清洁】无线饮水机MAX2",Box(80,680,700,740)),Cell("【涂层版】无线智能饮水机MAX",Box(80,760,700,820)))
        return PickerFrame(page,byteArrayOf(1),options.map { it.text },options,Cell("确定",Box(40,1900,960,1980)),
            "100257028040",false,true,listOf(chosen+1))
    }

    @Test fun aRotatingTipIsNotAChangeOfChoice() {
        val a=frame("破损包退换")
        val b=frame("7天无理由退货")
        assertTrue(a.sameView(b))
        assertTrue(a.sameChoice(b))
        assertTrue(a.drift(b).startsWith("added=1 removed=1"))
    }

    @Test fun aDifferentSelectionOrSkuStillCounts() {
        val a=frame("破损包退换")
        assertFalse(a.sameChoice(frame("破损包退换",chosen=2)))
        assertFalse(a.sameChoice(a.copy(sku="100000000000")))
        assertFalse(a.sameChoice(a.copy(footer=Cell("加入购物车",Box(40,1900,960,1980)))))
    }

    private fun sheet(site:Store,tip:String="破损包退换",count:Int=1,ocr:Int=count,offset:Int=0):PickerFrame {
        val page=screen(site,1,node("数量：$count",250,320))
        val rows=listOf(Cell("编号：100257028040",Box(40,266,640,324)),
            Cell("数量：$ocr",Box(70,380,360,442)),Cell("规格",Box(80,580,220,635)),
            Cell(tip,Box(70,680,510,734)),
            Cell("无线饮水机MAX2",Box(70,820+offset,670,896+offset),selected=true),
            Cell("无线饮水机ULTRA",Box(70,942,680,1014)),
            Cell("加入购物车",Box(70,1760,930,1860)))
        return VisualPicker.frame(page,rows,byteArrayOf(1),true) { _,_->0 }
    }

    @Test fun rotatingCopyCannotBlockReviewRetryOrSubmissionOnEitherStore() {
        for (site in listOf(Store.JD,Store.TB)) {
            val a=sheet(site).copy(earlierSelections=listOf("白色"))
            val b=sheet(site,"7天无理由退货")
            assertTrue(a.options.none { it.label=="破损包退换" })
            assertTrue(a.sameScrollPosition(b))
            assertTrue(a.sameButton(b,1))
            assertTrue(a.sameButton(sheet(site,"00:08:29",offset=12),1))
            // A whole variant containing the banner words must still change the option set.
            assertFalse(a.sameButton(sheet(site,"破损包退换套装"),1))
            assertFalse(PickerEvidence.informational(Cell("7天无理由退货套装",Box(1,1,100,60))))
            assertFalse(PickerEvidence.informational(Cell("破损包退换",Box(1,1,100,60),checked=true)))
            assertFalse(a.sameButton(b.copy(unavailable=true),1))
            assertFalse(a.sameButton(b.copy(footer=Cell("加入购物车",Box(70,1370,930,1470))),1))
            assertFalse(a.sameButton(b.copy(group=b.group.copy(blocked=true)),1))
            assertFalse(a.sameButton(b.copy(highlights=emptyList()),1))
            assertFalse(a.sameButton(b.copy(sku="900000000000"),1))
            assertFalse(a.sameButton(b.copy(page=ComparePage(b.page.state.put("windowId",99),2)),1))
        }
    }

    @Test fun quantityComparedWithOriginalEvenWhenTwoLiveReadsAgree() {
        for (site in listOf(Store.JD,Store.TB)) {
            val a=sheet(site)
            val b=sheet(site,count=2)
            assertFalse(a.sameButton(b,1))
            assertFalse(b.sameButton(b,1))
            assertFalse(a.sameButton(sheet(site,ocr=2),1))
            assertTrue(b.sameButton(b,2))
            assertFalse(a.sameChoice(b))
            assertNull(VisualPicker.rebound(a,b,"无线饮水机ULTRA"))
            assertFalse(a.sameButton(a.copy(counts=setOf(1,2)),1))
        }
        val changed=frame("破损包退换",qty="数量：2")
        assertFalse(frame("破损包退换",qty="数量：1").sameChoice(changed))
    }
}
