package com.dealpilot.mobile

import android.graphics.BitmapFactory
import androidx.test.platform.app.InstrumentationRegistry
import org.junit.Assert.assertTrue
import org.junit.Test

/** Reads only a saved incident crop. No accessibility input or shopping-app navigation. */
class CartQuantityDeviceTest {
    @Test fun readsCurrentIncidentQuantityCrop() {
        val instrumentation = InstrumentationRegistry.getInstrumentation()
        val context = instrumentation.targetContext
        val bitmap = instrumentation.context.assets.open("taobao-cart-quantity-051.png").use { BitmapFactory.decodeStream(it) }
        try {
            val records = NativeBridge(context, SecretVault(context)).imageText(bitmap)
            assertTrue(records.toString(), (0 until records.length()).any {
                Regex("[×xX]\\s*1").matches(records.getJSONObject(it).getString("text").trim())
            })
        } finally { bitmap.recycle() }
    }
    @Test fun readsQuantityMissedInFullCartImage() {
        val instrumentation = InstrumentationRegistry.getInstrumentation()
        val context = instrumentation.targetContext
        val bitmap = instrumentation.context.assets.open("taobao-cart-quantity-048.png").use { BitmapFactory.decodeStream(it) }
        try {
            val records = NativeBridge(context, SecretVault(context)).imageText(bitmap)
            val quantity = Regex("[×xX]\\s*1")
            assertTrue(records.toString(), (0 until records.length()).any {
                quantity.matches(records.getJSONObject(it).getString("text").trim())
            })
        } finally { bitmap.recycle() }
    }
}
