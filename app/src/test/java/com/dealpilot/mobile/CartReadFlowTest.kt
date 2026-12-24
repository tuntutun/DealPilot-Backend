package com.dealpilot.mobile

import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.runBlocking
import org.junit.Assert.*
import org.junit.Test

/** Replay platform transitions at the cart reader boundary, with no merchant connection or gestures. */
class CartReadFlowTest {
    private val stores=listOf(Store.TB,Store.JD)
    private class Cart(val store:Store, val name:String="小米1…"):CartReadPort {
        val calls=mutableListOf<String>()
        val item=SkuRow(name,"白色 512GB","小米官方店",2,Box(100,350,970,540),
            Box(670,470,688,480),null,Box(400,370,740,420))
        var after:SkuRow=item
        var pauseOnce:CartVisit?=null
        var pauseOnBack=false
        var missingTitle=false
        var transition=false
        private var frame=0L
        override suspend fun stableRow(site:Store,saved:SkuRow?,entry:ComparePage?):CartFrame {
            assertEquals(store,site)
            calls+="cart"
            val row=if (saved==null) item else after
            return CartFrame(sampleCart(store,++frame),row,row.copy(),byteArrayOf(1),listOf(row.title))
        }
        override suspend fun openCartVisit(site:Store,frame:CartFrame,kind:CartVisit,sent:()->Unit) {
            assertEquals(store,site)
            calls+="tap $kind"
            sent()
            if (pauseOnce==kind) { pauseOnce=null; throw CompareHold("已暂停") }
        }
        override suspend fun observeVisit(site:Store,kind:CartVisit,row:SkuRow):CartVisitRead {
            assertTrue(item.sameProduct(row))
            calls+="observe $kind"
            val p=screen(site,++frame,node("商品",120,100))
            return if (kind==CartVisit.TITLE) CartVisitRead(p,title=if (missingTitle) null
                else TitleRead(listOf("小米17 Pro 手机"),byteArrayOf(3)))
            else {
                var ticks=0L
                awaitCartRead("sheet",{ticks},{},{ticks+=140},hint="未打开") {
                    when {
                        !transition -> true
                        ticks==0L -> throw CompareHold("页面正在切换，请确认后继续","window_switch")
                        ticks==140L -> throw CompareHold("页面正在变化","frame_changed")
                        ticks==280L -> null
                        else -> true
                    }
                }
                CartVisitRead(p,options=OptionsRead(listOf("白色","512GB"),listOf("白色","黑色","512GB","256GB"),byteArrayOf(2)))
            }
        }
        override suspend fun leaveVisit(site:Store,read:CartVisitRead,sent:()->Unit) {
            calls+="back"
            sent()
            if (pauseOnBack) { pauseOnBack=false; throw CompareHold("暂停返回") }
        }
    }

    @Test fun targetCartShortTitleStillBindsToTheSameRowBeforeOpeningGrayControl() = runBlocking {
        for (site in stores) {
            val cart=Cart(site)
            val e=CartReadFlow(target=site).read(cart,site,{})
            assertEquals(listOf("cart","tap TITLE","observe TITLE","back","cart","tap OPTIONS","observe OPTIONS","back","cart"),cart.calls)
            assertEquals(listOf("白色","512GB"),e.selected)
            assertEquals(2,e.row.qty)
            assertEquals("小米1…",e.row.title)
            assertEquals(listOf("小米17 Pro 手机"),e.detailTitles)
            assertArrayEquals(byteArrayOf(1),e.rowPhoto)
            assertArrayEquals(byteArrayOf(2),e.sheetPhoto)
            assertArrayEquals(byteArrayOf(3),e.detailPhoto)
        }
    }

    @Test fun sourceReadsOnlyTheSheetEvenForShortAndModelLessTitles() = runBlocking {
        for (site in Store.entries) for (name in listOf("X201 运动鞋","小米1…","袜子","纯棉浴巾")) {
            val cart=Cart(site,name).apply { transition=true }
            val flow=CompareRun(site,if (site==Store.JD) Store.TB else Store.JD,CompareClock { 0 },emptyList(),0,true).cartRead
            val e=flow.read(cart,site,{})
            assertEquals(listOf("cart","tap OPTIONS","observe OPTIONS","back","cart"),cart.calls)
            assertNull(e.detailPhoto)
            assertFalse(flow.pending(site))
            assertTrue(e.detailTitles.isEmpty())
            assertEquals(listOf("白色","512GB"),e.selected)
            assertEquals(2,e.row.qty)
        }
    }

    @Test fun sourceResumeNeverOpensTitleAndRechecksOriginalRow() = runBlocking {
        for (site in stores) {
            val cart=Cart(site).apply { pauseOnce=CartVisit.OPTIONS }
            val flow=CartReadFlow()
            try { flow.read(cart,site,{}); fail("pause") } catch (_:CompareHold) {}
            cart.after=cart.item.copy(qty=3)
            try { flow.read(cart,site,{}); fail("quantity changed") }
            catch (hold:CompareHold) { assertEquals("row_changed",hold.observation) }
            assertEquals(listOf("cart","tap OPTIONS","observe OPTIONS","back","cart"),cart.calls)
        }
    }

    @Test fun interruptionAfterDispatchAndAfterBackOnlyResumesObservation() = runBlocking {
        for (site in stores) for (kind in CartVisit.entries) {
            val cart=Cart(site).apply { pauseOnce=kind }
            val flow=CartReadFlow(target=site)
            try { flow.read(cart,site,{}); fail("pause") } catch (_:CompareHold) {}
            assertTrue(flow.pending(site))
            cart.pauseOnBack=true
            try { flow.read(cart,site,{}); fail("pause after back") } catch (_:CompareHold) {}
            assertTrue(flow.pending(site))
            flow.read(cart,site,{})
            assertFalse(flow.pending(site))
            assertEquals(1,cart.calls.count { it=="tap TITLE" })
            assertEquals(1,cart.calls.count { it=="tap OPTIONS" })
            assertEquals(2,cart.calls.count { it=="back" })
        }
    }

    @Test fun returningToAnotherProductOrChangedSkuNeverOpensItsArrow() = runBlocking {
        for (site in stores) for (mismatch in 0..4) {
            val cart=Cart(site)
            cart.after=when (mismatch) {
                0 -> cart.item.copy(sku="黑色 256GB")
                1 -> cart.item.copy(shop="另一家店")
                2 -> cart.item.copy(qty=1)
                3 -> cart.item.copy(title="小米17")
                else -> { cart.missingTitle=true; cart.item }
            }
            try { CartReadFlow(target=site).read(cart,site,{}); fail("changed") }
            catch (e:CompareHold) { assertTrue(e.restart) }
            assertTrue(cart.calls.contains("back"))
            assertFalse(cart.calls.contains("tap OPTIONS"))
        }
    }

    @Test fun boundedObservationDoesNotMaskCancellationOrSecurityStops() = runBlocking {
        var now=0L
        try {
            awaitCartRead<Int>("sheet",{now},{},{now+=200},timeout=1000,hint="规格面板未出现") {
                throw CompareHold("短暂切换","window_switch")
            }
            fail("no sheet")
        } catch (e:CompareHold) { assertEquals("cart_timeout_sheet",e.observation) }
        assertTrue(now in 1000..1200)
        for (e in listOf(CompareHold("请先登录"),CompareHold("数量已变","row_changed",true),CancellationException("pause"))) {
            try { awaitCartRead<Int>("detail",{0L},{},{fail("retried")},hint="人工确认") { throw e }; fail("unsafe") }
            catch (actual:Exception) { assertSame(e,actual) }
        }
    }

    @Test fun detailMustHaveProductControlsAndNoCartOrCheckout() {
        for (site in stores) {
            val p=screen(site,1,node("商品",0,100))
            val buy=Cell("加入购物车",Box(640,1750,810,1850))
            assertTrue(CartTitle.productPage(p,listOf(buy)))
            assertFalse(CartTitle.productPage(p,emptyList()))
            assertFalse(CartTitle.productPage(sampleCart(site,2),listOf(buy)))
            assertFalse(CartTitle.productPage(p,listOf(buy,buy.copy(text="提交订单"))))
            val panel=listOf(Cell("净含量",Box(42,950,310,1000)),Cell("120g",Box(50,1110,245,1180)),
                Cell("确认规格",Box(30,1690,950,1780)))
            assertNotNull(CartSku.panel(panel,1000,2000))
            assertNull(CartSku.panel(panel+buy,1000,2000))
        }
    }

    @Test fun mergedQuantityRequiresAnIndependentTitleOnlyOcrBox() {
        val item=Cart(Store.TB,"小米17 Ultra…").item.copy(titleBox=null)
        val line=Cell("小米17",Box(410,370,600,415))
        assertEquals(line.rect,CartTitleGuard.bindFragment(item,1000,listOf(line)))
        assertNull(CartTitleGuard.bindFragment(item,1000,listOf(line.copy(text="小米17 x2"))))
        assertNull(CartTitleGuard.bindFragment(item,1000,listOf(line.copy(text="小米18"))))
        assertNull(CartTitleGuard.bindFragment(item,1000,listOf(line.copy(rect=Box(410,370,960,415)))))
        assertNull(CartTitleGuard.bindFragment(item,1000,listOf(line.copy(rect=item.arrow))))
    }

    @Test fun unrelatedRecommendationsAndPrivateFieldsCannotSupplyTitles() {
        val item=Cart(Store.TB).item
        val title=Cell("小米17 Pro 手机",Box(40,900,930,980))
        val caption=Cell("已选 黑色 256GB",Box(40,1110,660,1160),selected=true)
        val related=Cell("猜你喜欢",Box(50,1200,270,1260))
        val ad=Cell("小米18 新款白色 256GB",Box(51,1270,880,1340))
        val words=listOf(caption,related,ad)
        assertNull(CartTitle.region(item,words,1000,2000))
        assertEquals(listOf(title.text),CartTitle.region(item,words+title,1000,2000)!!.titles)
        assertNull(CartTitle.region(item,words+title+Cell("配送至",title.rect),1000,2000))
        assertNull(CartTitle.region(item,words+title.copy(text="其他品牌17 Pro 手机"),1000,2000))
        for (s in listOf("小米1","小米1…","小米 1...","Apple iPh…","国补 小米1")) assertTrue(s,CartTitle.incomplete(s))
        for (s in listOf("Apple iPhone 18 Pro Max","小米17 Ultra","X201 运动鞋")) assertFalse(s,CartTitle.incomplete(s))
    }
}
