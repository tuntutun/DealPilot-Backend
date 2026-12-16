package com.dealpilot.mobile

import kotlinx.coroutines.runBlocking
import org.json.JSONArray
import org.json.JSONObject
import org.junit.Assert.*
import org.junit.Test

/** Replay native trees, including a re-ordered list. No merchant, model or actual cart is contacted. */
class CompareHarnessTest {
    private class Replay(val orig: Store, val dest: Store, val empty: Boolean = false) : ComparePort {
        var scene = "source"
        var standard = false
        var missing = false
        var different = false
        var skip = false
        val opened = mutableListOf<Store>()
        var frame = 0L
        var sorted = false
        val actions = mutableListOf<ReadAction>()
        val calls = mutableListOf<String>()
        var text = ""
        override fun page(store: Store): ComparePage {
            frame++
            return when (scene) {
                "source","detail" -> screen(store,frame,node("X201运动鞋黑色42码",50,400),
                    node("加入购物车",240,1750,340,80,true),node("购物车",60,1750,120,80,true))
                "sourceCart" -> sampleCart(store,frame,sku="黑色 42")
                "targetCart" -> sampleCart(store,frame,"1158")
                "search" -> screen(store,frame,node("搜索",800,105,120,60,true),
                    node(text,100,105,650,60).put("editable",true).put("focused",true).put("value",text))
                "list" -> {
                    if (empty) return screen(store,frame,node("无搜索结果",120,450))
                    val rows = mutableListOf(node("综合",32,182))
                    val order = if (sorted) listOf(2,1) else listOf(1,2)
                    for ((i,num) in order.withIndex()) {
                        val top = 320+i*525
                        val ref = "n"+rows.size
                        rows += node("",20,top,900,480,true)
                        rows += node("跑鞋品牌X201款",100,top+130,500).put("parentRef",ref)
                        rows += node("￥599",150,top+225).put("parentRef",ref)
                        rows += node(if (num==1) "跑鞋旗舰店" else "星空专卖店",120,top+310,340).put("parentRef",ref)
                    }
                    screen(store,frame,*rows.toTypedArray())
                }
                else -> error("invalid state")
            }
        }
        override suspend fun waitPage(store: Store, ready: (ComparePage) -> Boolean) =
            page(store).also { assertTrue(scene,ready(it)) }
        override suspend fun launch(store: Store) {
            assertEquals(dest,store)
            scene=if (standard) "targetCart" else "search"
        }
        override suspend fun back(site: Store) = error("unexpected back")
        override suspend fun act(site: Store, old: ComparePage, op: ReadAction, n: JSONObject?, q: String): Boolean {
            actions += op
            when (op) {
                ReadAction.CART -> { assertEquals("购物车",n?.optString("text")); scene=if (site==orig) "sourceCart" else "targetCart" }
                ReadAction.TYPE -> { assertEquals(dest,site); text=q }
                ReadAction.SUBMIT -> { assertEquals(text,q); scene="list" }
                ReadAction.DETAIL -> {
                    assertEquals(845,n!!.box().top)
                    scene="detail"
                }
                ReadAction.FORWARD -> return false
                else -> error("not permitted: "+op.name)
            }
            return true
        }
        override suspend fun cartEvidence(site: Store,progress: (String)->Unit):CartEvidence {
            assertEquals(if (site==orig)"sourceCart" else "targetCart",scene)
            opened+=site
            val sku=if (site==orig)"黑色 42" else "曜石黑 EU42"
            val box=Box(50,85,410,154)
            val row=SkuRow("X201跑鞋",sku,"跑鞋旗舰店",2,box,box,null)
            return CartEvidence(row,byteArrayOf(2),byteArrayOf(3),listOf(sku),listOf("尺码","颜色"))
        }
        override suspend fun cartTotal(site:Store,row:SkuRow): Long {
            assertEquals(site,opened.last())
            return if(site==orig)119800L else 115800L
        }
        override suspend fun product(site: Store,p: ComparePage) = ProductRead(byteArrayOf(5),listOf("X201","黑色42"))
        override suspend fun cards(site: Store,p: ComparePage,cards: List<Listing>) = cards.map { Candidate(it,byteArrayOf(1)) }
        override suspend fun readCart(site: Store,p: ComparePage,target: CartTarget) =
            CartReader.read(p.frame,site,target,p.cells,p.width,p.height)
        override fun encode(bytes: ByteArray) = "reference"
        override fun pair(images: List<ByteArray>,first: Int) = "pair"
        fun request(name:String,payload:JSONObject):JSONObject {
            if (name=="start_compare" && standard) assertEquals("cartSku",payload.getString("mode"))
            if (name!="compare_vision") return JSONObject().put("ok",true)
            val stage = payload.getString("stage")
            calls += stage
            if (standard) {
                val data=payload.getJSONObject("context")
                assertEquals("cartSku",data.getString("mode"))
                assertEquals(2,data.getInt("qty"))
                assertEquals(if(stage=="selection") 2 else 3,payload.getJSONArray("crops").length())
                if (stage=="cart_match") {
                    assertEquals(listOf("黑色","42"),data.getJSONObject("source").specs())
                    assertEquals("曜石黑 EU42",data.getString("rowSpec"))
                }
            }
            fun product()=JSONObject().put("shop","跑鞋旗舰店").put("item","X201")
            val value = when (stage) {
                "selection" -> product().put("qty",2).put("unit","双").put("name","运动鞋").put("query","X201")
                    .put("modelKnown",true).put("origin","selected").put("specs",JSONArray(listOf("黑色","42")))
                "cart_match" -> product().put("match","same").put("origin","selected").put("qty",2)
                    .put("specs",JSONArray(listOf("曜石黑",if (different) "EU41" else "EU42")))
                    .put("equivalent",true).put("reason","按选中项核对").put("evidence","两边均有已选标志")
                "rank" -> {
                    assertEquals(2,payload.getJSONObject("context").getJSONArray("cards").length())
                    assertEquals(2,payload.getJSONArray("crops").length())
                    sorted=true
                    JSONObject().put("items",JSONArray(listOf(1,2).map { JSONObject().put("id",it).put("match","same") }))
                }
                "panel" -> product().put("match","same").put("specs",JSONArray(listOf("曜石黑","EU42")))
                    .put("equivalent",true).put("optionIds",JSONArray()).put("reason","尺码对应").put("evidence","款号和颜色一致")
                else -> error("unexpected model")
            }
            if (skip && stage=="cart_match") value.put("match","skip").put("equivalent",false)
            if (missing && stage=="selection") value.put("specs",JSONArray())
            return JSONObject().put("result",value).put("calls",calls.size)
        }
    }
    @Test fun bothDirectionsReacquireSameShopAndUseThreeReads() = runBlocking {
        for ((source,target) in listOf(Store.TB to Store.JD,Store.JD to Store.TB,Store.TM to Store.JD)) {
            val r=CompareRun(source,target,CompareClock { 0 },listOf(),0)
            val phone=Replay(source,target)
            val harness=CompareHarness(r,phone,{ name,payload -> phone.request(name,payload) },{},{})
            assertEquals("比价完成",harness.execute())
            assertEquals(listOf("selection","rank","panel"),phone.calls)
            assertEquals(listOf(ReadAction.CART,ReadAction.TYPE,ReadAction.SUBMIT,
                ReadAction.DETAIL,ReadAction.CART),phone.actions)
            assertTrue(r.result("成功",System.currentTimeMillis()).contains(target.title+" 2双 便宜40"))
        }
    }
    @Test fun standardsOpenBothCartArrowsInEitherDirectionWithoutVisitingDetails() = runBlocking {
        for ((source,target) in listOf(Store.TB to Store.JD,Store.JD to Store.TB,Store.TM to Store.JD,Store.JD to Store.TM)) {
            val r=CompareRun(source,target,CompareClock { 0 },listOf("旧款41码"),1,true)
            val phone=Replay(source,target).apply { standard=true;scene="sourceCart" }
            val harness=CompareHarness(r,phone,{ n,p -> phone.request(n,p) },{},{})
            assertEquals("两边购物车已核对",harness.execute())
            assertEquals(listOf(source,target),phone.opened)
            assertEquals(listOf("selection","cart_match"),phone.calls)
            assertTrue(phone.actions.isEmpty())
            assertTrue(r.result("完成",System.currentTimeMillis()).contains(target.title+" 2双 便宜40"))
        }
    }

    @Test fun cartSelectionMustBeConfirmedBeforeLeavingAndConflictingSizesHaveNoSavings() = runBlocking {
        for (empty in listOf(true,false)) {
            val r=CompareRun(Store.TB,Store.JD,CompareClock { 0 },listOf(),0,true)
            val phone=Replay(r.source,r.target).apply { standard=true;scene="sourceCart";missing=empty;different=true }
            val harness=CompareHarness(r,phone,{ n,p -> phone.request(n,p) },{},{})
            if (empty) {
                try { harness.execute();fail("empty selection") } catch (_: CompareExit) {}
                assertEquals(listOf(Store.TB),phone.opened)
                assertNull(r.selection)
            } else {
                harness.execute()
                assertFalse(r.panel!!.getBoolean("equivalent"))
                assertFalse(r.result("完成",System.currentTimeMillis()).contains("便宜"))
            }
        }
    }

    @Test fun unrelatedTargetIsNotPromotedToSimilarEvenWhenSizeIsDifferent() = runBlocking {
        val r=CompareRun(Store.JD,Store.TB,CompareClock { 0 },listOf(),0,true)
        val phone=Replay(r.source,r.target).apply { standard=true;scene="sourceCart";different=true;skip=true }
        val result=CompareHarness(r,phone,{n,p -> phone.request(n,p)},{},{}).execute()
        assertEquals("另一边勾选的商品不匹配",result)
        assertEquals("skip",r.panel!!.getString("match"))
        assertNull(r.second)
    }

    @Test fun emptyListNeverCallsRank() = runBlocking {
        val phone = Replay(Store.TB,Store.JD,true)
        val r=CompareRun(phone.orig,phone.dest,CompareClock { 0 },listOf(),0)
        val done=CompareHarness(r,phone,{ n,p -> phone.request(n,p) },{},{}).execute()
        assertEquals("没有找到可核对的商品",done)
        assertEquals(listOf("selection"),phone.calls)
        assertNotNull(r.first)
        assertNull(r.second)
    }
}
