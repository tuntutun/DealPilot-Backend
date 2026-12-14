package com.dealpilot.mobile

import org.json.JSONObject
import org.junit.Assert.*
import org.junit.Test

class QuickRunnerTest {
    private fun at(text:String,x:Int=600,y:Int=1030)=QuickChoice(text,x-65,y-23,x+65,y+23)
    private fun frame(vararg controls:QuickChoice)=QuickFrame("jd",9,1280,2772,controls.toList(),byteArrayOf(),0)
    private fun plan(page:String)=JSONObject().put("page",page).put("matched",true).put("selected",true)

    @Test fun jdBatchIsScopedToTheSectionEvenWithSearchAndOtherCoupons() {
        val marker=at("限时加补券")
        val action=at("一键领取",1137,1034)
        val campaign=JSONObject().put("pageMarker","领券中心")
        val f=frame(at("搜索",610,350).copy(field=true),marker,action,at("一键领取",1128,1500),at("立即领取",1170,1160))
        assertEquals(action,f.campaignButton("领券中心","一键领取"))
        assertTrue(QuickRules.allowed("free",f,action,campaign))
        assertNull(frame(action).campaignButton("领券中心","一键领取"))
        assertNull(frame(marker,action,at("一键领取",933)).campaignButton("领券中心","一键领取"))
        assertFalse(QuickRules.allowed("free",frame(marker,action,at("开通会员")),action,campaign))
        assertFalse(QuickRules.allowed("free",frame(marker,action,at("安全验证")),action,campaign))
        assertFalse(QuickRules.allowed("free",f,at("去使用"),campaign))
        assertNull(frame(marker,at("已领取")).match(action))
    }

    @Test fun localAuthorityIsNotCreatedByModelOutput() {
        val p=plan("sku")
        val add=at("加入购物车",611,2530)
        val f=frame(add,at("42"),at("IM4136-501"))
        assertTrue(QuickRules.allowed("add",f,add,p))
        assertFalse(QuickRules.allowed("add",f,add,p,added=true))
        assertFalse(QuickRules.allowed("add",f,add,plan("sku").put("matched",false)))
        assertFalse(QuickRules.allowed("add",f,add,plan("sku").put("selected",false)))
        assertFalse(QuickRules.allowed("confirm_add",f,at("确定"),p))
        assertTrue(QuickRules.allowed("confirm_add",f,at("确定"),p,armed=true))
        for(word in listOf("购买","确认下单","提交订单","开通会员","免密支付","关注后领取","一键拼单","删除","去结算","充值")) {
            for(op in listOf("result","variant","free","add","confirm_add","search","dismiss","cart","entry"))
                assertFalse("$op $word",QuickRules.allowed(op,f,at(word),p,armed=true))
        }
        assertFalse(QuickRules.allowed("free",f,at("免费领取"),p.put("matched",false)))
    }

    @Test fun addConfirmationOnlyFollowsDetailNotAnotherSkuDispatch() {
        val a=OfferRun("tb",false)
        assertFalse(a.authorize("confirm_add","sku"))
        a.note("add",page="detail")
        assertFalse(a.authorize("add","detail"))
        assertTrue(a.authorize("confirm_add","sku"))
        a.note("confirm_add")
        assertFalse(a.authorize("confirm_add","sku"))
        assertFalse(a.authorize("variant","sku"))
        assertTrue(a.authorize("cart","detail"))
        val b=OfferRun("jd",true)
        b.note("add",page="sku")
        assertFalse(b.authorize("confirm_add","sku"))
        assertFalse(b.authorize("add","sku"))
        assertFalse(b.stalled("wait"))
        assertFalse(b.stalled("wait"))
        assertTrue(b.stalled("wait"))
    }

    @Test fun noToggleForMissingWrongOrGlobalCartCheckbox() {
        val p=plan("cart")
        val c=at("未选复选框",102,610).copy(check=false)
        val f=frame(c,at("购物车",200,130),at("合计",822,2480),at("款号鞋子",700,620))
        assertTrue(QuickRules.allowed("mark",f,c,p))
        assertFalse(QuickRules.allowed("unmark",f,c,p))
        assertFalse(QuickRules.allowed("mark",f,c.copy(check=null),p))
        assertFalse(QuickRules.allowed("mark",frame(c),c,p))
        assertFalse(QuickRules.allowed("mark",f.copy(choices=f.choices+at("全选",234,620)),c,p))
        assertTrue(f.stableContent(f,c))
        assertFalse(f.stableContent(f.copy(revision=1),c))
        assertFalse(f.stableContent(frame(c,at("变动款号",700,610)),c))
    }

    @Test fun drawnGutterIgnoresSolidBadges() {
        val stride=150
        val pixels=IntArray(stride*1500){0xffffff}
        for (y in -20..20) for (x in -20..20) {
            val radius=x*x+y*y
            if(radius in 17*17..400)pixels[stride*(400+y)+60+x]=0xbbbbbb
            if(radius<=400) {
                pixels[stride*(640+y)+60+x]=0xef3027
                val tick=if (x<=-2)x+8 else 3-x
                pixels[stride*(880+y)+60+x]=if(x in -11..11 && kotlin.math.abs(y-tick)<3)0xffffff else 0xef3027
            }
        }
        val boxes=QuickCartChecks.detect(1000,2000,pixels,stride,200)
        assertEquals(listOf(false,true),boxes.map { it.check })
        assertEquals(listOf(600,1080),boxes.map { it.y })
    }

    @Test fun rerunDoesNotReuseStaleQuotesAndPreservesTheReason() {
        var saved=""
        val ledger=QuickLedger(JSONObject()) { saved=it;true }
        val prices=JSONObject("""{"jd":{"minor":45600}}""")
        ledger.record("1","42 码",prices,query="型号")
        ledger.record("2","42 码",JSONObject(),JSONObject().put("jd","已售罄"),"型号")
        val restored=QuickLedger(JSONObject(saved)){true}
        assertEquals("已售罄",restored.latest!!.getJSONObject("skipped").getString("jd"))
        assertEquals("型号",restored.latest!!.getString("query"))
        assertEquals(0,restored.latest!!.getJSONObject("prices").length())
        assertEquals(2,restored.history.length())
    }
}
