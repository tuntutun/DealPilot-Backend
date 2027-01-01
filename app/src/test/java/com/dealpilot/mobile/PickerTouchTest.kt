package com.dealpilot.mobile

import org.junit.Assert.*
import org.junit.Test

/** No device captures. Draw the visual evidence at display resolution before sampling. */
class PickerTouchTest {
    private val pick=PickerTouch("42.5",Box(100,400,300,450))
    private val point=Box(200,931,201,932)
    private val chip=Box(100,888,300,974)
    private val plain=screen(Store.JD,1)
    private fun image(x:Int,y:Int)=when {
        x in 166..232 && y in 914..948 -> 0x454545
        x in 100..299 && y in 888..973 -> 0xe8e8e8
        else -> 0xffffff
    }
    private fun read(page:ComparePage=plain,words:List<Cell> = emptyList(),pixel:(Int,Int)->Int=::image)=
        VisualPicker.visionFrame(page,words,byteArrayOf(7),pixel)

    @Test fun lastCropBoundsExposeTheClippedRowButNeverMakeItClickable() {
        val p=ComparePage(screen(Store.JD,1,node("",0,978,1280,1520).put("verticalScroll",true))
            .state.put("width",1280).put("height",2772),1)
        val frame=read(p)
        assertEquals(listOf(0,295,1000,931),frame.stamp?.tapBounds())
        for (box in listOf(Box(440,924,545,959),Box(445,915,555,955),Box(576,915,702,947))) {
            val clipped=pick.copy(box=box)
            assertEquals(PickerRefusal.BELOW,clipped.refusal(frame))
            assertNull(clipped.point(frame,frame))
        }
        assertEquals(PickerRefusal.ABOVE,pick.copy(box=Box(220,255,340,315)).refusal(frame))
        assertNull(pick.copy(box=Box(450,525,558,569)).refusal(frame))
        assertEquals(PickerRefusal.BLOCKED,pick.refusal(read(words=listOf(Cell("加入购物车",chip)))))
    }

    @Test fun proposedBoxIsRelativeToLastCropWithoutAnyOcrOrNativeOption() {
        for (site in Store.entries) {
            val a=read(screen(site,1))
            val b=read(screen(site,2))
            assertFalse(a.panel)
            assertTrue(a.options.isEmpty())
            assertTrue(a.sameVisionSheet(b))
            assertTrue(a.sameVisionContent(b))
            assertEquals(point,pick.point(a,b))
            assertTrue(pick.safeNow(b,b.page))
            assertEquals(point,pick.copy(target="展开规格",expand=true).point(a,b))
            assertEquals(listOf("2 L"),a.copy(visionSelection=listOf("2 L"),modelSelection="3 L",
                earlierSelections=listOf("4 L")).evidence())
        }
    }

    @Test fun checkThePatchNotTheCarouselOrOcrInterpretation() {
        val a=read()
        val b=read(words=listOf(Cell("误读",chip),Cell("无货",Box(600,908,690,948)))) { x,y ->
            if (y in 215..275 || y in 1240..1270) 0x555555 else image(x,y)
        }.copy(panel=true,sku="另一次识别",unavailable=true,highlights=listOf(0))
        assertTrue(a.sameVisionSheet(b))
        assertEquals(point,pick.point(a,b))
        val drift=read { x,y -> if (y in 215..275) 0x333333 else image(x,y) }
            .copy(highlights=listOf(0),unavailable=true,sku="识别变化")
        assertTrue(a.sameVisionContent(drift))
        val moved=read { x,y -> image(x,y+32) }
        assertTrue(a.sameVisionSheet(moved))
        assertFalse(a.sameVisionContent(moved))
        assertNull(pick.point(a,moved))
        assertNull(pick.point(a,read { _,_ -> 0xffffff }))
        assertNull(pick.point(a,a.copy(stamp=null)))
        assertFalse(a.sameVisionContent(a.copy(stamp=null)))
        val blank=read { _,_ -> 0xffffff }
        assertNull(pick.point(blank,blank))
    }

    @Test fun differentWindowOrUnsafeScreenDoesNotEvenPermitNavigation() {
        val a=read()
        for (p in listOf(screen(Store.TB,1),screen(Store.JD,2,node("请先登录",0,50)),
            screen(Store.JD,3,node("访问过于频繁",0,50)),
            ComparePage(screen(Store.JD,4).state.put("windowId",9),4),
            ComparePage(screen(Store.JD,5).state.put("width",1010),5),
            ComparePage(screen(Store.JD,6).state.put("screenReady",false),6),
            ComparePage(screen(Store.JD,7).state.put("protectedShop",true),7))) {
            val b=read(p)
            assertFalse(a.sameVisionSheet(b))
            assertFalse(a.sameVisionContent(b))
            assertNull(pick.point(a,b))
            assertFalse(pick.safeNow(a,p))
        }
    }

    @Test fun unsafeGeometryAndNonSpecificationActionsCannotBeAuthorizedByATargetName() {
        val a=read()
        for (box in listOf(Box(-2,400,300,450),Box(0,0,1001,600),Box(200,400,100,450),
            Box(200,400,300,400),Box(0,0,1000,1000),Box(100,825,300,971))) {
            assertNull(pick.copy(box=box).point(a,a))
        }
        for (label in listOf("购买数量","配送地址","延保服务","关注","加入购物车","去结算","立即购买",
            "提交订单","确认","领券","开通会员","关闭","＋","+","−","-","－","＋，按钮","减一件","×，按钮")) {
            assertNull(label,pick.copy(target=label).point(a,a))
            val obscured=read(words=listOf(Cell(label,chip)))
            assertNull(label,pick.point(a,obscured))
            assertNull(label,pick.point(obscured,a))
            assertFalse(label,pick.safeNow(a,screen(Store.JD,2,node(label,125,910,135,45,true))))
        }
        for (n in listOf(node("",125,910,135,45,true).put("enabled",false),
            node("",125,910,135,45).put("editable",true),
            node("",125,910,135,45).put("className","android.widget.Switch"),
            node("",125,910,135,45).put("resourceId","app:id/quantity_plus"),
            node("数量",705,910),node("增值服务",705,801))) {
            val p=screen(Store.JD,2,n)
            assertFalse(pick.safeNow(a,p))
            assertNull(pick.point(a,read(p)))
        }
    }

    @Test fun automaticApplianceVariantIsNotASubscription() {
        val variant="全自动制冷款"
        val frame=read(words=listOf(Cell(variant,chip)))
        assertEquals(point,pick.copy(target=variant).point(frame,frame))
        assertNull(pick.copy(target="自动续费").point(frame,frame))
        assertFalse(pick.safeNow(frame,screen(Store.JD,3,node("自动扣款",122,920,123,35))))
    }

    @Test fun fullWidthPrivacyMaskAndListClippingRemainOffLimits() {
        val a=read()
        val address=Cell("收货地址",Box(705,845,890,884))
        // The privacy mask covers y=888 even though the text is far to the right.
        assertNull(pick.point(a,read(words=listOf(address))))
        val clipped=screen(Store.JD,2,node("",0,925,1000,765).put("verticalScroll",true))
        assertNull(pick.point(a,read(clipped)))
        assertFalse(pick.safeNow(a,clipped))
    }

    @Test fun selectionChangeInOneSmallTileStopsPreAddWithoutReadingAColorOrLabel() {
        // Physical JD-like dimensions. The list extends below 86% of screen height.
        val p=ComparePage(screen(Store.JD,1,node("",0,993,1280,1505).put("verticalScroll",true))
            .state.put("width",1280).put("height",2772),1)
        fun size(selected:Int,color:Int,product:Int=0x222222)=read(p) { x,y ->
            val left=if (x<900) 764 else 931
            val id=if (left==764) 42 else 425
            when {
                x in 80..335 && y in 640..740 -> product
                x !in left until left+128 || y !in 2341..2455 -> 0xffffff
                id==selected && (x-left<2 || x-left>=126 || y<2343 || y>=2454) -> color
                y in 2384..2413 && x-left in 48..78 -> 0x303030
                else -> 0xf6f6f6
            }
        }
        for (accent in listOf(0xd41939,0x606060)) {
            val first=size(42,accent)
            val next=size(425,accent)
            val shoe=PickerTouch("42.5",Box(728,867,826,913))
            assertNotNull(shoe.point(first,first))
            assertFalse(first.sameVisionContent(next))
            assertFalse(first.sameVisionContent(size(42,accent,0xdddddd)))
            assertNull(shoe.point(first,size(42,accent,0xdddddd)))
            assertTrue(first.sameVisionContent(size(42,accent)))
        }
    }
}
