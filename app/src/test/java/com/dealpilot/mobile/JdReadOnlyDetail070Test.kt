package com.dealpilot.mobile

import org.json.JSONArray
import org.json.JSONObject
import org.junit.Assert.*
import org.junit.Test

class JdReadOnlyDetail070Test {
    private fun actual(): JSONObject = javaClass.classLoader!!.getResourceAsStream("jd-auth-detail-070/state.json")!!
        .bufferedReader().use { JSONObject(it.readText()) }
    private fun nodes(state: JSONObject) = state.getJSONArray("targets").let { rows ->
        (0 until rows.length()).map { rows.getJSONObject(it) }
    }
    private fun node(state: JSONObject, ref: String) = nodes(state).single { it.getString("ref") == ref }
    private fun remove(state: JSONObject, refs: Set<String>): JSONObject = state.put("targets",
        JSONArray(nodes(state).filter { it.getString("ref") !in refs }))
    private fun withoutRecordedNotification(): JSONObject {
        // Only this simulated state removes the recorded expanded system window.
        // It is not a claim that the original snapshot was safe to capture.
        val state=actual();val windows=state.getJSONArray("windows")
        return state.put("windows",JSONArray((0 until windows.length()).map { windows.getJSONObject(it) }
            .filter { it.getInt("id")!=2377 }))
    }

    @Test fun actualAuthenticationDetailIsRecognizedButItsSystemWindowStillBlocksCapture() {
        val state=actual()
        assertTrue(nodes(state).none { it.optString("text")=="加入购物车" })
        assertEquals("立即认证",node(state,"n78").getString("text"))
        assertTrue(GuidedSurface.jdReadOnlyDetail(state))
        assertEquals("capture_window_obscured",GuidedSurface.captureFailure(state))
        val windows=state.getJSONArray("windows")
        val overlay=(0 until windows.length()).map { windows.getJSONObject(it) }.single { it.getInt("id")==2377 }
        assertEquals("com.android.systemui",overlay.getString("package"))
        assertEquals(3,overlay.getInt("type"))
        val b=overlay.getJSONObject("bounds")
        assertTrue((b.getInt("right")-b.getInt("left"))*(b.getInt("bottom")-b.getInt("top")) >
            state.getInt("width")*state.getInt("height")/6)
        assertNull(GuidedSurface.captureFailure(withoutRecordedNotification()))
    }

    @Test fun everyIndependentDetailAnchorIsRequired() {
        val cases=listOf(setOf("n0","n1"),setOf("n5"),setOf("n7"),setOf("n43"),setOf("n11","n12"),
            setOf("n23","n30"),setOf("n30","n39"),setOf("n71"),setOf("n73"),setOf("n76"),setOf("n78"))
        for(refs in cases) {
            val state=remove(withoutRecordedNotification(),refs)
            assertFalse(refs.toString(),GuidedSurface.jdReadOnlyDetail(state))
            assertEquals(refs.toString(),"capture_surface_unconfirmed",GuidedSurface.captureFailure(state))
        }
        val onlyCta=withoutRecordedNotification()
        onlyCta.put("targets",JSONArray().put(node(onlyCta,"n78")))
        assertFalse(GuidedSurface.jdReadOnlyDetail(onlyCta))
        assertEquals("capture_surface_unconfirmed",GuidedSurface.captureFailure(onlyCta))
    }

    @Test fun obfuscatedTitleIdsAndPromotionChangesDoNotInvalidateTheProductShell() {
        val state=withoutRecordedNotification()
        node(state,"n43").put("resourceId","com.jd.lib.productdetail.feature:id/new_title_id")
        node(state,"n26").put("text","当前促销待查询")
        assertTrue(GuidedSurface.jdReadOnlyDetail(state))
        assertNull(GuidedSurface.captureFailure(state))
        // A second plausible title is ambiguous; never select one by array order.
        state.getJSONArray("targets").put(JSONObject(node(state,"n43").toString()).put("ref","other-title"))
        assertFalse(GuidedSurface.jdReadOnlyDetail(state))
    }

    @Test fun actualScrolledXmlUsesGalleryPriceAndTitleOrderRatherThanFixedScreenFractions() {
        // This separate saved UIAutomator tree is only page-classification evidence.
        // Its extra wrappers do not represent a native semantic-click replay.
        val state=javaClass.classLoader!!.getResourceAsStream("jd-auth-detail-070/secondary-from-uiautomator.json")!!
            .bufferedReader().use { JSONObject(it.readText()) }
        assertEquals(563,node(state,"u26").getJSONObject("bounds").getInt("bottom"))
        assertEquals(597,node(state,"u50").getJSONObject("bounds").getInt("top"))
        assertEquals(1102,node(state,"u124").getJSONObject("bounds").getInt("top"))
        assertTrue(GuidedSurface.jdReadOnlyDetail(state))
        // Preserve a later long description instead of mistaking it for a second product title.
        node(state,"u238").put("text","这是位于商品标题之后的较长配送信息占位描述")
        assertTrue(GuidedSurface.jdReadOnlyDetail(state))
    }

    @Test fun primaryPriceAndEarliestTitleMustBracketTwoOfferHeadings() {
        val longPrice=withoutRecordedNotification()
        node(longPrice,"n11").getJSONObject("bounds").put("bottom",1650)
        // Reorder the shorter child before its longer container: use the maximum
        // bottom among equally high prices, never whichever node appears first.
        longPrice.put("targets",JSONArray(nodes(longPrice).sortedBy { if(it.optString("ref")=="n12")0 else 1 }))
        assertFalse(GuidedSurface.jdReadOnlyDetail(longPrice))
        val earlierTitle=withoutRecordedNotification()
        val extra=JSONObject(node(earlierTitle,"n43").toString()).put("ref","earlier-title")
        extra.getJSONObject("bounds").put("top",1400).put("bottom",1450)
        earlierTitle.getJSONArray("targets").put(extra)
        assertFalse(GuidedSurface.jdReadOnlyDetail(earlierTitle))
    }

    @Test fun titleProductNamespaceAndGeometryCannotBeReplacedByGenericText() {
        for(change in listOf("resource","short_title","title_position","gallery_position","gallery_class","auth_position","auth_class","invalid_bounds")) {
            val state=withoutRecordedNotification()
            when(change) {
                "resource" -> node(state,"n43").put("resourceId","other.app:id/c7")
                "short_title" -> node(state,"n43").put("text","请认证")
                "title_position" -> node(state,"n43").getJSONObject("bounds").put("top",400)
                "gallery_position" -> node(state,"n5").getJSONObject("bounds").put("top",400)
                "gallery_class" -> node(state,"n5").put("className","android.widget.TextView")
                "auth_position" -> node(state,"n78").getJSONObject("bounds").put("top",2200)
                "auth_class" -> node(state,"n78").put("className","android.widget.TextView")
                else -> node(state,"n43").getJSONObject("bounds").put("right",1300)
            }
            assertFalse(change,GuidedSurface.jdReadOnlyDetail(state))
        }
        val claimOnly=remove(withoutRecordedNotification(),setOf("n11","n12"))
        assertTrue(node(claimOnly,"n21").getString("text").contains("¥1500"))
        assertFalse(GuidedSurface.jdReadOnlyDetail(claimOnly))
    }

    @Test fun protectedOtherPlatformAndUnreadyStatesRemainBlocked() {
        assertFalse(GuidedSurface.jdReadOnlyDetail(actual().put("packageName","com.taobao.taobao")))
        assertFalse(GuidedSurface.jdReadOnlyDetail(actual().put("protectedShop",true)))
        val challenge=withoutRecordedNotification()
        node(challenge,"n78").put("text","验证码")
        assertFalse(GuidedSurface.jdReadOnlyDetail(challenge))
        assertEquals("protected_surface",GuidedSurface.captureFailure(challenge))
        assertEquals("screen_not_ready",GuidedSurface.captureFailure(withoutRecordedNotification().put("screenReady",false)))
    }

    @Test fun verificationOverlayRejectsCaptureEvenWhenEveryProductAnchorRemains() {
        for(label in listOf("京东验证\n快速验证","快速验证","请先登录","请登录","登录后继续","登录\n验证码")) {
            val state=withoutRecordedNotification()
            state.getJSONArray("targets").put(JSONObject().put("ref","verification-overlay").put("text",label)
                .put("className","android.widget.TextView").put("bounds",JSONObject()
                    .put("left",100).put("top",400).put("right",1100).put("bottom",900)))
            assertFalse(label,GuidedSurface.jdReadOnlyDetail(state))
            assertEquals(label,"protected_surface",GuidedSurface.captureFailure(state))
            assertFalse(label,GuidedSurface.permits("tap","OPEN_DISCOUNT_PANEL",state,state,"workbench",true,boundNavigationTarget=true))
        }
    }

    @Test fun readOnlyShellAddsNoAuthenticationPurchaseOrClaimIntent() {
        val state=withoutRecordedNotification()
        assertTrue(GuidedSurface.permits("tap","OPEN_DISCOUNT_PANEL",state,state,"workbench",true,boundNavigationTarget=true))
        for(intent in listOf("AUTHENTICATE","LOGIN","BUY_NOW","PAY","CLAIM_PROMOTION","ADD_SELECTED_SKU"))
            assertFalse(intent,GuidedSurface.permits("tap",intent,state,state,"workbench",true,boundNavigationTarget=true))
        assertFalse(GuidedSurface.namedOfferChevron("立即认证"))
        assertFalse(GuidedSurface.permits("tap","OPEN_DISCOUNT_PANEL",state,state,"workbench",true,
            boundNavigationTarget=true,searchControl=node(state,"n78")))
        assertFalse(GuidedSurface.permits("tap","OPEN_DISCOUNT_PANEL",state,state,"workbench",true,
            boundNavigationTarget=true,searchControl=node(state,"n77")))
        assertTrue(GuidedSurface.permits("tap","OPEN_DISCOUNT_PANEL",state,state,"workbench",true,
            boundNavigationTarget=true,searchControl=node(state,"n36")))
        assertTrue(CommerceControlPolicy.blockedAction("tap","立即领取","OPEN_DISCOUNT_PANEL"))
        assertTrue(CommerceControlPolicy.blockedAction("tap","加入购物车","OPEN_DISCOUNT_PANEL"))
    }

    @Test fun changedPriceCannotReuseAnEarlierDetailCaptureForNavigation() {
        val before=withoutRecordedNotification();val after=withoutRecordedNotification()
        node(after,"n12").put("text","¥20399")
        assertTrue(GuidedSurface.jdReadOnlyDetail(after))
        assertFalse(GuidedSurface.sameCaptureContent(before,after))
        assertFalse(GuidedSurface.permits("tap","OPEN_DISCOUNT_PANEL",after,before,"workbench",true,boundNavigationTarget=true))
    }
}
