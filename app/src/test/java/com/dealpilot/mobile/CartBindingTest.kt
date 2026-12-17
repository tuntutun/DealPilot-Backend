package com.dealpilot.mobile

import org.json.JSONObject
import org.junit.Assert.*
import org.junit.Test

class CartBindingTest {
    private val arrow=Box(611,470,626,478)
    private val cart=sampleCart(Store.TB,1).cells
    private val header=Cell("星河数码 >",Box(150,256,478,306))
    private val headerMark=Cell("复选框",Box(50,250,110,310),true)
    private val itemMark=cart.single { it.checked==true }
    private val title=cart.single { it.text.startsWith("运动鞋") }
    private val qty=cart.single { it.text.startsWith("×") }
    private val checkout=cart.single { "结算" in it.text }

    private fun read(cells:List<Cell>)=CartSku.locate(Store.TB,1000,2000,cells) {
        if ("EU42" in it.text) arrow else null
    }
    private fun stopped(code:String,work:()->Unit) {
        try { work(); fail("expected $code") }
        catch (e:CompareHold) { assertTrue(e.observation,e.observation.startsWith(code)) }
    }

    @Test fun shopOwnershipRequiresAnAdjacentHeaderNotAProductOrLooseCheck() {
        val cells=cart.filterNot { "旗舰店" in it.text }+headerMark
        val row=read(cells+header)
        assertEquals("星河数码",row.shop)
        assertEquals(title.rect,row.titleBox)
        stopped("extra_check") { read(cells) }
        stopped("extra_check") { read(cells+header+Cell("另一件商品",Box(390,315,710,350))) }
        stopped("extra_check") { read(cells+header+Cell("×2",Box(790,254,856,300))) }
        stopped("extra_check") { read(cells+header+headerMark.copy(rect=Box(51,620,110,680))) }
        stopped("extra_check") { read(cart+headerMark.copy(rect=Box(50,375,110,420))) }
        stopped("row_missing") { read(cells+header-itemMark) }
        val second=listOf(title,qty,itemMark,cart.single { "EU42" in it.text }).map { cell ->
            cell.copy(rect=cell.rect.copy(top=cell.rect.top+320,bottom=cell.rect.bottom+320))
        }
        try {
            CartSku.locate(Store.TB,1000,2000,cells+header+second) {
                if ("EU42" in it.text) arrow.copy(top=it.y-4,bottom=it.y+4) else null
            }
            fail("second product ignored")
        } catch (e:CompareHold) { assertTrue(e.hint.contains("勾选了多件商品")) }
    }

    @Test fun shortTruncatedAndWrappedTitlesExposeOneRealWordBox() {
        val short=Cell("耳机",Box(405,375,475,417))
        val first=Cell("星河无线降噪耳机",Box(405,315,723,355))
        val last=Cell("第二代…",Box(405,375,597,417))
        assertEquals(short.rect,read(cart-title+short).titleBox)
        val row=read(cart-title+last+first)
        assertEquals("星河无线降噪耳机 第二代…",row.title)
        assertEquals(first.rect,row.titleBox)
        assertTrue(row.crop.contains(first.rect))
        val split=read(cart-title+short+Cell("Pro",Box(486,375,540,417)))
        assertEquals("耳机 Pro",split.title)
        assertNull(read(cart-title+title.copy(text="耳机 · 找相似")).titleBox)
        stopped("row_missing") { read(cart-title+title.copy(text="立即下单")) }
    }

    @Test fun separateCountsMustBeLocalAndBareDigitsNeedBothStepperButtons() {
        val minus=Cell("−",Box(762,545,790,584))
        val plus=Cell("+",Box(882,545,910,584))
        val digit=Cell("2",Box(823,547,845,581))
        val bare=cart-qty+digit
        assertEquals(2,read(bare+minus+plus).qty)
        stopped("row_missing") { read(bare+plus) }
        stopped("row_missing") { read(bare+minus) }
        stopped("row_missing") { read(cart-qty+Cell("返赠 ×2",Box(801,501,970,545))) }
        stopped("row_missing") { read(cart-qty+Cell("另一件商品",Box(405,584,763,634))+
            Cell("×2",Box(789,584,850,632))) }
        val combined=read(cart-qty-title+title.copy(text="星河耳机 x2"))
        assertEquals("星河耳机",combined.title)
        assertNull(combined.titleBox)
    }

    @Test fun partialNativeChecksDoNotMaskTheItemAndDisagreementStopsBothReadAndInventory() {
        val lines=cart.filterNot { it.checked!=null || it==checkout || it==title || it==qty || "旗舰店" in it.text }
        val native=listOf(headerMark,header,checkout,title,qty,Cell("实付95元",Box(350,1590,591,1645)))
        val pixels=listOf(itemMark,headerMark.copy(rect=Box(55,252,108,309)))
        val merged=CompareImages.cartCells(1000,2000,lines,native,pixels)
        assertEquals(2,merged.count { it.checked==true })
        assertFalse(merged.any { "实付" in it.text })
        assertEquals(title.text,read(merged).title)
        assertEquals(119800L,read(merged).total)
        stopped("check_conflict") {
            CompareImages.cartCells(1000,2000,lines,native+itemMark.copy(checked=false),pixels)
        }
        stopped("checkout_conflict") {
            CompareImages.cartCells(1000,2000,lines+checkout.copy(text="结算(1)"),native,pixels)
        }
        val unchecked=CompareImages.cartCells(1000,2000,lines,
            listOf(headerMark.copy(checked=false),header,title,qty,checkout.copy(text="去结算(0)")),
            listOf(itemMark.copy(checked=false)))
        val slice=CartSku.inventory(Store.TB,1000,2000,unchecked,{false}) { if ("EU42" in it.text) arrow else null }
        assertFalse(slice.rows.single().checked)
        assertEquals(itemMark.rect,slice.rows.single().box)
        stopped("check_missing") { read(unchecked) }
    }

    @Test fun dimmedRecordedTaobaoStillFindsTheCheckedRowAndThreeEmptyRings() {
        val path="cart-grey-079"
        val image=Class.forName("javax.imageio.ImageIO").getMethod("read",java.net.URL::class.java)
            .invoke(null,javaClass.classLoader!!.getResource("$path/screen.png"))
        val rgb=image.javaClass.getMethod("getRGB",Int::class.javaPrimitiveType,Int::class.javaPrimitiveType)
        fun pixel(x:Int,y:Int)=rgb.invoke(image,x,y) as Int
        val data=JSONObject(javaClass.getResourceAsStream("/$path/ocr.json")!!.bufferedReader().use { it.readText() })
        val cells=CompareImages.ocr(data.getJSONArray("records"))
        val pixels=IntArray(162*1755) { pixel(it%162,234+it/162) }
        val marks=CompareCartChecks.detect(1080,2340,pixels,162,234)
        assertEquals(4,marks.size)
        assertEquals(1,marks.count { it.checked==true })
        val row=CartSku.locate(Store.TB,1080,2340,cells+marks) {
            CartSpecArrow.find(1080,2340,it.rect,::pixel)
        }
        assertTrue(row.sku.contains("16GB+1TB"))
        assertEquals(1,row.qty)
        assertFalse(row.title.endsWith("x1"))
        assertNull(row.titleBox)
    }

    @Test fun greyChevronRejectsAnAntialiasedLetterAtMultipleScales() {
        for (w in listOf(720,1080,1440)) {
            val h=w*2
            val s=w/120
            val x=w*2/3
            val y=h/3
            val line=Box(w/3,y-3*s,x+2*s,y+3*s)
            fun arrowInk(dark:Boolean)=CartSpecArrow.find(w,h,line) { col,row ->
                val dx=kotlin.math.abs(col-x)
                val dy=row-y
                when {
                    dark && dx<s/2 && dy==0 -> 0x121212
                    dx<=s && kotlin.math.abs(dy-(s/2-dx))<=maxOf(1,s/6) -> 0x888888
                    else -> 0xffffff
                }
            }
            assertNotNull("width=$w",arrowInk(false))
            assertNull("width=$w",arrowInk(true))
        }
    }
}
