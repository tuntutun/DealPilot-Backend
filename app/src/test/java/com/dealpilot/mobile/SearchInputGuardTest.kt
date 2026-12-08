package com.dealpilot.mobile

import org.json.JSONObject
import org.junit.Assert.*
import org.junit.Test

class SearchInputGuardTest {
    private fun fixture(name: String): JSONObject = JSONObject(requireNotNull(
        javaClass.getResourceAsStream("/jd-search-suggestions-086.json"))
        .bufferedReader().use { it.readText() }).getJSONObject(name)
    private fun node(s: JSONObject, ref: String): JSONObject = s.getJSONArray("targets").let { a ->
        (0 until a.length()).map { a.getJSONObject(it) }.single { it.optString("ref") == ref }
    }
    private fun allowed(after: JSONObject, intent: String = "SUBMIT_SEARCH"): Boolean {
        val before = fixture("before")
        return GuidedSurface.permits(if (intent == "TYPE_SEARCH") "type_text" else "tap", intent,
            after, before, "host", true, boundSearchTarget = true,
            searchControl = node(before, if (intent == "TYPE_SEARCH") "n1" else "n5"))
    }
    @Test fun actualHistoryToSuggestionsRefreshKeepsOneUnchangedSearchButton() {
        val before = fixture("before"); val after = fixture("after")
        assertFalse(GuidedSurface.sameContent(before, after))
        assertTrue(SearchInputGuard.stable(before, after, node(before, "n5"), "SUBMIT_SEARCH"))
        assertTrue(allowed(after))
        assertTrue(allowed(after, "TYPE_SEARCH"))
        assertFalse(allowed(after, "OPEN_DISCOUNT_PANEL"))
        assertFalse(allowed(after, "SELECT_CART_ROW"))
    }
    @Test fun queryTargetWindowAndScopeChangesStillRefuse() {
        fun refuses(change: (JSONObject) -> Unit) { val after=fixture("after");change(after);assertFalse(allowed(after)) }
        refuses { node(it,"n1").put("text","另一商品").put("value","另一商品") }
        refuses { node(it,"n5").getJSONObject("bounds").put("left",900) }
        refuses { node(it,"n5").put("enabled",false) }
        refuses { node(it,"n6").put("text","领取红包") }
        refuses { node(it,"n3").put("text","店内搜索") }
        refuses { it.put("windowId",5000) }
        refuses { it.put("packageName","other.app") }
        refuses { it.put("truncated",true) }
        refuses { node(it,"n1").put("editable",false) }
        refuses { node(it,"n0").put("text","商品详情") }
    }
    @Test fun dialogsAndInputOverlaysDoNotPassAsSuggestions() {
        fun refuses(change: (JSONObject) -> Unit) { val after=fixture("after");change(after);assertFalse(allowed(after)) }
        refuses { node(it,"n9").put("text","京东验证") }
        refuses { node(it,"n9").put("text","关闭按钮") }
        refuses { node(it,"n7").put("resourceId","shop:id/poplayer") }
        refuses { node(it,"n8").put("className","android.widget.PopupWindow") }
        refuses { node(it,"n9").put("editable",true) }
        refuses { node(it,"n8").put("bounds",JSONObject().put("left",0).put("top",0).put("right",1280).put("bottom",2772)) }
    }
    @Test fun tallClickableLayersPartlyCoveringSearchControlsAreNotSuggestions() {
        for ((intent, box) in listOf(
            "SUBMIT_SEARCH" to listOf(1000,360,1270,1300), // Covers the tap point, but not the whole button.
            "SUBMIT_SEARCH" to listOf(1190,420,1270,1300), // Only overlaps the button's lower-right edge.
            "TYPE_SEARCH" to listOf(600,250,900,1300), // Partly covers the editor, below its top edge.
        )) {
            val after = fixture("after")
            // Extending below the search chrome must not hide this layer from the guard.
            node(after,"n8").put("text","知道了").put("bounds",JSONObject()
                .put("left",box[0]).put("top",box[1]).put("right",box[2]).put("bottom",box[3]))
            assertFalse("$intent: $box", allowed(after,intent))
        }
    }
    @Test fun recorded096ParentAllowsSuggestionRefreshButNeverAResultOrChangedQuery() {
        val fixture = JSONObject(requireNotNull(javaClass.getResourceAsStream("/jd-search-parent-native-096.json"))
            .bufferedReader().use { it.readText() })
        val before = fixture.getJSONObject("before"); val after = fixture.getJSONObject("after")
        val parent = node(before, "n5")
        assertFalse(node(before, "n6").getBoolean("clickable"))
        assertTrue(parent.getBoolean("clickable"))
        assertTrue(SearchInputGuard.stable(before, after, parent, "SUBMIT_SEARCH"))
        assertTrue(GuidedSurface.permits("tap", "SUBMIT_SEARCH", after, before, "host", true,
            boundSearchTarget = true, searchControl = parent))
        assertFalse(SearchInputGuard.stable(before, after, node(before, "n10"), "SUBMIT_SEARCH"))
        node(after, "n1").put("text", "另一商品").put("value", "另一商品")
        assertFalse(SearchInputGuard.stable(before, after, parent, "SUBMIT_SEARCH"))
    }
    @Test fun actualSearchControlsAreRequiredAndDoNotAuthorizeAResultRow() {
        val before=fixture("before");val after=fixture("after")
        assertFalse(SearchInputGuard.stable(before,after,null,"SUBMIT_SEARCH"))
        assertFalse(SearchInputGuard.stable(before,after,node(before,"n12"),"SUBMIT_SEARCH"))
        assertFalse(SearchInputGuard.stable(before,after,node(before,"n5"),"OPEN_SEARCH"))
        node(after,"n1").put("editable",false)
        assertFalse(SearchInputGuard.stable(before,after,node(before,"n5"),"SUBMIT_SEARCH"))
    }
}
