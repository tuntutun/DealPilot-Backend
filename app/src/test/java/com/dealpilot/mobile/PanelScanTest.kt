package com.dealpilot.mobile

import kotlinx.coroutines.runBlocking
import org.junit.Assert.*
import org.junit.Test

class PanelScanTest {
    private val area=Box(30,460,970,1710)
    private fun page(y:Int,more:Boolean=false,fold:String?=null,site:Store=Store.JD):PanelView {
        val p=screen(site,y.toLong(),
            node("颜色",50,510),node("曜石黑",60,y,180,48,true),
            node(fold.orEmpty(),670,510,190,56,true),
            node("",30,460,940,1250).put("verticalScroll",true).put("scrollForward",more))
        return PanelView(p,area,p.cells)
    }
    private fun refused(reason:String,work:suspend ()->Unit) = runBlocking {
        try { work(); fail("must not infer bottom") }
        catch (e:CompareHold) { assertEquals(reason,e.observation) }
    }

    @Test fun pageMovementIsMeasuredEvenWhenLabelsRepeat()=runBlocking {
        val first=page(1430,true)
        val second=page(811)
        assertFalse(first.samePlace(second))
        assertTrue(second.samePlace(page(813)))
        assertEquals(2000/3,first.track(false).height)
        assertTrue(area.contains(first.track(true)))
        assertNotEquals(first.track(false).x,first.track(true).x)
        val tracks=mutableListOf<Boolean>()
        val scan=PanelScan<PanelView>({ it },{ current,move ->
            tracks+=move.alternate
            if (current===first && move.alternate) second else current
        },{})
        assertEquals(listOf(first,second),scan.read(first))
        assertEquals(listOf(false,true,false,true),tracks)
    }

    @Test fun confirmedOpeningStopsBothTheFirstAndAlternateRewind()=runBlocking {
        val seen=page(811)
        val opening=page(811)
        val moves=mutableListOf<Boolean>()
        val scan=PanelScan<PanelView>({ it },{ _,move -> moves+=move.forward; opening },{},{ it===opening })
        scan.read(opening,true) { false }
        assertTrue(moves.isEmpty())
        scan.read(seen,true) { false }
        assertEquals(listOf(false),moves)
    }

    @Test fun refusedRewindReadsCurrentScreenEvenWhenOcrDrifts()=runBlocking {
        val first=page(980)
        val drifted=page(920)
        var refused=false
        var moves=0
        val scan=PanelScan<PanelView>({ it },{ _,motion ->
            moves++
            assertFalse(motion.forward)
            refused=true
            drifted
        },{},rewindRefused={ refused })
        repeat(2) {
            assertNull(scan.read(if (it==0) first else drifted,true) { batch ->
                assertSame(drifted,batch.single())
                false
            })
        }
        assertEquals(1,moves)
    }

    @Test fun reobservedScreenSuppliesTheNextGestureAndLaterAuditPages()=runBlocking {
        val first=page(1150)
        val fresh=page(1150)
        val last=page(830)
        val scan=PanelScan<PanelView>({ it },{ current,motion ->
            assertTrue(motion.forward)
            assertNotSame(first,current)
            last
        },{})
        val pass=scan.inspect(first,false) { pages ->
            if (pages.size==1) fresh else {
                assertSame(fresh,pages.first())
                pages.last()
            }
        }
        assertEquals(listOf(fresh,last),pass)
    }

    @Test fun foldsRebindOnlyAtSpecHeadersAndDiscardOldScreens()=runBlocking {
        val first=page(1400)
        val folded=page(850,fold="展开全部")
        val expanded=page(850)
        val newTop=page(1460)
        assertNull(page(850,fold="更多优惠").fold())
        assertNull(page(850,fold="立即购买").fold())
        var clicks=0
        val scan=PanelScan<PanelView>({ it },{ cur,move ->
            when {
                move.expand!=null -> { clicks++; expanded }
                !move.forward -> newTop
                cur===first -> folded
                else -> expanded
            }
        },{})
        assertEquals(listOf(newTop,expanded),scan.read(first))
        assertEquals(1,clicks)
    }

    @Test fun centeredDisclosureMustBelongToTheSpecGroup() {
        fun view(label:String):PanelView {
            val p=screen(Store.TB,1,node("套餐",60,620),node(label,120,735),node("展开全部",400,830))
            return PanelView(p,area,p.cells)
        }
        assertNotNull(view("标准款").fold())
        assertNull(view("增值服务").fold())
    }

    @Test fun unchangedDisclosureDoesNotTriggerAnotherTap()=refused("panel_fold") {
        PanelScan<PanelView>({ it },{ f,_ -> f },{}).read(page(990,fold="展开更多颜色"))
    }
    @Test fun nativeScrollStillAvailableIsNotBottom()=refused("panel_incomplete") {
        PanelScan<PanelView>({ it },{ f,_ -> f },{}).read(page(990,true))
    }
    @Test fun loopingContentIsNotBottom()=refused("panel_incomplete") {
        val a=page(810)
        val b=page(1100)
        PanelScan<PanelView>({ it },{ f,_ -> if (f===a) b else a },{}).read(a)
    }
    @Test fun pageLimitDoesNotCompleteTheScan()=refused("panel_incomplete") {
        var y=1500
        PanelScan<PanelView>({ it },{ _,_ -> y-=52; page(y) },{}).read(page(y))
    }
    @Test fun repeatedOcrLabelsWithMovingImagesAreNotTheBottom() {
        val p=screen(Store.JD,1,node("颜色",50,700))
        val a=PanelView(p,area,p.cells,pixel={ _,_-> 0xffffff })
        val b=PanelView(p,area,p.cells,pixel={ _,y-> if (y<800) 0 else 0xffffff })
        assertFalse(a.samePlace(b))
    }
    @Test fun offscreenHeadingOnlyContinuesAnAlreadyBoundSheet() {
        val p=screen(Store.TB,1,node("2",400,400))
        val lines=listOf(Cell("EU42",Box(120,880,260,932)),Cell("加入购物车",Box(300,1780,630,1850)))
        fun read(active:Boolean)=VisualPicker.frame(p,lines,byteArrayOf(3),active) { _,_->0 }
        assertFalse(read(false).panel)
        assertTrue(read(true).panel)
        assertEquals("EU42",read(true).option(1)?.label)
        assertFalse(VisualPicker.frame(p,lines+Cell("提交订单",Box(110,1700,300,1770)),
            byteArrayOf(4),true) { _,_->0 }.panel)
    }

    @Test fun replacedSheetIsNeverCombined()=refused("picker_changed") {
        PanelScan<PanelView>({ it },{ _,_ -> page(860,site=Store.TB) },{}).read(page(960))
    }
    @Test fun cartEditorCanLoseTheHeadingButNotItsBoundFooter() {
        val end=Cell("确定",Box(370,1750,620,1840))
        val box=CartSku.panel(listOf(Cell("颜色",Box(45,630,250,710)),end),1000,2000)!!
        assertEquals(box,CartSku.panel(listOf(end),1000,2000,box))
        assertNull(CartSku.panel(listOf(end.copy(text="提交订单")),1000,2000,box))
        assertNull(CartSku.panel(listOf(end,end.copy(text="加入购物车")),1000,2000,box))
    }
    @Test fun missingNativeAddCanUseOnlyAnUnambiguousToolbarLabel() {
        for (site in listOf(Store.JD,Store.TB)) {
            val p=screen(site,1,node("商品标题",30,320),node("立即购买",610,1750,310,95,true),
                node("购物车",30,1750,160,95,true))
            val add=Cell("加入购物车",Box(290,1760,540,1830))
            assertEquals(add,SkuEntry.toolbarAdd(p,listOf(add)))
            assertNull(SkuEntry.toolbarAdd(p,listOf(add,add)))
            assertNull(SkuEntry.toolbarAdd(p,listOf(add,add.copy(text="立即购买"))))
            assertNull(SkuEntry.toolbarAdd(p,listOf(add.copy(text="选规格"))))
            assertNull(SkuEntry.toolbarAdd(p,listOf(add.copy(rect=Box(650,1750,910,1800)))))
            val disabled=screen(site,1,node("购物车",30,1750,160,95,true),
                node("加入购物车",240,1750,340,95,true).put("enabled",false))
            assertNull(SkuEntry.toolbarAdd(disabled,listOf(add)))
        }
    }
}
