package com.dealpilot.mobile

import org.junit.Assert.*
import org.junit.Test

class CartTitleGuardTest {
    private val name=Box(400,370,890,420)
    private val item=SkuRow("运动鞋 X201","曜石黑 EU42","跑鞋旗舰店",2,
        Box(100,350,970,520),Box(604,466,620,486),null,titleBox=name)

    @Test fun onlyUseARealTitleFromTwoStableCartReads() {
        for (site in listOf(Store.TB,Store.JD)) {
            val prior=sampleCart(site,1)
            val now=sampleCart(site,2)
            assertEquals(name,CartTitleGuard.target(site,prior,now,item,item.copy()))
            assertNull(CartTitleGuard.target(site,prior,prior,item,item.copy()))
            assertNull(CartTitleGuard.target(site,prior,now,item,item))
            for (changed in listOf(item.copy(title="运动鞋 X202"),item.copy(sku="EU41"),item.copy(qty=3),
                    item.copy(shop="另一家店"),item.copy(titleBox=null),item.copy(arrow=item.arrow.copy(left=620)),
                    item.copy(titleBox=name.copy(top=380,bottom=430)))) {
                assertNull(CartTitleGuard.target(site,prior,now,item,changed))
            }
            val otherWindow=ComparePage(now.state.put("windowId",2),3)
            assertNull(CartTitleGuard.target(site,prior,otherWindow,item,item.copy()))
            assertNull(CartTitleGuard.target(site,prior,sampleCart(site,3,selected=false),item,item.copy()))
        }
    }

    @Test fun rejectReplacementAtSamePointAndSameWindowAfterOcr() {
        val before=sampleCart(Store.TB,10)
        val state=sampleCart(Store.TB,11).state
        state.getJSONArray("targets").getJSONObject(2).put("text","运动鞋 X202")
        val changed=ComparePage(state,11)
        assertEquals(before.identity,changed.identity)
        assertNull(CartTitleGuard.target(Store.TB,before,changed,item,item.copy()))
    }

    @Test fun noClickOnSkuArrowQuantityFooterOrThumbnail() {
        val prior=sampleCart(Store.TB,1)
        val now=sampleCart(Store.TB,2)
        for (target in listOf(item.arrow,Box(750,540,850,590),Box(720,1750,980,1850),
                Box(101,370,275,420),Box(450,430,710,475))) {
            val row=item.copy(titleBox=target)
            assertNull(CartTitleGuard.target(Store.TB,prior,now,row,row.copy()))
        }
    }

    @Test fun changedControlsAndProtectedPagesBlockDispatch() {
        for (site in listOf(Store.TB,Store.JD)) {
            val before=sampleCart(site,1)
            for (extra in listOf(
                node("领券",600,366,100,56,true),
                node("支付",600,366,100,56,true),
                node("",600,366,100,56,true).put("className","android.widget.Button"),
                node("",600,366,100,56,true).put("checked",false),
                node("删除商品",600,366,100,56,true),
                node("已选",600,366,100,56,true).put("editable",true),
                node("安全验证",430,1050,200,50),
                node("访问受限",430,1050,200,50)
            )) {
                val changed=sampleCart(site,2,"1,198.00",2,2,"曜石黑 EU42",true,extra)
                assertNull(CartTitleGuard.target(site,before,changed,item,item.copy()))
            }
        }
    }
}
