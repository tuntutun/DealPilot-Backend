package com.dealpilot.mobile

import org.json.JSONObject
import org.json.JSONArray
import org.junit.Assert.*
import org.junit.Test

internal fun node(text:String, x:Int,y:Int,w:Int=180,h:Int=50,click:Boolean=false) = JSONObject()
    .put("text",text).put("bounds",JSONObject().put("left",x).put("right",x+w).put("top",y).put("bottom",y+h))
    .put("enabled",true).put("clickable",click)
internal fun screen(site:Store, frame:Long,vararg items: JSONObject): ComparePage {
    val targets = JSONArray(items.mapIndexed { i,n -> n.put("ref","n$i") })
    return ComparePage(JSONObject().put("packageName",site.pkg).put("windowId",1).put("width",1000)
        .put("height",2000).put("screenReady",true).put("targets",targets),frame)
}
internal fun sampleCart(site:Store,frame:Long,total:String="1,198.00",count:Int=2,qty:Int=2,
                        sku:String="曜石黑 EU42",selected:Boolean=true,vararg extra:JSONObject): ComparePage =
    screen(site,frame,node("购物车",35,87),node("跑鞋旗舰店",180,256),node("运动鞋 X201",400,370,490),
        node(sku,420,452),node("×$qty",750,540),node("",50,451,65,65).put("checked",selected),
        node("全选",80,1780),node("合计：￥$total",285,1770,300),node("去结算($count)",720,1750,260,100),*extra)

class CompareRulesTest {
    @Test fun cartNavigationDistinguishesInlineOptionsFromASeparateSheet() {
        for (site in listOf(Store.JD,Store.TB)) {
            val page=screen(site,1,node("颜色",60,650),node("黑色",90,720,90,60,true),
                node("购物车",50,1750,120,80,true),node("加入购物车",300,1750,340,80,true))
            assertTrue(page.inlineSpecs)
            assertFalse(page.sheetCanClose)
            assertEquals("购物车",page.label(page.find(ReadAction.CART)!!))
            assertNull(page.addButton())
            val complete=screen(site,2,node("X201跑鞋",80,360),node("跑鞋旗舰店",100,412),
                node("颜色",60,650),node("黑色",90,720,90,60,true).put("selected",true),
                node("数量 1",560,1450),node("购物车",50,1750,120,80,true),
                node("加入购物车",300,1750,340,80,true))
            val target=CartTarget("跑鞋旗舰店","X201",listOf("黑色"),1)
            assertNotNull(complete.binding(target,listOf("黑色")))
            assertNull(complete.binding(target.copy(qty=2),listOf("黑色")))
            assertNull(complete.binding(target,listOf("白色")))
            assertFalse(complete.sheetCanClose)
            fun sheet(frame:Long,qty:Int=1)=screen(site,frame,node("尺码",60,650),
                node("已选 42",120,730),node("购买数量 "+qty,560,1600),node("加入购物车",200,1750,740,80,true))
            val initial=sheet(1)
            assertTrue(initial.sheetCanClose)
            assertNull(initial.find(ReadAction.CART))
            assertTrue(sheet(2).sameCartSheet(initial))
            assertFalse(sheet(2,2).sameCartSheet(initial))
            assertFalse(initial.sameCartSheet(initial))
            assertFalse(page.sameCartSheet(initial))
            val guess=screen(site,2,node("尺码",60,650),node("加入购物车",200,1750,740,80,true))
            assertFalse(guess.sheetCanClose)
        }
    }

    private val row = CartTarget("跑鞋旗舰店","X201",listOf("曜石黑","EU42"),2)
    private fun read(p: ComparePage) = CartReader.read(p.frame,Store.JD,row,p.cells,1000,2000)
    @Test fun existingOnlyAndTwoDifferentObservations() {
        val single = read(sampleCart(Store.JD,1))
        assertEquals(119800L,single.cents)
        val check = StableQuote()
        assertNull(check.accept(single,0))
        assertNull(check.accept(single,1))
        assertNull(check.accept(read(sampleCart(Store.JD,2,"1,158")),2))
        assertEquals(115800L,check.accept(read(sampleCart(Store.JD,3,"1,158.00")),3)?.cents)
    }
    @Test fun invalidReadInvalidatesThePreviousTotal() {
        val check = StableQuote()
        assertNull(check.accept(read(sampleCart(Store.JD,1)),0))
        assertNull(check.accept(read(sampleCart(Store.JD,2,"1198",2,2,"曜石黑 EU42",true,
            node("正在计算中",378,1234))),1))
        assertNull(check.accept(read(sampleCart(Store.JD,3)),2))
        assertNotNull(check.accept(read(sampleCart(Store.JD,4)),3))
    }
    @Test fun rejectsMixedSelectionWrongRowOrInventedAmount() {
        assertEquals(119800L,read(sampleCart(Store.JD,1,qty=1)).cents)
        for(p in listOf(sampleCart(Store.JD,2,count=3),sampleCart(Store.JD,3,selected=false),
            sampleCart(Store.JD,4,sku="曜石黑 EU421"),sampleCart(Store.JD,5,sku="曜石黑 EU41"),
            sampleCart(Store.JD,6,"1.235"), sampleCart(Store.JD,7,"起99.9"),sampleCart(Store.JD,8,"100",2,2,"曜石黑 EU42",true,
                node("合计：￥102",330,1780)))) assertNull(p.frame.toString(),read(p).cents)
        assertFalse(row.copy(shop="").matches(listOf("运动鞋 X201","曜石黑 EU42")))
    }
    @Test fun priceDirectionsFractionsAndSimilarProducts() {
        fun text(a: Long,b: Long,equal: Boolean=true) = CompareResult.summary(Quote(row,a,0),Quote(row,b,0),Store.JD,equal,"双")
        assertTrue(text(119800,115800).contains("京东 2双 便宜40 元（约 3.34%）"))
        assertTrue(text(115800,119800).contains("贵40"))
        assertTrue(text(10010,9999).contains("0.11"))
        assertTrue(text(900,900).contains("同价"))
        assertFalse(text(119800,109800,false).contains("100"))
        assertFalse(text(0,100).contains("便宜"))
        assertTrue(CompareResult.line(Store.TB,Quote(row,1200,0),"",600000).contains("重查"))
    }
    @Test fun navigationNeverOperatesTheCartOrCouponControls() {
        val buttons = listOf("加入购物车","确认加购","立即购买","勾选","一键领取","领券","删除","去结算","支付","确认","全选")
        val p = screen(Store.TB,1,*buttons.map { node(it,150,1680,200,75,true) }.toTypedArray())
        for (n in p.nodes) for (op in ReadAction.entries) assertNull(p.rebind(p,n,op,"鞋子"))
        assertTrue(p.options().isEmpty())
        val cart = sampleCart(Store.JD,2)
        for(n in cart.nodes) for(op in ReadAction.entries) assertNull(cart.rebind(cart,n,op,""))
    }
    @Test fun optionMustBeInTheCurrentSheetAndUnchanged() {
        fun panel(y: Int) = screen(Store.JD,1,node("颜色分类",100,910),node("已选 黑色",180,869),
            node("42",240,y,90,35,true), node("确定",240,1300,100,60,true))
        val old=panel(1120)
        assertNotNull(panel(1120).rebind(old,old.nodes[2],ReadAction.OPTION,""))
        assertNull(panel(1170).rebind(old,old.nodes[2],ReadAction.OPTION,""))
        assertNull(panel(1120).rebind(old,old.nodes[3],ReadAction.OPTION,""))
    }
    @Test fun deadlineDoesNotResetForCandidateChangesOrPause() {
        var t=0L
        val clock=CompareClock { t }
        t=49999
        assertEquals(130001L,clock.remaining)
        clock.switch()
        t=50000
        clock.switch()
        assertEquals(130000L,clock.remaining)
        clock.pause()
        t+=299999
        assertFalse(clock.expiredPause())
        assertEquals(130000L,clock.remaining)
        t++
        assertTrue(clock.expiredPause())
        clock.resume()
        t+=130000
        assertEquals(0L,clock.remaining)
    }
    @Test fun onlyExplicitConflictingSizesBlockAModelDecision() {
        assertTrue(CompareResult.conflicts(listOf("黑色","42"),listOf("曜石黑","EU 41")))
        assertFalse(CompareResult.conflicts(listOf("42码"),listOf("EU 42")))
        assertFalse(CompareResult.conflicts(listOf("42码"),listOf("US9")))
        assertFalse(CompareResult.conflicts(listOf("500mL"),listOf("0.5L")))
    }
    @Test fun readOnlyFooterWithPromotionIsNotAnAction() {
        val p = sampleCart(Store.JD,5)
        val rows = p.cells.map { if(it.text.contains("结算")) it.copy(text="领券结算(2)") else it }
        assertEquals(119800L,CartReader.read(5,Store.JD,row,rows,1000,2000).cents)
        assertNull(CartReader.read(5,Store.JD,row,rows+Cell("已下架",Box(400,530,500,570)),1000,2000).cents)
        assertNull(CartReader.read(5,Store.JD,row,rows+Cell("",Box(50,944,90,984),true),1000,2000).cents)
    }
    @Test fun onlyExpectedEventsAreIgnored() {
        val b=Box(1,2,3,4)
        val e=ExpectedEvent(Store.JD,1,800,b)
        assertTrue(e.accepts(Store.JD.pkg,1,700,b,""))
        assertFalse(e.accepts(Store.JD.pkg,2,600,b,""))
        assertFalse(e.accepts(Store.TB.pkg,1,700,b,""))
        assertFalse(e.accepts(Store.JD.pkg,1,801,b,""))
        assertFalse(e.accepts(Store.JD.pkg,1,701,b.copy(left=2),""))
    }
}
