package com.dealpilot.mobile

import org.junit.Assert.*
import org.junit.Test

class CompareReplayTest {
    private val target=CartTarget("跑鞋旗舰店","X201",listOf("曜石黑","EU42"),2)
    private fun sheet(label:String="加入购物车",shop:String="跑鞋旗舰店",size:String="EU42",qty:Int=2,
                      x:Int=100,item:String="X201")=screen(Store.JD,1,
        node(shop,55,230),node("跑鞋 "+item,120,420),node("尺码",50,560),
        node("曜石黑",350,630,240,70,true).put("selected",true),
        node(size,110,755,240,70,true).put("selected",true),
        node("数量",90,1230),node("−",560,1230,70,55,true),node(qty.toString(),660,1230,60,55),
        node("+",770,1230,70,55,true),node(label,x,1740,600,110,true))

    @Test fun onlyCurrentSkuQuantityAndDedicatedButtonCanBeBound() {
        val valid=sheet().binding(target,target.specs)
        assertNotNull(valid)
        for (label in listOf("立即购买","确认","确定","去结算","领券","全选","提交订单","删除","去付款"))
            assertNull(label,sheet(label).binding(target,target.specs))
        assertNull(sheet(shop="新款专卖店").binding(target,target.specs))
        assertNull(sheet(item="X205").binding(target,target.specs))
        assertNull(sheet(size="EU41").binding(target,target.specs))
        assertNull(sheet(qty=1).binding(target,target.specs))
        assertNotEquals(valid,sheet(x=230).binding(target,target.specs))
        val p=sheet()
        val more=requireNotNull(p.find(ReadAction.MORE))
        assertNotNull(sheet().rebind(p,more,ReadAction.MORE,""))
        assertNull(sheet(qty=3).rebind(p,more,ReadAction.MORE,""))
        assertTrue(p.options().none { it===more || it===p.addButton() })
        val cart=sampleCart(Store.JD,2)
        assertNull(cart.find(ReadAction.MORE))
        assertNull(cart.addButton())
    }

    @Test fun neverInferAbsenceFromPartialPageAndFindUncheckedRowOnNextPage() {
        val cart=sampleCart(Store.TB,1,count=0,selected=false)
        val slice=CartSku.inventory(Store.TB,1000,2000,cart.cells) {
            if (it.text.contains("EU42")) Box(611,470,626,478) else null
        }
        val hit=slice.rows.single()
        assertFalse(hit.checked)
        assertEquals(0,hit.row.qty)
        val other=hit.copy(row=hit.row.copy(title="Y800",shop="星空专卖店"))
        val first=CartSlice(listOf(other),0,2,false)
        val scan=CartScan(target)
        assertNull(scan.accept(first))
        assertNull(scan.accept(first))
        assertEquals(hit,scan.accept(slice)?.mark)
        val complete=CartScan(target)
        assertTrue(complete.accept(first.copy(count=1))!!.absent)
        assertNull(CartScan(target).accept(first.copy(count=null)))
        assertNull(CartScan(target).accept(first.copy(count=1,rows=listOf(hit.copy(row=hit.row.copy(sku="EU41"))))))
    }

    @Test fun inventoryOnlyBindsTheFooterAfterTheTargetIsTheSoleCheckedRow() {
        for (site in listOf(Store.JD,Store.TB)) {
            fun scan(cells:List<Cell>)=CartSku.inventory(site,1000,2000,cells) {
                if ("EU42" in it.text) Box(611,470,626,478) else null
            }
            val cells=sampleCart(site,1,count=3,qty=1).cells
            val selected=scan(cells)
            assertEquals(3,selected.rows.single().row.qty)
            assertEquals(3,selected.selected)
            val mixed=scan(cells+Cell("",Box(52,990,116,1054),true))
            assertNull(mixed.selected)
            assertEquals(0,mixed.rows.single().row.qty)
        }
    }

    @Test fun explicitEmptyCartRequiredAndLoadingNeverCounts() {
        val words=listOf(Cell("购物车",Box(80,120,310,173)),Cell("购物车还是空的",Box(250,580,745,650)))
        fun read(cells:List<Cell>)=CartSku.inventory(Store.TB,1000,2000,cells) { null }
        assertTrue(read(words).empty)
        assertFalse(read(words.take(1)).empty)
        assertFalse(read(words+Cell("正在加载",Box(120,220,350,290))).empty)
        assertFalse(read(words+Cell("购物车(3)",Box(80,130,300,180))).empty)
    }
}
