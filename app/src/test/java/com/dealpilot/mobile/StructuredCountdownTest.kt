package com.dealpilot.mobile

import org.json.JSONArray
import org.json.JSONObject
import org.junit.Assert.*
import org.junit.Test

class StructuredCountdownTest {
    // Synthetic parent/child structure from the prior native a9l chain, with
    // the 063 incident's exact seconds-node 33->32 and 535->534 geometry.
    // The original incident did not contain the full live countdown tree.
    private fun node(id:Int,text:String,left:Int,top:Int,right:Int,bottom:Int,parent:String="n0")=JSONObject()
        .put("ref","n$id").put("parentRef",parent).put("text",text).put("value",text)
        .put("resourceId","shop:id/opaque$id").put("className","android.widget.TextView")
        .put("clickable",false).put("editable",false).put("selected",false).put("checked",JSONObject.NULL)
        .put("enabled",true).put("bounds",JSONObject().put("left",left).put("top",top).put("right",right).put("bottom",bottom))
    private fun state()=JSONObject().put("packageName","com.jingdong.app.mall").put("observerEpoch","fixture")
        .put("windowId",7).put("width",1280).put("height",2772).put("screenReady",true).put("capturedAtMs",100000L)
        .put("targets",JSONArray(listOf(
            node(0,"",0,0,1280,2772,"").put("className","android.widget.FrameLayout"),
            node(1,"示例笔记本 24GB 1TB",50,1940,1200,2050),
            node(2,"¥10995",50,1300,300,1400),
            node(3,"加入购物车",446,2540,850,2672),
            node(4,"店铺",45,2540,115,2672),
            node(5,"查看优惠明细",1190,1470,1230,1527).put("clickable",true),
            node(6,"",220,1470,535,1527).put("className","android.widget.LinearLayout").put("clickable",true),
            node(7,"限时立减4",220,1470,415,1527,"n6"),
            node(8,"15",428,1470,478,1527,"n6"),
            node(9,":",478,1470,485,1527,"n6"),
            node(10,"33",485,1470,535,1527,"n6")
        )))
    private fun row(state:JSONObject,ref:String):JSONObject {
        val nodes=state.getJSONArray("targets")
        return (0 until nodes.length()).map(nodes::getJSONObject).single { it.optString("ref")==ref }
    }
    private fun tick(before:JSONObject)=JSONObject(before.toString()).put("capturedAtMs",101100L).apply {
        row(this,"n10").put("text","32").put("value","32").getJSONObject("bounds").put("right",534)
        row(this,"n6").getJSONObject("bounds").put("right",534)
    }
    @Test fun splitMinuteSecondClockAndGlyphWidthPermitBoundReadOnlyNavigation() {
        val before=state();val after=tick(before)
        assertEquals(1,StructuredCountdown.match(before,after).groups)
        assertTrue(GuidedSurface.sameCaptureContent(before,after))
        assertTrue(GuidedSurface.permits("tap","OPEN_DISCOUNT_PANEL",after,before,"workbench",true,boundNavigationTarget=true))
        assertTrue(GuidedSurface.exactTarget(row(before,"n5"),row(after,"n5")))
        assertFalse(GuidedSurface.permits("tap","OPEN_DISCOUNT_PANEL",after,before,"workbench",true))
        assertFalse(GuidedSurface.permits("tap","CLAIM_PROMOTION",after,before,"workbench",true,boundNavigationTarget=true))
    }
    @Test fun minuteRolloverAndColonAttachedToNumberAreStillProvedClocks() {
        val before=state();row(before,"n10").put("text","00")
        val after=tick(before)
        row(after,"n8").put("text","14").getJSONObject("bounds").put("right",472)
        row(after,"n9").getJSONObject("bounds").put("left",472).put("right",479)
        row(after,"n10").put("text","59").getJSONObject("bounds").put("left",479).put("right",531)
        row(after,"n6").getJSONObject("bounds").put("right",531)
        assertTrue(GuidedSurface.sameCaptureContent(before,after))
        val combined=state()
        row(combined,"n8").put("text","15:").getJSONObject("bounds").put("right",485)
        combined.getJSONArray("targets").remove(9)
        assertTrue(GuidedSurface.sameCaptureContent(combined,tick(combined)))
    }
    @Test fun arbitraryDigitsMissingColonExpiryAndResetNeverBecomeCountdowns() {
        val mutations:List<(JSONObject)->Unit> = listOf(
            { row(it,"n7").put("text","价格4") },
            { row(it,"n7").put("text","限时优惠有效期至2026-12-01") },
            { row(it,"n9").put("text","") },
            { row(it,"n10").put("text","60") },
            { it.remove("capturedAtMs") },
            { row(it,"n10").put("clickable",true) }
        )
        for(change in mutations) {
            val before=state();change(before);val after=tick(before)
            assertFalse(before.toString(),GuidedSurface.sameCaptureContent(before,after))
        }
        val before=state()
        for(seconds in listOf("34","59","10")) {
            val after=tick(before);row(after,"n10").put("text",seconds)
            assertFalse(seconds,GuidedSurface.sameCaptureContent(before,after))
        }
        assertFalse(GuidedSurface.sameCaptureContent(before,tick(before).put("capturedAtMs",116000L)))
    }
    @Test fun labelAmountPriceSkuSelectionAndTargetChangesRemainBlocking() {
        val changes:List<(JSONObject)->Unit> = listOf(
            { row(it,"n7").put("text","限时立减5") },
            { row(it,"n2").put("text","¥10994") },
            { row(it,"n1").put("text","示例笔记本 32GB 2TB") },
            { row(it,"n1").put("selected",true) },
            { row(it,"n5").getJSONObject("bounds").put("right",1240) },
            { row(it,"n10").put("resourceId","shop:id/other") },
            { row(it,"n10").put("className","android.widget.EditText") },
            { row(it,"n10").put("parentRef","n0") },
            { row(it,"n0").put("resourceId","shop:id/differentRoot") },
            { row(it,"n6").getJSONObject("bounds").put("right",600) },
            { row(it,"n10").getJSONObject("bounds").put("top",1480) },
            { row(it,"n6").getJSONObject("bounds").put("bottom",1800) }
        )
        for(change in changes) {
            val before=state();val after=tick(before);change(after)
            assertFalse(after.toString(),GuidedSurface.sameCaptureContent(before,after))
            assertFalse(GuidedSurface.permits("tap","OPEN_DISCOUNT_PANEL",after,before,"workbench",true,boundNavigationTarget=true))
        }
        val before=state();val after=tick(before);row(after,"n5").getJSONObject("bounds").put("right",1240)
        assertFalse(GuidedSurface.exactTarget(row(before,"n5"),row(after,"n5")))
    }
    @Test fun actualTwoOfNinetyEightGeometryChangesAlreadyPassLayoutSettled() {
        val before=state();val rows=before.getJSONArray("targets")
        for(i in rows.length() until 98)rows.put(node(i,"",0,1600+i,100,1601+i))
        val after=tick(before)
        assertTrue(ForegroundWindowPolicy.layoutSettled(rows,after.getJSONArray("targets")))
        assertTrue(GuidedSurface.sameCaptureContent(before,after))
    }
    @Test fun failedClockDiagnosticIsBoundedAndSensitivePagesStillRedactIt() {
        val before=state();val after=tick(before);row(after,"n10").put("text","59")
        val context=GuidedSurface.captureChanges(before,after).getJSONObject("countdown_context")
        assertEquals(0,context.getInt("matched_groups"))
        assertTrue(context.getJSONArray("before").length()<=2)
        assertTrue(context.getJSONArray("before").getJSONObject(0).getJSONArray("nodes").length()<=9)
        assertTrue(context.toString().contains("限时立减4"))
        row(after,"n1").put("text","请输入验证码123456")
        val protected=GuidedSurface.captureChanges(before,after)
        assertTrue(protected.getBoolean("text_redacted"))
        assertFalse(protected.has("countdown_context"))
        assertFalse(protected.toString().contains("123456"))
    }
}
