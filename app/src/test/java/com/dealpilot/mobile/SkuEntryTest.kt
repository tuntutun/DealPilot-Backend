package com.dealpilot.mobile

import org.junit.Assert.*
import org.junit.Test

class SkuEntryTest {
    private fun item(site:Store, frame:Long=1, popup:Boolean=false, required:Boolean=false, chosen:Boolean=false,
                     expand:Boolean=false, label:String="加入购物车") =
        screen(site,frame,node("X201运动鞋",70,360,520),node("运动旗舰店",125,585),
            node("尺码",125,745),node(if (required) "请选择尺码" else "EU42",120,830,220,60,true).put("selected",chosen),
            node("购物车",60,1770,120,80,true),node(label,240,1750,320,95,true)
                .put("skuPopup",popup).put("skuExpand",expand),node("立即购买",580,1750,340,95,true))

    @Test fun addTextAloneIsNotAReadAction() {
        for (site in listOf(Store.TB,Store.JD)) {
            val page=item(site)
            assertTrue(page.inlineSpecs)
            assertNull(page.find(ReadAction.PANEL))
            assertNull(SkuEntry.picker(page))
            assertFalse("OPEN_ADD_PICKER" in SkuEntry.choices(page,false,false))
            assertNull(SkuEntry.picker(item(site,required=true,chosen=true)))
            assertNull(SkuEntry.picker(item(site,popup=true,label="立即购买")))
            assertNull(SkuEntry.picker(item(site,popup=true,label="加入购物车并领券")))
            assertNull(SkuEntry.picker(item(site,popup=true,label="确定")))
        }
    }

    @Test fun onlyLivePickerEvidencePermitsTheFirstAction() {
        for (site in listOf(Store.JD,Store.TB)) {
            for (p in listOf(item(site,popup=true),item(site,expand=true),item(site,required=true))) {
                val button=requireNotNull(SkuEntry.picker(p))
                assertTrue("OPEN_ADD_PICKER" in SkuEntry.choices(p,false,false))
                assertFalse("OPEN_ADD_PICKER" in SkuEntry.choices(p,true,false))
                val copy=ComparePage(p.state,2)
                assertNotNull(copy.rebind(p,button,ReadAction.PANEL,""))
                assertNull(item(site,frame=2).rebind(p,button,ReadAction.PANEL,""))
                assertNull(p.addButton())
                assertFalse(SkuEntry.opened(p))
            }
        }
    }

    @Test fun genericConfirmRequiresPickerProvenanceAndNoPurchaseAlternative() {
        for (site in listOf(Store.JD,Store.TB)) {
            val item=CartTarget("运动旗舰店","X201",listOf("EU42"),1)
            fun sheet(extra:String)=screen(site,2,node("运动旗舰店",70,375),node("X201运动鞋",75,510),
                node("尺码",65,720),node("EU42",80,855,190,70,true).put("selected",true),
                node("数量1",700,1400),node(extra,65,1590),node("确定",80,1800,830,95,true))
            val p=sheet("")
            assertTrue(SkuEntry.opened(p))
            assertNull(p.addButton())
            assertNull(p.binding(item,item.specs))
            assertNotNull(p.binding(item,item.specs,fromPicker=true))
            for (label in listOf("立即购买","提交订单","确认支付","同意","开通")) {
                assertNull(sheet(label).binding(item,item.specs,fromPicker=true))
            }
        }
    }
}
