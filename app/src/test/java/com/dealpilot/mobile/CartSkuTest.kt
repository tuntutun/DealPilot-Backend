package com.dealpilot.mobile

import org.json.JSONArray
import org.json.JSONObject
import org.junit.Assert.*
import org.junit.Test


class CartSkuTest {
    // Decode the recorded PNG on the local test JVM, outside Android's compile API.
    private class Recorded(path: String) {
        private val image = Class.forName("javax.imageio.ImageIO").getMethod("read", java.net.URL::class.java)
            .invoke(null, javaClass.classLoader!!.getResource(path))
        private val rgb = image.javaClass.getMethod("getRGB", Int::class.javaPrimitiveType, Int::class.javaPrimitiveType)
        val width = image.javaClass.getMethod("getWidth").invoke(image) as Int
        val height = image.javaClass.getMethod("getHeight").invoke(image) as Int
        fun getRGB(x:Int,y:Int) = rgb.invoke(image,x,y) as Int
    }
    @Test fun missesBreakThePairAndChangesRequireNewSelection() = kotlinx.coroutines.runBlocking {
        val box=Box(0,1,90,40)
        val item=SkuRow("手机","白色 512GB","旗舰店",1,box,box,699900L)
        val frames=listOf(null,null,null,item,item)
        var i=0
        val observed=observeCartRows<SkuRow>(Store.TB,info={it},trace={}) {
            frames[i++] ?: throw CompareHold("重读","extra_check")
        }
        assertEquals(item,observed)
        assertEquals(5,i)
        i=0
        val totals=listOf(item,null,item,item.copy(total=599900L),item.copy(total=599900L))
        assertEquals(599900L, observeCartRows<SkuRow>(Store.JD,item,true,{it},{}) {
            totals[i++] ?: throw CompareHold("重读","check_missing")
        }.total)
        assertEquals(5,i)
        try {
            observeCartRows<SkuRow>(Store.TB,item,true,{it},{}) { item.copy(qty=2) }
            fail("changed quantity")
        } catch (e:CompareHold) { assertTrue(e.restart) }
        i=0
        try {
            observeCartRows<SkuRow>(Store.TB,info={it},trace={}) { i++; throw CompareHold("请先完成登录") }
            fail("protected")
        } catch (e:CompareHold) { assertEquals(1,i) }
    }

    @Test fun recordedGreyArrowsAreNotOfferLinks() {
        for ((path,rect,expected) in listOf(
            Triple("taobao-cart-048.png",Box(495,665,903,704),899),
            Triple("cart-053/selected.png",Box(542,871,1054,910),1079),
            Triple("cart-051/selected.png",Box(494,665,842,705),840)
        )) {
            val image=Recorded(path)
            fun arrow(r: Box)=CartSpecArrow.find(image.width,image.height,r,image::getRGB)
            val found=requireNotNull(arrow(rect)) { path }
            assertTrue("$path $found",kotlin.math.abs(found.x-expected)<15)
            val test=Box(found.left-image.width/30,found.top-image.height/180,found.right,found.bottom+image.height/180)
            assertEquals("fresh $path",found,arrow(test))
            assertNull(arrow(Box(1104,824,1209,864)))
            assertNull(arrow(Box(525,1191,866,1234)))
        }
    }

    @Test fun selectedRecordedTaobaoRowBindsToItsOwnArrowNotAmountDetail() {
        val json=JSONObject(javaClass.getResourceAsStream("/cart-051/evidence.json")!!.bufferedReader().readText())
        val shot=json.getJSONObject("frames").getJSONObject("selected")
        val image=Recorded("cart-051/selected.png")
        val pixels=IntArray(192*2079) { image.getRGB(it%192,277+it/192) }
        val checks=CompareCartChecks.detect(1280,2772,pixels,192,277)
        val words=CompareImages.ocr(shot.getJSONArray("words"))
        // This recorded frame has a readable checkout count and no row chip in OCR.
        val qty=Cell("×1",Box(1150,570,1220,650))
        fun read(cells:List<Cell>)=CartSku.locate(Store.TB,1280,2772,cells) {
            CartSpecArrow.find(1280,2772,it.rect,image::getRGB)
        }
        val item=read(words+checks+qty)
        assertTrue(item.sku.contains("16GB+1TB"))
        assertEquals(949900L,item.total)
        assertTrue(item.crop.bottom<740)
        assertFails { read(words+qty) }
        assertEquals(1,read(words+checks).qty)
        assertEquals(1,read(words+checks+qty.copy(text="×2")).qty)
        assertFails { read(words.filterNot { "结算" in it.text }+checks+qty) }
        try { read(words+checks+qty+Cell("已选复选框",Box(40,1800,85,1845),true)); fail("extra") }
        catch (e:CompareHold) { assertTrue(e.observation.startsWith("extra_check")) }
    }

    @Test fun recordedJdUsesCheckoutAndRefusesMissingDecimal() {
        val shot=JSONObject(javaClass.getResourceAsStream("/cart-053/evidence.json")!!.bufferedReader().readText())
        val image=Recorded("cart-053/selected.png")
        val pixels=IntArray(192*2079) { image.getRGB(it%192,277+it/192) }
        val checks=CompareCartChecks.detect(1280,2772,pixels,192,277)
        val words=CompareImages.ocr(shot.getJSONArray("words"))
        val item=CartSku.locate(Store.JD,1280,2772,words+checks) {
            CartSpecArrow.find(1280,2772,it.rect,image::getRGB)
        }
        assertEquals(1,item.qty)
        assertEquals("冰川蓝色,256GB,官方标配",item.sku)
        assertNull(item.total)
        val zoom=listOf(Cell("全选",Box(117,2447,201,2491)),Cell("¥10788.00",Box(636,2414,907,2467)))
        assertEquals(1078800L,CartSku.fallbackTotal(Store.JD,words,1280,2772,zoom))
        assertNull(CartSku.fallbackTotal(Store.JD,words,1280,2772,words))
        assertNull(CartSku.fallbackTotal(Store.JD,words,1280,2772,zoom+zoom.last()))
    }

    @Test fun firstImageLocatorUsesTheRealJdArrowAndCheckoutWithChangedOcrLayout() {
        val shot=JSONObject(javaClass.getResourceAsStream("/cart-053/evidence.json")!!.bufferedReader().readText())
        val image=Recorded("cart-053/selected.png")
        val w=image.width
        val h=image.height
        val pixels=IntArray(192*2079) { image.getRGB(it%192,277+it/192) }
        val check=CompareCartChecks.detect(w,h,pixels,192,277).single()
        val words=CompareImages.ocr(shot.getJSONArray("words"))
        val spec=words.single { "冰川蓝色" in it.text }
        val original=words.single { "iPhone" in it.text }
        fun arrow(c:Cell)=CartSpecArrow.find(w,h,c.rect,image::getRGB)
        // Change only OCR inputs. Do not present these variants as real phone captures.
        for (title in listOf(original.text,"国家补贴 小米手机","国家补贴 运动鞋")) {
            for (dy in listOf(check.y-spec.y,115,116)) {
                val b=check.rect
                val offset=spec.y+dy-check.y
                val moved=check.copy(rect=Box(b.left,b.top+offset,b.right,b.bottom+offset))
                val cells=words.map { if (it==original) it.copy(text=title) else it }+moved+
                    Cell("",Box(47,609,93,651),true)+Cell("品牌官方旗舰店",Box(155,608,471,652))
                val scene=CartScene.prepare(Store.JD,7,w,h,cells,::arrow) { byteArrayOf(1) }
                fun id(c:Cell)=scene.parts.indexOfFirst { it.cell==c }+1
                val result=JSONObject().put("action","OPEN_SPEC")
                    .put("title",id(original.copy(text=title))).put("spec",id(spec)).put("mark",id(moved))
                val focus=requireNotNull(scene.choice(result))
                val row=focus.bind(w,h,cells,::arrow)
                assertEquals(title,row.title)
                assertEquals(1,row.qty)
                assertEquals(spec.text,row.sku)
                assertEquals(arrow(spec),row.arrow)
            }
        }
    }

    @Test fun recordedJdAppearanceHeadingAndConfirmationBoundTheReadOnlyCrop() {
        val data=JSONObject(javaClass.getResourceAsStream("/jd-sku-049-before.json")!!.bufferedReader().readText())
        val box=requireNotNull(CartSku.panel(CompareImages.ocr(data.getJSONArray("records")),1280,2772))
        assertTrue(box.top<=1332 && box.bottom<=2550)
        assertTrue(box.contains(Box(202,1845,273,1881)))
    }

    @Test fun greySkuNeedsOneBoundRowAndOneCheckedItem() {
        val cart=sampleCart(Store.JD,1)
        val arrow=Box(611,470,626,478)
        fun read(cells:List<Cell>)=CartSku.locate(Store.JD,1000,2000,cells) {
            if (it.text.contains("EU42")) arrow else null
        }
        val item=read(cart.cells)
        assertEquals("曜石黑 EU42",item.sku)
        assertEquals(2,item.qty)
        assertEquals(119800L,item.total)
        assertFalse(item.stable(item.copy(qty=1)))
        assertFalse(item.stable(item.copy(sku="EU41")))
        assertFalse(item.stable(item.copy(arrow=Box(611,570,626,578))))
        assertFails { read(sampleCart(Store.JD,2,selected=false).cells) }
        assertFails { read(cart.cells+Cell("",Box(55,930,99,980),true)) }
        assertFails { read(cart.cells.map { if(it.text.contains("EU42"))it.copy(text="优惠明细 EU42") else it }) }
    }

    @Test fun requiresRealSpecSheetNotCartOrCheckout() {
        val panel=screen(Store.TB,1,node("颜色分类",40,520),node("星河蓝",150,690),node("容量",40,820),
            node("256GB",230,977),node("确定",150,1780))
        assertNotNull(CartSku.panel(panel.cells,1000,2000))
        assertNull(CartSku.panel(panel.cells.dropLast(1),1000,2000))
        assertNull(CartSku.panel(sampleCart(Store.TB,2).cells,1000,2000))
        assertNull(CartSku.panel(panel.cells+Cell("立即购买",Box(150,1660,650,1760)),1000,2000))
    }

    @Test fun onlyAnExplicitlyPausedTaskReleasesTheBall() {
        val state=JSONObject().put("ready",true).put("active_task_id","old")
        assertEquals("old",CompareGate.read(state).task)
        state.put("active_task_status","PAUSED")
        assertEquals("ready",CompareGate.read(state).state)
        state.put("queued_task_ids",JSONArray(listOf("new")))
        assertEquals("queued",CompareGate.read(state).state)
        state.put("active_task_status","HUMAN_WAIT")
        assertEquals("chat",CompareGate.read(state).state)
        assertEquals("waiting",CompareGate.read(JSONObject()).state)
    }

    private fun assertFails(read: ()->Unit) {
        try { read();fail("Ambiguous row must stop") } catch (_:CompareHold) {}
    }
}
