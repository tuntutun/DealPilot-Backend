package com.dealpilot.mobile

import org.json.JSONArray
import org.json.JSONObject
import org.junit.Assert.*
import org.junit.Test

class PriorAdditionTest {
    private fun runFor(site:Store=Store.JD) =
        CompareRun(if (site==Store.JD) Store.TB else Store.JD,site,CompareClock { 0L },emptyList(),0,true,
            started=200_000_000L).apply {
            rowStamp="店铺|跑鞋|紫色39"
            selection=JSONObject().put("item","IM4136-501").put("specs",JSONArray(listOf("紫色","尺码：39")))
        }

    private fun history(run:CompareRun)=JSONObject().put("id","prior").put("written",true)
        .put("updated",run.started-500).put("effect","加购待确认")
        .put("source",run.source.code).put("target",run.target.code).put("rowStamp",run.rowStamp)

    @Test fun matchingHistoryOnlyRequestsAnotherLook() {
        for (site in listOf(Store.JD,Store.TB)) {
            val run=runFor(site)
            val row=history(run)
            for (effect in listOf("已加购，合计待核","加购待确认","已点加购入口，未确认规格，不再加购",
                    "未确认入车结果，请核对购物车","购物车已有匹配商品，未重复加购","请核对目标购物车"))
                assertTrue(effect,run.priorAddition(row.put("effect",effect)))
            assertFalse(run.written)
            assertNull(run.cartRow)
            assertNull(run.second)
            for (effect in listOf("未加购","未自动加购","加购失败","复用已有商品，未加购 · 已勾选目标商品"))
                assertFalse(effect,run.priorAddition(row.put("effect",effect)))
        }
    }

    @Test fun onlyAPreviousWriteOnTheSameRouteAndSourceQualifies() {
        val run=runFor()
        for ((key,value) in listOf("id" to run.id,"written" to false,"source" to "tm","target" to "tb",
                "rowStamp" to "店铺|跑鞋|紫色42","updated" to run.started+1,"updated" to run.started-86_400_001L))
            assertFalse(key,run.priorAddition(history(run).put(key,value)))
        run.rowStamp="||"
        assertFalse(run.priorAddition(history(run)))
    }

    @Test fun aTruncatedSummaryRequiresTheModelAndAllSourceSpecs() {
        val run=runFor()
        val row=history(run).put("rowStamp","店铺|跑鞋…|紫色…").put("item","im4136-501")
            .put("specs",JSONArray(listOf("尺码:39","紫色")))
        assertTrue(run.priorAddition(row))
        assertFalse(run.priorAddition(row.put("item","IM4136-405")))
        row.put("item","IM4136-501")
        for (attrs in listOf(listOf("紫色"),listOf("紫色","尺码:39.5"),listOf("紫色",39),emptyList<Any>()))
            assertFalse(run.priorAddition(row.put("specs",JSONArray(attrs))))
        run.selection!!.put("item","跑鞋")
        assertFalse(run.priorAddition(row.put("item","跑鞋").put("specs",run.selection!!.getJSONArray("specs"))))
    }
}
