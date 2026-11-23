package com.dealpilot.mobile

import org.junit.Assert.*
import org.junit.Test

class CartIsolationGuardTest {
    @Test fun deselectionRequiresACurrentCheckedItemAndNeverAllSelect() {
        assertTrue(CartIsolationGuard.checkbox("DESELECT_CART_ROW",true,true,"已选中,复选框"))
        assertFalse(CartIsolationGuard.checkbox("DESELECT_CART_ROW",false,true,"已选中,复选框"))
        assertFalse(CartIsolationGuard.checkbox("DESELECT_CART_ROW",true,false,"复选框"))
        for(label in listOf("全选","店铺勾选","结算","删除"))
            assertFalse(CartIsolationGuard.checkbox("DESELECT_CART_ROW",true,true,label))
        assertTrue(CartIsolationGuard.checkbox("SELECT_CART_ROW",false,false,"复选框"))
        assertFalse(CartIsolationGuard.checkbox("SELECT_CART_ROW",true,true,"复选框"))
    }
    @Test fun cartScanningIsBidirectionalAndStaysAwayFromCheckout() {
        assertTrue(CartIsolationGuard.scroll(1280,2772,640,2162,831))
        assertTrue(CartIsolationGuard.scroll(1280,2772,640,831,2162))
        assertFalse(CartIsolationGuard.scroll(1280,2772,640,2600,831))
        assertFalse(CartIsolationGuard.scroll(1280,2772,40,2162,831))
        assertFalse(CartIsolationGuard.scroll(1280,2772,640,831,850))
    }
}
