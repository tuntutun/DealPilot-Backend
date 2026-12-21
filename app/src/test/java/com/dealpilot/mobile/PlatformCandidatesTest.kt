package com.dealpilot.mobile

import org.json.JSONArray
import org.json.JSONObject
import org.junit.Assert.*
import org.junit.Test

class PlatformCandidatesTest {
    private val title="运动鞋 IM4136-405 绿黑 43码"
    private fun page(site:Store,tag:String="",res:String="",name:String=title):ComparePage =
        screen(site,1,node("综合",40,161),node("",20,320,900,480,true),
            node(name,70,465,780).put("parentRef","n1"),
            node("￥599",150,570).put("parentRef","n1"),
            node("运动旗舰店",120,650,340).put("parentRef","n1"),
            node(tag,95,350,300).put("parentRef","n1").put("resourceId",res),
            node("直播中",40,1000)) // unrelated sibling

    @Test fun aMediaBadgeRejectsOnlyItsCardAndIsRecheckedBeforeClick() {
        for (site in Store.entries) {
            val first=page(site)
            val card=first.listings().single()
            assertEquals(title,card.title)
            assertNotNull(page(site).rebind(first,card.node,ReadAction.DETAIL,""))
            val badge=when (site) {
                Store.JD -> "京东直播"
                Store.TB -> "淘宝直播"
                Store.TM -> "天猫直播"
            }
            for (tag in listOf(badge,"进入直播间","直播中 78人观看","播放视频","看直播","视频讲解")) {
                val fresh=page(site,tag=tag)
                assertTrue(tag,fresh.listings().isEmpty())
                assertNull(fresh.rebind(first,card.node,ReadAction.DETAIL,""))
            }
            assertTrue(page(site,res=site.pkg+":id/live_room_card").listings().isEmpty())
            assertTrue(page(site,res=site.pkg+":id/short_video_entry").listings().isEmpty())
        }
    }

    @Test fun mediaWordsInAnOrdinaryProductNameAreNotNavigation() {
        for (title in listOf("支持播放视频的投影仪","直播间同款运动鞋","手机直播支架 视频录制套装")) {
            assertEquals(title,page(Store.JD,name=title).listings().single().title)
        }
    }

    private fun selection()=JSONObject().put("origin","selected").put("modelKnown",true)
        .put("item","运动鞋 IM4136-405").put("specs",JSONArray(listOf("绿黑 IM4136-405","43")))

    @Test fun stopCollectingOnlyForExactKnownCodesAndCorroboratedSpecs() {
        for (site in Store.entries) {
            fun found(item:String=title,source:JSONObject=selection())=PlatformCandidates.enough(site,source,
                listOf(Listing("运动旗舰店",item,JSONObject())))
            assertTrue(found())
            assertTrue(found("运动鞋 绿黑 IM4136-405 EU43"))
            assertFalse(found(source=selection().put("origin","inferred")))
            assertFalse(found(source=selection().put("modelKnown",false)))
            assertFalse(found(source=selection().put("needsEvidence",true)))
            assertFalse(found(source=selection().put("item","运动鞋")))
            for (conflict in listOf("IM4136-4050","IM4136-405A","XIM4136-405","IM4136-405-1",
                "IM4136-405 Pro","IM4136-405 IM4136-407")) {
                assertFalse(conflict,found("运动鞋 $conflict 绿黑 43码"))
            }
            assertFalse(found("适用于$title 鞋垫"))
            assertFalse(found("运动鞋 IM4136-405 蓝色 43码"))
            assertFalse(found("运动鞋 IM4136-405 绿黑 43.5码"))
            assertFalse(found("运动鞋 IM4136-405 绿黑 42码 43码"))
            assertFalse(found("运动鞋 IM4136-405 绿黑"))
        }
    }

    @Test fun candidateIdsAndRankCanBeJoinedFromPrivateTraceWithoutNodeData() {
        val listing=Listing("运动旗舰店",title,JSONObject().put("text","secret"))
        val line=PlatformCandidates.collected(Store.JD,7,3,listing)
        assertTrue(line.startsWith("candidate_card "))
        assertFalse(line.contains("secret"))
        val card=JSONObject(line.substringAfter(' '))
        assertEquals(title,card.getString("title"))
        assertEquals("运动旗舰店",card.getString("shop"))
        assertEquals(3,card.getInt("screen"))
        val choice=JSONObject().put("match","near").put("reason","缺少颜色").put("needsEvidence",true)
        val ranked=PlatformCandidates.ranked(Store.JD,7,1,choice)
        assertTrue(ranked.startsWith("candidate_rank "))
        val decision=JSONObject(ranked.substringAfter(' '))
        assertEquals(card.getInt("id"),decision.getInt("id"))
        assertEquals(1,decision.getInt("rank"))
        assertTrue(decision.getBoolean("needsEvidence"))
        assertEquals("缺少颜色",decision.getString("reason"))
    }

    @Test fun numbersInCodesOrLargerCapacitiesAreNotIndependentSpecEvidence() {
        fun found(code:String,spec:String,title:String):Boolean {
            val product=selection().put("item",code).put("specs",JSONArray(listOf(spec)))
            return PlatformCandidates.enough(Store.TB,product,listOf(Listing("",title,JSONObject())))
        }
        assertFalse(found("AB123-43","43","跑鞋 AB123-43"))
        assertFalse(found("RMB999","黑色","耳机 RMB999 黑色"))
        assertFalse(found("X201","128GB","手机 X201 1128GB"))
        assertFalse(found("X201","128GB","手机 X201 128GB 256GB"))
        assertTrue(found("X201","128GB","手机 X201 128GB"))
    }

    @Test fun logEscapingCannotBreakTraceOrLeakPrivateLabels() {
        val unsafe=Listing("微信 123456","鞋 １３８ １２３４ ５６７８",JSONObject())
        val line=PlatformCandidates.collected(Store.TB,1,1,unsafe)
        assertFalse(line.contains("1234"))
        assertFalse(line.contains("１２３４"))
        assertEquals("[已隐藏]",JSONObject(line.substringAfter(' ')).getString("title"))
        val choice=JSONObject().put("reason","地址秘密").put("match","unknown-email@example.com")
        val rank=PlatformCandidates.ranked(Store.TB,1,1,choice)
        assertFalse(rank.contains("秘密"))
        assertFalse(rank.contains("@"))
        val long=Listing("专卖店","\"".repeat(110),JSONObject())
        for (entry in listOf(PlatformCandidates.collected(Store.TM,8,4,long),
            PlatformCandidates.ranked(Store.TM,8,7,choice.put("reason",long.title)))) {
            assertTrue(entry.length<=180)
            assertFalse(entry.contains('\n'))
            JSONObject(entry.substringAfter(' '))
        }
    }
}
