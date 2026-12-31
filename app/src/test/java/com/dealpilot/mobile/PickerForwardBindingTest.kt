package com.dealpilot.mobile

import org.junit.Assert.*
import org.junit.Test

class PickerForwardBindingTest {
    @Test fun directionSurvivesAReflowButCannotTransferBetweenPickers() {
        for (site in listOf(Store.JD,Store.TB)) {
            val first=screen(site,1,node("数量 1",45,520))
            val pending=PickerFrame(first,byteArrayOf(1),emptyList(),emptyList(),null,
                if (site==Store.JD) "123456" else null,false,true,emptyList(),counts=setOf(1))
            val progress=JdPickerProgress()
            val refused=RefusedForward(pending)
            progress.refusedForward=refused
            val fresh=pending.copy(page=screen(site,2,node("数量 1",45,625)),crop=byteArrayOf(2),
                options=listOf(Cell("新选项",Box(30,700,220,770))))
            assertNull(refused.mismatch(fresh))
            assertFalse(progress.atStart(fresh))
            assertEquals("sku",refused.mismatch(fresh.copy(sku="999999")))
            assertEquals("quantity",refused.mismatch(fresh.copy(counts=setOf(2))))
            assertEquals("panel",refused.mismatch(fresh.copy(panel=false)))
            val switched=ComparePage(screen(site,3).state.put("windowId",9),3)
            assertEquals("window",refused.mismatch(fresh.copy(page=switched)))
            progress.clear()
            assertNull(progress.refusedForward)
        }
    }
}
