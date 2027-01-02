package com.dealpilot.mobile

import kotlinx.coroutines.runBlocking
import org.json.JSONObject
import org.junit.Assert.*
import org.junit.Test

class PostAddInventoryTest {
    private class Phone(val site:Store=Store.TB):ComparePort {
        val target=CartTarget("跑鞋旗舰店","X201",listOf("曜石黑","EU42"),1)
        val run=CompareRun(if (site==Store.JD) Store.TB else Store.JD,site,CompareClock { 0L },emptyList(),0,true).apply {
            clock.switch()
            step=CompareStep.RECONCILE
            written=true
            replay=CartReplay("same",true,object:ReplayJournal {
                override fun store(operation:String,site:Store,kind:String)=error("no writes")
                override fun clear(operation:String)=error("no receipt")
            }).apply {
                addIssued=true
                locked=true
                kind="add"
                pending="first-add"
            }
            capabilities(JSONObject().put("toolPlan",1).put("cartVision",1).put("skuVision",1)
                .put("detailPicker",1).put("visualPicker",1).put("panelScan",1).put("pickerReads",0)
                .put("pickerReadBudget",SCAN_READ_BUDGET).put("cartFlow",1).put("imageMatch",1)
                .put("visionPicker",1).put("postAddVision",1))
        }
        var visible=false
        var recommended=false
        var window=10
        var frame=0L
        var scrolls=0
        var malformed=false
        val turns=mutableListOf<Boolean>()
        var onDecision:()->Unit={}
        override fun page(store:Store):ComparePage {
            val p=screen(store,++frame,node("购物车",35,87),node("跑鞋旗舰店",180,256),
                node(if (visible) "运动鞋 X201" else "运动鞋 X101",400,370,490),
                node("曜石黑 EU42",420,452,450),node("",50,451,65,65).put("checked",false),
                node("全选",80,1780),node("去结算(0)",720,1750,260,100),
                node("",0,220,1000,1460).put("verticalScroll",true).put("scrollForward",true),
                node(if (recommended) "猜你喜欢" else "",390,920),node("下方商品",350,1230))
            return ComparePage(p.state.put("windowId",window),frame)
        }
        override suspend fun targetScene(site:Store):CartScene {
            val p=page(site)
            return CartScene.prepare(site,p.window,p.width,p.height,p.cells,true,{ null }) { byteArrayOf(1) }
        }
        override suspend fun bindTarget(site:Store,target:CartTarget,focus:CartRowFocus):Inventory? =
            if (focus.window==window) focus.bind(1000,2000,page(site).cells,target) else null

        suspend fun read(vararg actions:String):Inventory {
            val queue=actions.iterator()
            return readAddedRow(run,this,site,target,"first-add",{ fn,payload ->
                assertEquals("compare_vision",fn)
                assertEquals("cart_row",payload.getString("stage"))
                assertEquals(1,payload.getInt("cartVision"))
                assertEquals(1,payload.getJSONArray("crops").length())
                val context=payload.getJSONObject("context")
                assertEquals("first-add",context.getString("operation"))
                assertEquals(turns.size+1,context.getInt("attempt"))
                turns+=context.getBoolean("canScroll")
                val cells=context.getJSONArray("cells").objects()
                val action=queue.next()
                fun id(key:String)=if (action=="FOUND") cells.single {
                    if (key=="mark") it.getString("kind")=="unchecked" else key in it.getString("text")
                }.getInt("id") else 0
                val result=JSONObject().put("action",action).put("title",id("运动鞋"))
                    .put("spec",id("EU42")).put("shop",id("旗舰店")).put("mark",if (malformed) 2 else id("mark"))
                onDecision()
                JSONObject().put("calls",run.calls+1).put("result",result)
            },{})
        }
        suspend fun hold(vararg actions:String) {
            try { read(*actions); fail("expected pending add") }
            catch (hold:CompareHold) { assertEquals("add_pending",hold.observation) }
            assertEquals("first-add",run.replay!!.pending)
            assertTrue(run.replay!!.locked)
            assertEquals(0,scrolls)
        }
        override suspend fun act(site:Store,old:ComparePage,op:ReadAction,n:JSONObject?,q:String):Boolean {
            assertEquals(ReadAction.FORWARD,op)
            assertSame(old.scrollNode(true),n)
            assertEquals(listOf(true),turns)
            scrolls++
            visible=true
            return true
        }
        override fun encode(bytes:ByteArray)="photo"
        override suspend fun waitPage(store:Store,ready:(ComparePage)->Boolean)=error("wait")
        override suspend fun launch(store:Store)=error("launch")
        override suspend fun back(site:Store)=error("back")
        override suspend fun product(site:Store,p:ComparePage)=error("product")
        override suspend fun cards(site:Store,p:ComparePage,cards:List<Listing>)=error("cards")
        override suspend fun readCart(site:Store,p:ComparePage,target:CartTarget)=error("read")
    }

    @Test fun currentScreenIsReadFirstAndOnlyAnExplicitNextCanMoveIt()=runBlocking {
        for (site in listOf(Store.JD,Store.TB)) {
            val here=Phone(site).apply { visible=true }
            assertEquals("运动鞋 X201",here.read("FOUND").mark?.focus?.title)
            assertEquals(0,here.scrolls)
            val other=Phone(site)
            val read=other.read("NEXT","REOBSERVE","FOUND")
            assertEquals("曜石黑 EU42",read.mark?.focus?.spec)
            assertEquals(0,read.selected)
            assertEquals(1,other.scrolls)
            assertEquals(listOf(true,false,false),other.turns)
        }
    }

    @Test fun inventoryCropsStopBeforeRecommendationsAndTheCheckoutBar()=runBlocking {
        val phone=Phone()
        val first=phone.targetScene(phone.site)
        assertTrue(first.inventoryCanScroll)
        assertEquals(1320,first.area.height)
        assertTrue(first.parts.any { it.cell.text=="下方商品" })
        assertFalse(first.parts.any { it.cell.text.contains("结算") })
        phone.recommended=true
        val clipped=phone.targetScene(phone.site)
        assertEquals(920,clipped.area.bottom)
        assertFalse(clipped.inventoryCanScroll)
        assertFalse(clipped.parts.any { it.cell.text in listOf("猜你喜欢","下方商品") })
        phone.hold("NEXT")
        assertEquals(listOf(false),phone.turns)
    }

    @Test fun aChangedWindowRowRevisionOrOperationCannotSpendTheScroll()=runBlocking {
        Phone().apply { onDecision={ window++ } }.hold("NEXT")
        Phone().apply { onDecision={ visible=true } }.hold("NEXT")
        Phone().apply { onDecision={ recommended=true } }.hold("NEXT")
        Phone().apply { onDecision={ run.revision++ } }.hold("NEXT")
        Phone().apply { onDecision={ run.replay!!.kind="check" } }.hold("NEXT")
        Phone().apply { onDecision={ run.interrupted=true } }.hold("NEXT")
        Phone().apply { visible=true; onDecision={ visible=false } }.hold("FOUND")
    }

    @Test fun badIdsUnknownActionsAndExhaustedReadsPreserveThePendingAdd()=runBlocking {
        Phone().apply { malformed=true }.hold("NEXT")
        Phone().hold("FOUND")
        Phone().hold("ADD")
        Phone().hold("STOP")
        val phone=Phone()
        phone.hold("REOBSERVE","REOBSERVE","REOBSERVE")
        phone.hold()
        assertEquals(listOf(true,true,false),phone.turns)
    }
}
