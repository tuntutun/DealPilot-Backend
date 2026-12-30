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
        assertFalse(a.sameView(b))
        assertTrue(a.sameChoice(b))
        assertTrue(a.drift(b).startsWith("added=1 removed=1"))
    }

    @Test fun aDifferentSelectionOrSkuStillCounts() {
        val a=frame("破损包退换")
        assertFalse(a.sameChoice(frame("破损包退换",chosen=2)))
        assertFalse(a.sameChoice(a.copy(sku="100000000000")))
        assertFalse(a.sameChoice(a.copy(footer=Cell("加入购物车",Box(40,1900,960,1980)))))
    }
}
