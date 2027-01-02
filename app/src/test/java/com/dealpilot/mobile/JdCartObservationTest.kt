package com.dealpilot.mobile

import kotlinx.coroutines.runBlocking
import org.json.JSONArray
import org.json.JSONObject
import org.junit.Assert.*
import org.junit.Test

class JdCartObservationTest {
    private val display=Box(0,0,1280,2772)
    private val bubble=CompareLayer(4699,3,CoverSource.SYSTEM,Box(1123,1644,1280,1801))

    @Test fun onlyAnIsolatedWindowReadIgnoresMotionOfASmallEdgeShortcut() {
        val before=CompareMask(display,listOf(bubble))
        val after=CompareMask(display,listOf(bubble.copy(box=Box(1123,1540,1280,1697))))
        assertTrue(before.stableForShot(after,true))
        assertFalse(before.stableForShot(after,false))
        assertFalse(before.forWindowRead().covers(bubble.box))
        for (layer in listOf(bubble.copy(source=CoverSource.KEYBOARD),bubble.copy(source=CoverSource.OWN),
            bubble.copy(source=CoverSource.OTHER),bubble.copy(box=Box(300,900,450,1050)),
            bubble.copy(box=Box(600,900,1280,1790)))) {
            assertFalse(before.stableForShot(CompareMask(display,listOf(layer)),true))
        }
    }

    @Test fun edgeOfAReboundProductCardIsDifferentFromAnActionButton() {
        val mask=CompareMask(display,listOf(bubble))
        val card=Box(650,1080,1260,1820)
        mask.requireResultCard(Store.JD,card,"候选商品卡")
        fun blocked(check:()->Unit) {
            try { check(); fail("must remain obstructed") } catch (_:CompareObstruction) {}
        }
        blocked { mask.requireVisible(card,"勾选框") }
        blocked { mask.requireResultCard(Store.JD,bubble.box,"小按钮") }
        blocked { mask.requireResultCard(Store.JD,Box(810,1500,1280,1830),"大面积遮挡") }
        blocked { mask.copy(layers=listOf(bubble.copy(source=CoverSource.OTHER))).requireResultCard(Store.JD,card,"其他应用") }
        blocked { mask.copy(layers=listOf(bubble,bubble.copy(id=1))).requireResultCard(Store.JD,card,"多个窗口") }
        blocked { mask.copy(layers=listOf(bubble.copy(box=Box(900,1300,1050,1450)))).requireResultCard(Store.JD,card,"中央") }
    }

    @Test fun detailCartWithPassiveCountRebindsOnlyOnANormalPage() {
        fun page(normal:Boolean=true, edit:(JSONObject)->Unit={}):ComparePage {
            val state=recordedSearchState("jd-auth-detail-070/state")
            if (normal) {
                // Synthesize a normal footer from the recorded gated variant.
                val windows=state.getJSONArray("windows").objects().filter { it.getInt("id")!=2377 }
                state.put("windows",JSONArray(windows))
                for (n in state.getJSONArray("targets").objects()) {
                    if (n.getString("ref")=="n78") n.put("text","加入购物车").put("value","加入购物车")
                    if (n.getString("ref")=="n75") edit(n)
                }
            }
            return ComparePage(state,1)
        }
        assertNull(page(false).find(ReadAction.CART))
        val old=page()
        val button=requireNotNull(old.find(ReadAction.CART))
        assertEquals("n74",button.getString("ref"))
        assertNotNull(page().rebind(old,button,ReadAction.CART,""))
        assertNull(page { it.put("clickable",true) }.find(ReadAction.CART))
        assertNull(page { it.put("text","加入购物车") }.rebind(old,button,ReadAction.CART,""))
        assertNull(page { it.getJSONObject("bounds").put("left",0) }.find(ReadAction.CART))
        assertNull(page(false).rebind(old,button,ReadAction.CART,""))
    }

    private val target=CartTarget("跑鞋旗舰店","IM4136-405",listOf("绿黑","43码"),1)
    private val box=Box(400,520,820,580)
    private val row=SkuRow("跑鞋 IM4136-405","绿黑 43码",target.shop,1,box,box,null)
    private val hit=CartMark(row,Box(40,440,96,496),false)
    private val exact=CartSlice(listOf(hit),0,7,false)
    private val other=exact.copy(rows=listOf(hit.copy(row=row.copy(title="跑鞋 IM4136-406",shop="其他专卖店"))))
    private val hint=JdCartHint(target)
    private fun marked(slice:CartSlice,vararg cells:Cell)=slice.copy(
        itemHint=hint.visible(slice,cells.toList(),1000,2000))

    @Test fun scrollOnlyPastNewUnrelatedRowsAndStopAtFirstCheckedOrUncheckedHit() = runBlocking {
        for (checked in listOf(false,true)) {
            val scan=CartScan(target,jd=true)
            assertFalse(marked(other).itemHint)
            assertNull(scan.inspect(marked(other),1,{}) { error("continue") })
            val mark=hit.copy(checked=checked)
            val second=marked(exact.copy(rows=listOf(mark),selected=if (checked) 1 else 0))
            var rereads=0
            assertEquals(mark,scan.inspect(second,2,{}) { rereads++; second }?.mark)
            assertEquals(1,rereads)
        }
    }

    @Test fun aHintCannotAuthorizeAWriteOrAnotherScroll() = runBlocking {
        for (variant in listOf(row.copy(title="跑鞋 IM4136 405"),row.copy(title="低帮跑鞋",sku="IM4136-405 绿黑 43码"),
            row.copy(sku="绿黑 43"))) {
            val slice=marked(exact.copy(rows=listOf(hit.copy(row=variant)),count=1))
            assertTrue(slice.itemHint)
            val scan=CartScan(target,jd=true)
            var rereads=0
            try { scan.inspect(slice,1,{}) { rereads++; slice }; fail("ambiguous match") }
            catch (e:CompareHold) { assertEquals("jd_inventory_possible",e.observation) }
            assertEquals(1,rereads)
        }
    }

    @Test fun partialOcrIsOnlyAHintAndResolutionTakesTwoStableReads() = runBlocking {
        val text=Cell("IM4136 405",Box(300,460,680,508))
        val partial=marked(other,text)
        assertTrue(partial.itemHint)
        assertFalse(marked(other,Cell("猜你喜欢",Box(300,368,680,420)),text).itemHint)
        val scan=CartScan(target,jd=true)
        var rereads=0
        assertEquals(hit,scan.inspect(partial,1,{}) { rereads++; marked(exact) }?.mark)
        assertEquals(2,rereads)
        var changed=0
        try {
            CartScan(target,jd=true).inspect(partial,1,{}) { if (changed++==0) marked(exact) else other }
            fail("unstable")
        } catch (e:CompareHold) { assertEquals("jd_inventory_possible",e.observation) }
    }

    @Test fun unreadableOrRepeatedScreensDoNotProveAbsence() = runBlocking {
        val scan=CartScan(target,jd=true)
        assertNull(scan.accept(other))
        try { scan.inspect(other,2,{}) { other }; fail("duplicate") }
        catch (e:CompareHold) { assertEquals("jd_inventory_unresolved",e.observation) }
        val blank=CartSlice(emptyList(),null,null,false)
        try { CartScan(target,jd=true).inspect(blank,1,{}) { blank }; fail("unreadable") }
        catch (e:CompareHold) { assertEquals("jd_inventory_unreadable",e.observation) }
        val empty=CartSlice(emptyList(),0,0,true)
        assertTrue(CartScan(target,jd=true).inspect(empty,1,{}) { empty }!!.absent)
        assertNull(CartScan(target).accept(blank))
    }
}
