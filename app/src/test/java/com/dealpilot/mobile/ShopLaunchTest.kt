package com.dealpilot.mobile

import android.content.Intent
import org.junit.Assert.*
import org.junit.Test

class ShopLaunchTest {
    @Test fun onlySearchHomeRequestsClearTopAndSingleTop() {
        val home=Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_CLEAR_TOP or Intent.FLAG_ACTIVITY_SINGLE_TOP
        assertEquals(home,ShopLaunch.flags(true,"open_app"))
        assertEquals(home,ShopLaunch.flags(true))
        assertEquals(Intent.FLAG_ACTIVITY_NEW_TASK,ShopLaunch.flags(false))
        assertEquals(Intent.FLAG_ACTIVITY_NEW_TASK,ShopLaunch.flags(false,"open_app"))
        assertEquals(Intent.FLAG_ACTIVITY_NEW_TASK,ShopLaunch.flags(true,"open_link"))
        assertEquals(Intent.FLAG_ACTIVITY_NEW_TASK,ShopLaunch.flags(false,"open_link"))
    }

    @Test fun requestingHomeNeverShortCircuitsOnAnAlreadyForegroundStore() {
        assertTrue(ShopLaunch.needsLaunch(true) { true })
        assertTrue(ShopLaunch.needsLaunch(true) { error("No foreground probe needed before requesting home") })
        assertFalse(ShopLaunch.needsLaunch(false) { true })
        assertTrue(ShopLaunch.needsLaunch(false) { false })
    }
}
