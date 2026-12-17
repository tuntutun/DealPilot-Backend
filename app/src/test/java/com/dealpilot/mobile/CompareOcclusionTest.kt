package com.dealpilot.mobile

import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.runBlocking
import org.json.JSONObject
import org.junit.Assert.*
import org.junit.Test

class CompareOcclusionTest {
    private val display=Box(0,0,1280,2772)
    private val menu=CompareLayer(2610,3,CoverSource.SYSTEM,Box(0,351,157,645))
    private val bars=listOf(
        CompareLayer(2605,3,CoverSource.SYSTEM,Box(0,0,1280,152)),
        CompareLayer(2596,3,CoverSource.SYSTEM,Box(0,2693,1280,2772))
    )
    private fun masks(vararg layers: CompareLayer)=CompareMask(display,bars+layers.toList())
    private val mark=Cell("已选复选框",Box(55,690,123,758),checked=true)
    private val spec=Cell("16GB+1TB",Box(494,665,842,705))
    private val footer=Cell("结算(1)",Box(942,2380,1240,2500))
    private val row=SkuRow("测试手机",spec.text,"手机官方店",1,Box(128,580,1240,733),Box(830,675,855,702),949900L)

    private fun blocked(field: String, check: ()->Unit) {
        try { check(); fail("accepted covered $field") }
        catch (e: CompareObstruction) { assertTrue(e.hint,e.hint.contains(field)) }
    }

    @Test fun edgeMenuIsNotEvidenceAndDoesNotBlockAnotherRow() {
        val mask=masks(menu)
        val oldMiddle=Box(0,display.height/12,display.width,display.height-display.height/12)
        repeat(8) {
            assertTrue(oldMiddle.overlaps(menu.box))
            mask.requireIsolated()
            val covered=Cell("店铺全选",Box(55,472,123,540),checked=true)
            val original=listOf(covered,mark,spec,footer)
            mask.selectedRow(original,1280,2772)
            assertEquals(listOf(mark,spec,footer),mask.visible(original))
            mask.row(row,1280,2772)
            mask.footer(original,1280,2772,true)
            mask.requireVisible(row.arrow,"灰色规格箭头")
        }
    }

    @Test fun recordedCartRowsStillResolveWithOnlyUncoveredPixelsAndCells() {
        for (pair in listOf("cart-051" to Store.TB,"cart-053" to Store.JD)) {
            val id=pair.first
            val source=javaClass.getResourceAsStream("/$id/evidence.json")!!.bufferedReader().use { it.readText() }
            val json=JSONObject(source)
            val selected=json.optJSONObject("frames")?.getJSONObject("selected") ?: json
            val mask=masks(menu)
            val data=Class.forName("javax.imageio.ImageIO").getMethod("read",java.net.URL::class.java)
                .invoke(null,javaClass.classLoader!!.getResource("$id/selected.png"))
            val rgb=data.javaClass.getMethod("getRGB",Int::class.javaPrimitiveType,Int::class.javaPrimitiveType)
            fun pixel(x:Int,y:Int):Int=if(mask.covers(Box(x,y,x+1,y+1))) -1 else rgb.invoke(data,x,y) as Int
            val pixels=IntArray(192*2079) { pixel(it%192,277+it/192) }
            val checks=CompareCartChecks.detect(1280,2772,pixels,192,277)
            val qty=if(pair.second==Store.TB) listOf(Cell("×1",Box(1150,570,1220,650))) else emptyList()
            val words=CompareImages.ocr(selected.getJSONArray("words"))+checks+qty
            mask.selectedRow(words,1280,2772)
            val item=CartSku.locate(pair.second,1280,2772,mask.visible(words),
                { CartSku.stepper(1280,2772,it,::pixel) }) {
                    CartSpecArrow.find(1280,2772,it.rect,::pixel)
                }
            mask.row(item,1280,2772)
            mask.footer(words,1280,2772,true)
            assertEquals(1,item.qty)
            if (pair.second==Store.TB) assertEquals(949900L,item.total)
            else assertEquals("冰川蓝色,256GB,官方标配",item.sku)
        }
    }

    @Test fun actualControlOrPriceObstructionIsNotWaived() {
        val hidden=masks(menu.copy(box=Box(0,665,157,960)))
        blocked("左侧系统浮窗挡住了商品勾选框") { hidden.selectedRow(listOf(mark,spec),1280,2772) }
        blocked("灰色规格箭头") { masks(menu.copy(box=row.arrow)).row(row,1280,2772) }
        val keyboard=masks(menu.copy(box=Box(0,1850,1280,2772),source=CoverSource.KEYBOARD))
        blocked("键盘挡住了底部结算件数") { keyboard.footer(listOf(footer),1280,2772,true) }
        val price=masks(menu.copy(box=Box(480,2350,695,2480)))
        price.footer(listOf(footer),1280,2772,false)
        blocked("购物车合计") { price.footer(listOf(footer),1280,2772,true) }
        blocked("DP 悬浮窗") { masks(menu.copy(source=CoverSource.OWN)).requireIsolated() }
        blocked("购物页面") { masks(menu.copy(box=display,source=CoverSource.OTHER)).requireIsolated() }
    }

    @Test fun masksAreCombinedAndActionChecksFullControlEvenIfItsCenterIsFree() {
        val action=Box(200,1900,1070,2040)
        val later=masks(menu.copy(box=Box(1050,1920,1280,2030)))
        assertFalse(later.covers(Box(action.x,action.y,action.x+1,action.y+1)))
        val union=masks(menu).union(later)
        assertTrue(union.covers(menu.box))
        blocked("加入购物车按钮") { union.requireVisible(action,"加入购物车按钮") }
        val expected=ExpectedEvent(Store.JD,1,800,action,window=17)
        assertTrue(expected.accepts(Store.JD.pkg,1,500,action,"",17))
        assertFalse(expected.accepts(Store.JD.pkg,1,500,action,"",18))
    }

    @Test fun onlyWindowMetadataIsPolledAndMessageShownOnce() = runBlocking {
        for (duration in listOf(1000L,3500L,20000L)) {
            var clock=0L
            var reads=0
            val notices=mutableListOf<String>()
            fun current()=if(clock<duration) masks(menu.copy(box=row.arrow)) else masks()
            val wait=CoverWait({clock},{clock+=250},{ notices+=it },{})
            try {
                wait.read(::current) {
                    reads++
                    current().requireVisible(row.arrow,"规格箭头")
                }
                assertEquals(duration,clock)
                assertEquals(2,reads)
            } catch (e: CompareHold) {
                assertEquals(10000L,clock)
                assertEquals(1,reads)
                assertTrue(e.hint.contains("点继续"))
            }
            assertEquals(if(duration<2000) 0 else 1,notices.count { it.isNotEmpty() })
            if (notices.isNotEmpty()) assertEquals("",notices.last())
        }
    }

    @Test fun manualTakeoverStopsWithoutRetry() = runBlocking {
        var attempts=0
        val wait=CoverWait({0L},{throw CancellationException()},{},{})
        try {
            wait.read({masks()}) {
                attempts++
                masks(menu).requireVisible(menu.box,"商品勾选框")
            }
            fail("manual takeover lost")
        } catch (_: CancellationException) { assertEquals(1,attempts) }
    }
}
