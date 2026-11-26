package com.dealpilot.mobile

import org.json.JSONObject
import org.junit.Assert.*
import org.junit.Test

class SkuImageGuardTest {
    // java.desktop is available on the test JVM, outside Android's compile API.
    private fun pixels(name: String): (Int, Int) -> Int {
        val image = Class.forName("javax.imageio.ImageIO").getMethod("read", java.net.URL::class.java)
            .invoke(null, javaClass.classLoader!!.getResource(name))
        val getRgb = image.javaClass.getMethod("getRGB", Int::class.javaPrimitiveType, Int::class.javaPrimitiveType)
        return { x, y -> getRgb.invoke(image, x, y) as Int }
    }
    @Test fun actualJdBannerAndOcrChangesDoNotChangeTheSelectedPanel() {
        fun json(name:String)=JSONObject(javaClass.classLoader!!.getResource(name)!!.readText()).getJSONArray("records")
        val beforeRows=json("jd-sku-049-before.json");val afterRows=json("jd-sku-049-after.json")
        val before=pixels("jd-sku-049-before.png")
        val after=pixels("jd-sku-049-after.png")
        val a=VisualSkuAdd.find(beforeRows,1280,2772)!!;val b=VisualSkuAdd.find(afterRows,1280,2772)!!
        assertEquals("confirm",a.operation)
        assertNotEquals(VisualSkuAdd.contentKey(beforeRows,2772),VisualSkuAdd.contentKey(afterRows,2772))
        assertTrue(SkuImageGuard.sameButton(a,b,1280,2772))
        val top=VisualSkuAdd.contentTop(beforeRows,1280,2772)
        val result=SkuImageGuard.compare(1280,2772,top,2653,before,after)
        assertTrue(result.toString(),result.stable)
        assertEquals(0,result.changed)
    }
    @Test fun quantityOrSelectedBorderChangesStillStopInput() {
        val white={ _:Int,_:Int -> 0xffffff }
        for(change in listOf<(Int,Int)->Int>(
            {x,y -> if(x in 570..610 && y in 770..805) 0x202020 else 0xffffff},
            {x,y -> if(x in 450..454 && y in 1450..1850) 0xff3344 else 0xffffff})) {
            assertFalse(SkuImageGuard.compare(1280,2772,425,2653,white,change).stable)
        }
    }
    @Test fun ocrBoxJitterKeepsTheSamePointButDifferentButtonsDoNot() {
        val a=VisualSkuAdd("确定",591,2550,689,2598,"confirm")
        assertTrue(SkuImageGuard.sameButton(a,a.copy(left=593,right=691),1280,2772))
        assertFalse(SkuImageGuard.sameButton(a,a.copy(left=700,right=800),1280,2772))
        assertFalse(SkuImageGuard.sameButton(a,a.copy(operation="add"),1280,2772))
        assertFalse(SkuImageGuard.sameButton(a,null,1280,2772))
    }
    @Test fun recordedCheckoutOcrJitterIsTheSameBoxButAMovedCheckoutIsNot() {
        // 0.5.71 Taobao cart: unchanged pixels, checkout re-read one pixel to the right.
        val saved=listOf(962,2598,1114,2647)
        assertTrue(SkuImageGuard.sameBox(saved,listOf(963,2598,1115,2647),1280,2772))
        assertTrue(SkuImageGuard.sameBox(saved,saved,1280,2772))
        assertFalse(SkuImageGuard.sameBox(saved,listOf(900,2598,1052,2647),1280,2772))
        assertFalse(SkuImageGuard.sameBox(saved,listOf(962,2500,1114,2549),1280,2772))
        assertFalse(SkuImageGuard.sameBox(saved,null,1280,2772))
        assertFalse(SkuImageGuard.sameBox(saved,listOf(962,2598,1114),1280,2772))
    }
    @Test fun explicitUnsentResumeHasANewBoundedRequestScope() {
        val h="a".repeat(32);val retry="b".repeat(32)
        assertTrue(SelectedSkuCart.requestMatches("task:SOURCE:ADD_SELECTED_SKU:$h:step1:1:retry:$retry","task",h))
        assertFalse(SelectedSkuCart.requestMatches("task:SOURCE:ADD_SELECTED_SKU:$h:step1:4:retry:$retry","task",h))
        assertFalse(SelectedSkuCart.requestMatches("task:SOURCE:ADD_SELECTED_SKU:$h:step1:1:retry:bad","task",h))
    }
}
