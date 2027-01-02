package com.dealpilot.mobile

import kotlinx.coroutines.runBlocking
import org.json.JSONArray
import org.json.JSONObject
import org.junit.Assert.*
import org.junit.Test

class CartArrivalTest {
    private val stores=listOf(Store.JD,Store.TB)
    private fun activity(site:Store)=if (site==Store.JD) "com.jd.lib.cart.ShoppingCartNewActivity"
        else "com.taobao.android.trade.cart.CartActivity"

    @Test fun onlyOneEarlyDetachedCallbackCanWaitForTheCart() {
        for (site in stores) {
            val arrival=CartArrival()
            val icon=Box(50,1750,150,1850)
            assertFalse(arrival.deferDetached(site,7,null,1113,1113))
            arrival.sent(site,7,1000)
            assertFalse(arrival.deferDetached(site,7,icon,1113,1113))
            assertFalse(arrival.deferDetached(site,8,null,1113,1113))
            assertTrue(arrival.deferDetached(site,7,null,1113,1113))
            assertFalse(arrival.deferDetached(site,7,null,1120,1120))
            arrival.destination(site,8,activity(site),1150)
            assertTrue(arrival.callback(site,7,icon,Box(44,1700,160,1860),1155,1160))
            assertFalse(arrival.callback(site,7,icon,Box(0,1700,990,1900),1155,1160))
        }
    }

    @Test fun onlyAnAcceptedCartTapCanAcknowledgeItsSmallerChildOrDetachedSource() {
        for (site in stores) {
            val arrival=CartArrival()
            val button=Box(52,1750,192,1930)
            val caption=Box(66,1890,155,1920)
            val event=ExpectedEvent(site,1,1800,button,window=6471,cart=arrival)
            fun click(box:Box?,window:Int=6471,at:Long=1100,touch:Boolean=false)=
                event.accepts(site.pkg,1,at,box,"",window,at-8,at,touching=touch)
            assertFalse(click(caption))
            arrival.sent(site,6471,1000)
            assertTrue(click(caption))
            assertFalse(click(caption,touch=true))
            assertFalse(click(caption,6479))
            assertFalse(click(caption,at=1801))
            assertFalse(click(null))
            arrival.destination(site,6479,"com.other.CartActivity",1050)
            assertFalse(click(null))
            arrival.destination(site,6479,activity(site),1060)
            assertTrue(click(null))
            assertFalse(click(Box(410,1760,905,1910)))
            assertFalse(click(null,6479))
            assertFalse(event.copy(cart=null).accepts(site.pkg,1,1100,caption,"",6471,1092,1100))
            arrival.reset()
            assertFalse(click(caption))
        }
    }

    @Test fun onlyTheConfirmedCartActivityCanRefreshAnUnsettledFirstRead() {
        for (site in stores) {
            val arrival=CartArrival()
            fun shift(dy:Int,window:Int=6479,at:Long=1250,dx:Int=0)=arrival.passive(site,window,dx,dy,at,at+50)
            arrival.sent(site,6471,1000)
            assertFalse(shift(211))
            arrival.destination(site,6479,activity(site),1100)
            assertFalse(shift(211,6471))
            assertFalse(shift(211,dx=3))
            assertFalse(shift(211,at=1090))
            assertFalse(arrival.passive(stores.first { it!=site },6479,0,211,1250,1300))
            assertTrue(shift(211))
            assertTrue(shift(25,at=1450))
            assertEquals(2,arrival.layouts)
            assertFalse(shift(80,at=1460))
            assertFalse(shift(0,at=11298))
            arrival.settled()
            assertFalse(shift(0,at=1480))
            arrival.reset()
            assertEquals(0,arrival.layouts)
            assertFalse(shift(0,at=1500))
        }
    }

    @Test fun sparseWindowAloneNeverEstablishesArrivalOrQuantity() {
        for (site in stores) {
            val page=screen(site,2,*Array(5){ node("",100,300+it*50) })
            val arrival=CartArrival()
            assertFalse(arrival.candidate(site,page))
            arrival.sent(site,0,1000)
            assertTrue(arrival.candidate(site,page))
            assertFalse(arrival.inspection(site,page))
            val footer=Cell("结算(2)",Box(705,1750,950,1840))
            val heading=Cell("购物车(99)",Box(60,120,380,180))
            val empty=Cell("购物车还是空的",Box(225,400,710,465))
            val button=Cell("加入购物车",Box(210,1750,540,1850))
            val full=listOf(heading,footer)
            for (lines in listOf(listOf(heading),listOf(footer),full+button,listOf(heading,footer.copy(rect=Box(705,750,950,840))))) {
                assertFalse(arrival.inspected(site,page,CartSurface.visual(lines,page.width,page.height)))
                assertFalse(arrival.inspection(site,page))
            }
            assertTrue(CartSurface.visual(listOf(heading,empty),1000,2000))
            assertTrue(arrival.inspected(site,page,CartSurface.visual(full,page.width,page.height)))
            assertTrue(arrival.inspection(site,page))
            assertEquals(0,page.qty)
            assertFalse(arrival.inspection(site,screen(site,3,node("立即购买",550,1760))))
            assertFalse(arrival.inspection(site,screen(stores.first { it!=site },4)))
            arrival.destination(site,page.window,"some.OtherActivity",1500)
            assertFalse(arrival.inspection(site,page))
        }
    }

    private val journal=object:ReplayJournal {
        override fun store(operation:String,site:Store,kind:String):Boolean=error("unexpected write")
        override fun clear(operation:String) {}
    }
    private fun runFor(site:Store)=CompareRun(stores.first { it!=site },site,CompareClock { 0L },
        emptyList(),0,true).apply {
        clock.switch()
        step=CompareStep.INVENTORY
        candidate=JSONObject().put("id",1)
        selection=JSONObject().put("qty",2)
        replay=CartReplay("same",true,journal).apply {
            identified=true
            plan=JSONObject().put("shop","跑鞋旗舰店").put("item","X201")
                .put("specs",JSONArray(listOf("曜石黑","EU42"))).put("match","same")
                .put("equivalent",true).put("needsEvidence",false)
        }
    }

    private class Device(val store:Store):ComparePort {
        val detail=screen(store,1,node("购物车",45,1700,105,80,true),node("加入购物车",400,1700,410,80,true))
        var cart=false
        var taps=0
        var reads=0
        var picker:PickerFrame?=null
        override fun page(store:Store)=if (cart) sampleCart(store,2) else detail
        override suspend fun openCart(site:Store,page:ComparePage,entry:JSONObject,accepted:()->Unit):Boolean {
            assertEquals("购物车",page.label(entry))
            taps++
            accepted()
            throw CompareHold("interrupt after dispatch")
        }
        override suspend fun waitPage(store:Store,ready:(ComparePage)->Boolean):ComparePage =
            page(store).takeIf(ready) ?: throw CompareHold("still loading")
        override suspend fun inventory(site:Store,target:CartTarget):Inventory {
            reads++
            val cart=CartSku.inventory(site,1000,2000,page(site).cells) {
                if (it.text.contains("EU42")) Box(611,470,626,478) else null
            }
            return requireNotNull(CartScan(target,store=site).accept(cart))
        }
        override suspend fun readPicker(site:Store,p:ComparePage)=picker
        override suspend fun launch(store:Store)=error("launch")
        override suspend fun back(site:Store)=error("back")
        override suspend fun act(site:Store,old:ComparePage,op:ReadAction,n:JSONObject?,q:String)=error("act")
        override suspend fun product(site:Store,p:ComparePage)=error("product")
        override suspend fun cards(site:Store,p:ComparePage,cards:List<Listing>)=error("cards")
        override suspend fun readCart(site:Store,p:ComparePage,target:CartTarget)=error("read")
    }

    private fun pending(site:Store)=runFor(site).apply {
        capabilities(JSONObject().apply {
            for (name in listOf("toolPlan","cartVision","skuVision","detailPicker","visualPicker","panelScan",
                "imageMatch","visionPicker","postAddVision","cartFlow")) put(name,1)
            put("pickerReadBudget",SCAN_READ_BUDGET).put("pickerReads",0)
        })
        step=CompareStep.RECONCILE
        written=true
        requireNotNull(replay).apply {
            locked=true
            pending="pending-operation"
            addIssued=true
            kind="add"
        }
        assertTrue(postAddVision)
        assertEquals(21,callLimit)
    }

    private val successOcr=listOf(Cell("加入购物车成功",Box(280,315,720,380)),
        Cell("继续逛",Box(130,1790,350,1850)),Cell("去购物车结算",Box(610,1792,940,1853)))
    private val photos=listOf(byteArrayOf(1),byteArrayOf(2))

    @Test fun directVisualArrivalNeverCreatesAToolbarReceipt() {
        for (site in stores) {
            val p=screen(site,11)
            val arrival=CartArrival()
            val cart=AddLanding(p,listOf(Cell("购物车(9)",Box(60,120,380,180)),
                Cell("结算(2)",Box(705,1750,950,1840))),photos)
            assertFalse(arrival.directCart(site,AddLanding(p,successOcr,photos)))
            assertTrue(arrival.directCart(site,cart))
            assertFalse(arrival.sent)
            assertTrue(arrival.inspection(site,screen(site,12)))
            assertFalse(arrival.inspection(site,screen(site,13,node("立即购买",550,1760))))
            arrival.reset()
            assertFalse(arrival.inspection(site,screen(site,14)))
        }
    }

    @Test fun missingNodesAndCheckoutTextAloneCannotAuthorizeBack() {
        val sparse=screen(Store.JD,10,node("",100,400))
        fun read(lines:List<Cell>)=AddLanding(sparse,lines,photos)
        assertFalse(read(emptyList()).readable)
        assertFalse(read(successOcr.drop(1)).success)
        assertFalse(read(successOcr.dropLast(1)).success)
        assertFalse(read(successOcr+Cell("提交订单",Box(610,1692,940,1753))).success)
        assertTrue(read(successOcr).success)
        assertFalse(read(successOcr).same(read(successOcr)))
        assertFalse(AddLanding(sampleCart(Store.JD,11),successOcr,photos).success)
    }

    @Test fun firstWindowCanDisappearAndOneNodeSuccessCanBeDismissedOnce()=runBlocking {
        val run=pending(Store.JD)
        var reads=0L
        var backs=0
        val phone=object:ComparePort by Device(run.target) {
            override fun encode(bytes:ByteArray)="crop"
            override suspend fun addLanding(site:Store):AddLanding {
                if (++reads==1L) throw CompareHold("moving","window_switch")
                if (reads<4) return AddLanding(screen(site,reads),emptyList(),photos)
                return if (backs==0) AddLanding(screen(site,reads,node("",120,300)),successOcr,photos)
                else AddLanding(sampleCart(site,reads),emptyList(),emptyList())
            }
            override suspend fun dismissAddSuccess(site:Store,old:AddLanding,guard:()->Unit):Boolean {
                assertTrue(old.success)
                guard()
                backs++
                return true
            }
        }
        val page=resolveAddLanding(run,ComparisonDevice(run,phone),{ fn,payload ->
            assertEquals("compare_vision",fn)
            assertEquals("after_add",payload.getString("stage"))
            assertEquals(2,payload.getJSONArray("crops").length())
            assertEquals("pending-operation",payload.getJSONObject("context").getString("operation"))
            assertTrue(reads>=5)
            JSONObject().put("calls",1).put("result",JSONObject().put("action","DISMISS_SUCCESS"))
        },{},{})
        assertTrue(page.isCartSurface())
        assertEquals(1,backs)
        assertEquals("pending-operation",run.replay!!.pending)
    }

    @Test fun toolbarRequiresFreshDecisionAndNeverAcceptsInjectedOrStaleActions()=runBlocking {
        for (site in stores) for (action in listOf("stale","CHECKOUT","DISMISS_SUCCESS","OPEN_CART","WAIT")) {
            val run=pending(site)
            var reads=0L
            val phone=object:ComparePort by Device(site) {
                override fun encode(bytes:ByteArray)="crop"
                override suspend fun addLanding(site:Store):AddLanding {
                    val p=screen(site,++reads,node("购物车",45,1700,105,80,true),node("加入购物车",400,1700,410,80,true))
                    return AddLanding(p,p.cells,photos)
                }
            }
            try {
                val page=resolveAddLanding(run,phone,{ _,payload ->
                    val offered=payload.getJSONObject("context").getJSONArray("choices").toString()
                    assertTrue(offered.contains("OPEN_CART"))
                    assertFalse(offered.contains("DISMISS_SUCCESS"))
                    if (action=="stale") run.revision++
                    JSONObject().put("calls",run.calls+1).put("result",JSONObject().put("action",
                        if (action=="stale") "OPEN_CART" else action))
                },{},{})
                assertEquals("OPEN_CART",action)
                assertNotNull(page.find(ReadAction.CART))
                assertEquals(4L,reads)
            } catch (e:CompareHold) {
                assertNotEquals("OPEN_CART",action)
                assertEquals("add_pending",e.observation)
                assertEquals(if (action=="WAIT") 3 else 1,run.replay!!.landingReads)
            }
            assertFalse(run.replay!!.dismissalSent)
            assertEquals("pending-operation",run.replay!!.pending)
        }
    }

    @Test fun resumeWaitsForTheSentNavigationThenReconcilesWithoutRetapping()=runBlocking {
        for (site in stores) for (written in listOf(false,true)) {
            val run=runFor(site)
            val replay=requireNotNull(run.replay)
            if (written) {
                run.step=CompareStep.RECONCILE
                run.written=true
                replay.locked=true
                replay.kind="add"
                replay.pending="first-add"
            }
            val phone=Device(site)
            val engine=ReplayEngine(run,ComparisonDevice(run,phone),{ _,payload ->
                assertTrue(written)
                assertEquals("receipt",payload.getString("action"))
                assertEquals("observed",payload.getString("outcome"))
                payload
            },{},{})
            for (message in listOf("interrupt after dispatch","still loading")) {
                try { engine.inspect(); fail("expected pause") }
                catch (e:CompareHold) { assertEquals(message,e.hint) }
                assertEquals(1,phone.taps)
                assertEquals(0,phone.reads)
                assertTrue(replay.cartArrival.sent)
                run.revision++
            }
            phone.cart=true
            engine.inspect()
            assertEquals(1,phone.taps)
            assertEquals(1,phone.reads)
            assertEquals(CompareStep.CART_TARGET,run.step)
            assertEquals("",replay.pending)
        }
    }

    @Test fun conflictingStockOnRestoreKeepsTheCandidateAndDoesNotAdd()=runBlocking {
        for (site in stores) {
            val run=runFor(site)
            run.step=CompareStep.RESTORE
            val phone=Device(site)
            val p=phone.detail
            val chosen=PickerFrame(p,byteArrayOf(),emptyList(),emptyList(),null,"123456",false,true,emptyList())
            phone.picker=chosen.copy(unavailable=true)
            requireNotNull(run.replay).apply {
                viaPicker=true
                visual=PickerRoute(p,emptyList(),chosen)
                pickerWindow=p.window
            }
            val engine=ReplayEngine(run,phone,{ _,_ -> error("write") },{},{})
            try { engine.restore(); fail("stock conflict") }
            catch (e:CompareHold) { assertEquals("stock_unresolved",e.observation) }
            assertFalse(run.written)
            assertEquals(1,run.candidate!!.getInt("id"))
        }
    }
}
