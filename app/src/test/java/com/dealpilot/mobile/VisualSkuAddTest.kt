package com.dealpilot.mobile

import org.json.JSONArray
import org.json.JSONObject
import org.junit.Assert.*
import org.junit.Test

class VisualSkuAddTest {
    private fun line(text: String, y: Int, l: Int=50, r: Int=1000) = JSONObject().put("text",text)
        .put("bounds",JSONArray(listOf(l,y,r,y+60)))
    private fun rows(button: String="加入购物车") = JSONArray(listOf(line("零度白；12GB+1TB",900),
        line("更多版本",1060),line("机身颜色（4）",1760),line("存储容量",2190),line(button,2560,470,810)))
    private fun shell() = JSONObject().put("screenReady",true).put("packageName","com.taobao.taobao")
        .put("windowId",9).put("width",1280).put("height",2772).put("targets",JSONArray())

    @Test fun opaqueTaobaoSheetCanBeCapturedAfterSelectionHandoff() {
        val state=shell()
        assertFalse(GuidedSurface.canCapture(state))
        assertTrue(GuidedSurface.canCapture(state,selectedHandoff=true))
        assertFalse(GuidedSurface.canCapture(state.put("protectedShop",true),selectedHandoff=true))
        state.remove("protectedShop")
        assertFalse(GuidedSurface.canCapture(state.put("screenReady",false),selectedHandoff=true))
    }
    @Test fun imageLocatesExactAddButtonWithoutParsingSpecOrQuantity() {
        val entries=rows()
        assertEquals(640,VisualSkuAdd.find(entries,1280,2772)?.x)
        entries.getJSONObject(0).put("text","无法读出所选规格")
        assertNotNull(VisualSkuAdd.find(entries,1280,2772))
        for (name in listOf("立即购买","加入购物车并购买","领券加购","去结算"))
            assertNull(VisualSkuAdd.find(rows(name),1280,2772))
        assertNull(VisualSkuAdd.find(rows().put(line("加入购物车",2400,470,810)),1280,2772))
        assertNull(VisualSkuAdd.find(rows().put(line("确认订单",300)),1280,2772))
        assertNull(VisualSkuAdd.find(JSONArray(listOf(line("加入购物车",2560,470,810))),1280,2772))
    }
    @Test fun ocrNoiseInTaobaoSheetHeadingsAndButtonStillBindsTheAddButton() {
        // Real 0.5.53 capture: empty accessibility tree, OCR "「机身颜色【4" and "存储客量".
        val sheet=JSONArray(listOf(line("¥7999",367,312,468),line("「机身颜色【4",634,48,304),line("存储客量",1607,48,215),
            line("16GB+512GB ¥7999",1850,77,414),line("优选服务",2008,48,216),line("|加入购物车",2171,427,649)))
        val button=VisualSkuAdd.find(sheet,1080,2340)!!
        assertEquals("加入购物车",button.label)
        assertEquals("add",button.operation)
        assertNull(VisualSkuAdd.find(JSONArray(listOf(line("颜色很好看的手机壳推荐",634),line("加入购物车",2171,427,649))),1080,2340))
    }
    @Test fun detailEntryLabelMatchesTheCaptionSentByTheTask() {
        val detail=JSONArray(listOf(line("店铺",2200,30,110),line("客服",2200,150,230),line("收藏",2200,270,350),
            line("|加入购物车",2190,454,660),line("领券购买",2190,760,960)))
        val button=VisualSkuAdd.find(detail,1080,2340)!!
        assertEquals("加入购物车",button.label)
        assertEquals("entry",button.operation)
    }
    @Test fun realJdDetailAndTwoCharacterConfirmationBindDifferentOperations() {
        fun fixture(name: String) = JSONObject(javaClass.classLoader!!.getResource(name)!!.readText())
        val detail=fixture("jd-selected-detail-047.json")
        val sheet=fixture("jd-selected-confirm-047.json")
        assertEquals("entry",VisualSkuAdd.find(detail.getJSONArray("records"),1280,2772)?.operation)
        val button=VisualSkuAdd.find(sheet.getJSONArray("records"),1280,2772)!!
        assertEquals("确定",button.label)
        assertEquals("confirm",button.operation)
        assertEquals("add",VisualSkuAdd.find(sheet.getJSONArray("records"),1280,2772,true)?.operation)
        assertNull(VisualSkuAdd.find(sheet.getJSONArray("records"),1280,2772,false,true))
        val changed=JSONArray(sheet.getJSONArray("records").toString())
        for (i in 0 until changed.length()) if (changed.getJSONObject(i).optString("text")=="一年质保")
            changed.getJSONObject(i).put("text","免费上门退换")
        assertEquals(VisualSkuAdd.contentKey(sheet.getJSONArray("records"),2772),VisualSkuAdd.contentKey(changed,2772))
        changed.put(line("数量2",800))
        assertNotEquals(VisualSkuAdd.contentKey(sheet.getJSONArray("records"),2772),VisualSkuAdd.contentKey(changed,2772))
        assertNull(VisualSkuAdd.find(JSONArray(listOf(line("确定",2550,590,690))),1280,2772))
        assertNull(VisualSkuAdd.find(rows("确定").put(line("立即购买",2500)),1280,2772))
    }

    @Test fun imageProofCannotAuthorizeAnotherTaskFrameOrPoint() {
        val state=shell(); val lines=rows(); val button=VisualSkuAdd.find(lines,1280,2772)!!
        val proof=VisualSkuFrame("task","photo","com.taobao.taobao",9,button,VisualSkuAdd.contentKey(lines,2772))
        val handoff="0123456789abcdef0123456789abcdef"
        val args=JSONObject().put("selected_sku_frame","photo").put("selected_sku_handoff",handoff)
            .put("selected_sku_authorized",true).put("selected_sku_visual",true).put("target_id","visual:selected-add")
            .put("target_text","加入购物车").put("x",button.x).put("y",button.y)
        val req=JSONObject().put("request_id","task:SOURCE:ADD_SELECTED_SKU:$handoff").put("args",args)
        assertTrue(proof.matches("task",req,state))
        assertFalse(proof.matches("other",req,state))
        assertFalse(proof.matches("task",req,shell().put("windowId",10)))
        args.put("x",10); assertFalse(proof.matches("task",req,state)); args.put("x",button.x)
        args.put("selected_sku_frame","old"); assertFalse(proof.matches("task",req,state))
        val changed=rows(); changed.getJSONObject(0).put("text","曜石黑；12GB+512GB")
        assertNotEquals(proof.content,VisualSkuAdd.contentKey(changed,2772))
    }
}
