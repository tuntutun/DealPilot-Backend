package com.dealpilot.mobile

import org.junit.Assert.*
import org.junit.Test

class PickerScrollGuardTest {
    @Test fun scrollCanIgnoreAnUnselectedChangingLabelButNeverASelectionOrWindowChange() {
        for (site in Store.entries) {
            fun frame(copy:String,top:Int=570):PickerFrame {
                val p=screen(site,1,node("",0,top,1000,1700-top).put("verticalScroll",true))
                return VisualPicker.frame(p,listOf(
                    Cell("编号：12345678",Box(120,308,650,364)),
                    Cell("数量 1",Box(260,420,580,475)),
                    Cell("规格",Box(110,675,300,734)),
                    Cell("标准装",Box(120,840,460,915),selected=true),
                    Cell(copy,Box(120,980,660,1050)),
                    Cell("加入购物车",Box(260,1810,805,1890))
                ),byteArrayOf(),true) { _,_->0 }
            }
            val a=frame("说明文字 A")
            val b=frame("动态文案 B")
            assertFalse(a.sameView(b))
            assertNull(a.scrollRejection(b))
            assertFalse(a.sameButton(b,1))
            assertEquals("selection",a.scrollRejection(b.copy(highlights=emptyList())))
            assertEquals("sku",a.scrollRejection(b.copy(sku="23456789")))
            assertEquals("quantity",a.scrollRejection(b.copy(counts=setOf(2))))
            assertEquals("stock",a.scrollRejection(b.copy(unavailable=true)))
            assertEquals("scroll_area",a.scrollRejection(frame("动态文案 B",740)))
            val switched=ComparePage(screen(site,1).state.put("windowId",9),2)
            assertEquals("window",a.scrollRejection(b.copy(page=switched)))
        }
    }
}
