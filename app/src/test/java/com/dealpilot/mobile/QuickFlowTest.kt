package com.dealpilot.mobile

import kotlinx.coroutines.runBlocking
import org.json.JSONObject
import org.junit.Assert.*
import org.junit.Test

/** Only screen I/O and model responses are scripted. */
class QuickFlowTest {
    private fun line(s:String,x:Int=600,y:Int=950)=QuickChoice(s,x-55,y-20,x+55,y+20)
    private fun page(vararg rows:QuickChoice)=QuickFrame("jd",1,1280,2772,rows.toList(),byteArrayOf(1,2),0)
    private val source=page(line("运动鞋 X501"),line("42",400,1100),line("加入购物车",580,2510))
    private val cart=page(line("购物车",300,150),line("X501 42"),line("合计 ¥469",930,2460))
    private val route=JSONObject("""{"jd-shop":{"entry":"领券中心","page":"领券中心","action":"一键领取"}}""")
    private val jd=page(line("限时加补券"),line("一键领取",1137),line("立即领取",1006,1210))
    private class Screen:ShoppingScreen {
        var active="jd"
        val log=mutableListOf<String>()
        val images=ArrayDeque<QuickFrame>()
        val decisions=ArrayDeque<JSONObject>()
        override val revision=0
        override fun note(event:String, site:String, detail:String) { log.add(event) }
        override fun site()=active
        override suspend fun settle(ms:Long) {}
        override suspend fun frame(site:String,purpose:String,native:Boolean):QuickFrame {
            assertEquals(active,site)
            return images.removeFirst().copy(site=site)
        }
        override suspend fun think(frame:QuickFrame,request:JSONObject,reference:ByteArray?):JSONObject {
            if (active=="tb") assertArrayEquals(byteArrayOf(1,2),reference)
            return decisions.removeFirst()
        }
        override suspend fun tap(frame:QuickFrame,c:QuickChoice,op:String,plan:JSONObject,
                                 added:Boolean,armed:Boolean,preflight:()->Boolean):Boolean {
            assertTrue("$op ${c.label}",QuickRules.allowed(op,frame,c,plan,added,armed))
            assertTrue(preflight())
            log.add("tap/$active/$op/${c.label}")
            return true
        }
        override fun editing(site:String)=true
        override suspend fun type(site:String,query:String):Boolean { log.add("type/$site/$query");return true }
        override suspend fun scroll(frame:QuickFrame)=false
        override fun back(site:String)=false
        fun step(f:QuickFrame,op:String,page:String,index:Int=0):JSONObject {
            images.add(f)
            return JSONObject().put("action",op).put("choice",index).put("page",page)
                .put("matched",true).put("selected",true).also { decisions.add(it) }
        }
    }

    @Test fun receiptIsRequiredForCountAndConfirmedFailureCanRetry() = runBlocking {
        val ledger=QuickLedger(JSONObject()){true}
        val screen=Screen()
        val runner=QuickCoupons(ledger,screen,{ _,_ -> true }) { _,_ -> }
        screen.images.addAll(listOf(jd,page(line("领取失败")),jd,page(line("领取成功2张"))))
        repeat(3) { runner.run(listOf("jd-shop"),route) }
        assertEquals(2L,ledger.total)
        assertEquals(2,screen.log.count { it=="tap/jd/free/一键领取" })
        assertTrue(screen.log.containsAll(listOf("claim_failed","claimed")))
        assertTrue(screen.images.isEmpty())
    }

    @Test fun knownClaimAndUnquantifiedSuccessDoNotInventCount() = runBlocking {
        val prior=page(line("限时加补券"),line("已领取",1137),line("立即领取",1006,1210))
        for(frames in listOf(listOf(prior),listOf(jd,prior),listOf(jd,jd,jd,jd))) {
            val ledger=QuickLedger(JSONObject()){true}
            val screen=Screen()
            screen.images.addAll(frames)
            val runner=QuickCoupons(ledger,screen,{ _,_ -> true }) { _,_ -> }
            repeat(2) { runner.run(listOf("jd-shop"),route) }
            assertEquals(0L,ledger.total)
            assertEquals(if(frames.size==1)0 else 1,screen.log.count { it.startsWith("tap/") })
            assertEquals(frames.size==4,ledger.pending().isNotEmpty())
            assertTrue("jd-shop" in ledger.locked())
            assertTrue(screen.images.isEmpty())
        }
    }

    @Test fun twoShopModelLoopSearchesTypesSelectsAddsAndReadsOnlyLiveCart() = runBlocking {
        val s=Screen()
        s.step(source,"identified","sku").put("target","运动鞋 X501 42 一双").put("query","运动鞋 X501")
        s.step(source,"add","sku",2)
        s.step(page(line("已加入购物车"),line("购物车",300,2200)),"cart","detail",1)
        s.step(cart,"quote","cart").put("isolated",true).put("minor",46900)
        s.images.add(cart)
        s.step(page(line("搜索",520,210)),"search","home")
        s.step(page(line("运动鞋 X501")),"result","results")
        s.step(page(line("选择尺码")),"options","detail")
        s.step(source,"variant","sku",1)
        s.step(source,"add","sku",2)
        s.step(page(line("已加入购物车"),line("购物车",300,2200)),"cart","detail",1)
        val box=line("未选复选框",70,940).copy(check=false)
        s.step(cart.copy(choices=cart.choices+box),"mark","cart",3)
        s.step(cart,"quote","cart").put("isolated",true).put("minor",46900)
        s.images.add(cart.copy(choices=cart.choices.dropLast(1)+line("合计 ¥888",930,2460)))
        val ledger=QuickLedger(JSONObject()){true}
        val runner=QuickRunner(s,{ site,term ->
            assertEquals("运动鞋 X501",term);s.active=site;true
        },{}) { target,query,quotes,skip -> ledger.record("1",target,quotes,skip,query) }
        runner.run(listOf("jd","tb"))
        assertEquals(listOf("tap/jd/add/加入购物车","tap/jd/cart/购物车","tap/tb/search/搜索","type/tb/运动鞋 X501",
            "tap/tb/result/运动鞋X501","tap/tb/options/选择尺码","tap/tb/variant/42","tap/tb/add/加入购物车",
            "tap/tb/cart/购物车","tap/tb/mark/未选复选框"),s.log.filter { "/" in it })
        assertTrue(s.decisions.isEmpty() && s.images.isEmpty())
        assertEquals(1,ledger.history.length())
        assertEquals(listOf("jd" to 46900L),QuickPolicy.ranks(ledger.latest!!.getJSONObject("prices")))
        assertTrue(ledger.latest!!.getJSONObject("skipped").getString("tb").contains("画面变动"))
    }
}
