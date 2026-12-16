package com.dealpilot.mobile

import org.json.JSONArray
import org.json.JSONObject
import org.junit.Assert.*
import org.junit.Test

class CompareRecordedPageTest {
    private fun fixture(name:String): ComparePage {
        val data = JSONObject(requireNotNull(javaClass.getResourceAsStream("/$name.json")).bufferedReader().use { it.readText() })
        if (data.has("targets")) return ComparePage(data,1)
        val nodes = data.getJSONArray("controls").objects().map { c ->
            val b=c.getJSONArray("bounds")
            node(c.optString("text"),b.getInt(0),b.getInt(1),b.getInt(2)-b.getInt(0),b.getInt(3)-b.getInt(1),c.optBoolean("clickable"))
                .put("ref",c.optString("id")).put("parentRef",c.optString("parent_id"))
                .put("resourceId",c.optString("resource_id")).put("className",c.optString("class"))
                .put("editable",c.optBoolean("editable")).put("focused",c.optBoolean("editable"))
                .put("value",c.optString("text"))
        }
        return ComparePage(JSONObject().put("packageName",data.getString("package")).put("screenReady",true)
            .put("observerEpoch","test").put("targets",JSONArray(nodes)).put("windowId",12)
            .put("width",data.optInt("width",1080)).put("height",data.optInt("height",2340)),1)
    }

    @Test fun bothJdHomesBindOnlyTheCartTabNeverTheAdjacentAddButton() {
        for (name in listOf("jd-home-045","jd-home-chips-091")) {
            val p=fixture(name)
            val entry=requireNotNull(p.find(ReadAction.CART)) { name }
            assertTrue(p.label(entry).startsWith("购物车"))
            assertNotNull(name,fixture(name).rebind(p,entry,ReadAction.CART,""))
        }
    }
    @Test fun homepageHandlesRepeatedOrNestedLabels() {
        for (name in listOf("jd-home-045","jd-home-chips-091")) {
            val p=fixture(name)
            val entry=requireNotNull(p.find(ReadAction.SEARCH)) { name }
            assertNotNull(name,fixture(name).rebind(p,entry,ReadAction.SEARCH,"小米手环"))
        }
    }
    @Test fun readBackSearchIncludingLabelInsideClickableParent() {
        for(name in listOf("jd-search-input-079","jd-search-parent-20261208")) {
            val p=fixture(name)
            assertTrue(p.listings().isEmpty())
            val field=requireNotNull(p.searchField)
            assertNotNull(name,fixture(name).rebind(p,field,ReadAction.TYPE,"运动鞋"))
            val submit=requireNotNull(p.find(ReadAction.SUBMIT)) { name }
            assertNull(fixture(name).rebind(p,submit,ReadAction.SUBMIT,"未读回"))
            if (field.optString("value").isNotEmpty())
                assertNotNull(name,fixture(name).rebind(p,submit,ReadAction.SUBMIT,field.optString("value")))
        }
    }
    @Test fun jdSearchInputAndSubmitBindAcrossSuggestionUpdates() {
        for (name in listOf("jd-search-parent-native-096","jd-search-suggestions-086")) {
            val data=JSONObject(javaClass.getResourceAsStream("/$name.json")!!.bufferedReader().readText())
            val p=ComparePage(data.getJSONObject("before"),1)
            val next=ComparePage(data.getJSONObject("after"),2)
            val input=requireNotNull(p.searchField)
            val term=input.optString("value")
            assertNotNull(name,next.rebind(p,input,ReadAction.TYPE,term))
            assertNotNull(name,next.rebind(p,requireNotNull(p.find(ReadAction.SUBMIT)),ReadAction.SUBMIT,term))
        }
    }
    @Test fun productCardNextToCartButtonsBindsTheContainerOnly() {
        val p=fixture("jd-results-091")
        val listing = p.listings().first()
        assertEquals("n17",listing.node.getString("ref"))
        assertNotNull(fixture("jd-results-091").rebind(p,listing.node,ReadAction.DETAIL,""))
        assertNull(p.rebind(p,p.node("n21")!!,ReadAction.DETAIL,""))
        assertFalse(p.detail)
    }
}
