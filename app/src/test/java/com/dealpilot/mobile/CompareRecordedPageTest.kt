package com.dealpilot.mobile

import org.json.JSONArray
import org.json.JSONObject
import org.junit.Assert.*
import org.junit.Test

/** Convert the archived controls to a fresh tree for every observation and action check. */
internal fun recordedSearchState(name: String): JSONObject {
    val raw=requireNotNull(ComparePage::class.java.getResourceAsStream("/$name.json"))
        .bufferedReader().use { it.readText() }
    val data=JSONObject(raw)
    data.optJSONObject("state")?.let { return it }
    if (data.has("targets")) return data
    val nodes = data.getJSONArray("controls").objects().map { c ->
        val b=c.getJSONArray("bounds")
        node(c.optString("text"),b.getInt(0),b.getInt(1),b.getInt(2)-b.getInt(0),b.getInt(3)-b.getInt(1),c.optBoolean("clickable"))
            .put("ref",c.optString("id")).put("parentRef",c.optString("parent_id"))
            .put("resourceId",c.optString("resource_id")).put("className",c.optString("class"))
            .put("editable",c.optBoolean("editable")).put("focused",c.optBoolean("editable"))
            .put("value",c.optString("text"))
    }
    return JSONObject().put("packageName",data.getString("package")).put("screenReady",true)
        .put("observerEpoch","test").put("targets",JSONArray(nodes)).put("windowId",12)
        .put("width",data.optInt("width",1080)).put("height",data.optInt("height",2340))
}

class CompareRecordedPageTest {
    private fun fixture(name:String)=ComparePage(recordedSearchState(name),1)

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
    @Test fun missingSubmitDoesNotPreventTypingAndOnlyFocusedConfirmedQueryCanUseIme() {
        for (name in listOf("jd-search-parent-native-096","jd-search-suggestions-086")) {
            val data=JSONObject(javaClass.getResourceAsStream("/$name.json")!!.bufferedReader().readText())
            fun noButton(key:String):ComparePage {
                val p=ComparePage(data.getJSONObject(key),1)
                p.find(ReadAction.SUBMIT)!!.put("enabled",false)
                p.searchField!!.put("imeEnter",true)
                return p
            }
            val p=noButton("before")
            val next=noButton("after")
            val field=p.searchField!!
            val q=field.getString("value")
            assertNull(next.find(ReadAction.SUBMIT))
            assertFalse(SearchInputGuard.stable(p.state,next.state,next.searchField,"TYPE_SEARCH"))
            assertNotNull(name,next.rebind(p,field,ReadAction.TYPE,q))
            assertNotNull(name,next.rebind(p,field,ReadAction.IME,q))
            assertNull(next.rebind(p,field,ReadAction.IME,q+"2"))
            next.searchField!!.put("imeEnter",false)
            assertNull(next.rebind(p,field,ReadAction.IME,q))
            next.searchField!!.put("imeEnter",true).put("focused",false)
            assertNull(next.rebind(p,field,ReadAction.IME,q))
            next.searchField!!.put("focused",true)
            next.state.put("truncated",true)
            assertNull(next.rebind(p,field,ReadAction.IME,q))
            next.state.put("truncated",false)
            next.nodes.last().put("resourceId","dialog")
            assertNull(next.rebind(p,field,ReadAction.TYPE,q))
            assertNull(next.rebind(p,field,ReadAction.IME,q))
        }
    }

    @Test fun comparisonBindsTheEditorAcrossRotatingHintsButDoesNotOverwriteInput() {
        val name="jd-search-input-idle-091"
        val p=fixture(name)
        val field=requireNotNull(p.searchField)
        fun changed()=fixture(name).also {
            it.node("n3")!!.put("text","换一条推荐词")
            it.node("n1")!!.put("text","")
        }
        val next=changed()
        assertSame(next.searchField,next.rebind(p,field,ReadAction.TYPE,"运动鞋"))
        for (change in listOf<(ComparePage)->Unit>(
            { it.searchField!!.put("value","用户刚输入的内容") },
            { it.searchField!!.put("enabled",false) },
            { it.node("n3")!!.put("editable",true) },
            { it.node("n3")!!.put("clickable",true) },
            { it.node("n3")!!.put("className","Dialog") },
            { it.state.put("searchScope","SHOP") },
            { it.state.put("observerEpoch","new") }
        )) {
            val unsafe=changed().also(change)
            assertNull(unsafe.rebind(p,field,ReadAction.TYPE,"运动鞋"))
        }
    }

    @Test fun androidHintMayRotateInsideTheFieldButRealInputHasPriority() {
        fun idle(hint:String,shown:Boolean):ComparePage=fixture("jd-search-input-idle-091").also {
            it.searchField!!.put("hintShown",shown).put("value",hint).put("text",hint)
        }
        val before=idle("推荐甲",true)
        val old=before.searchField!!
        assertNotNull(idle("推荐乙",true).rebind(before,old,ReadAction.TYPE,"商品"))
        assertNull(idle("推荐甲",false).rebind(before,old,ReadAction.TYPE,"商品"))
        assertNull(idle("用户输入",false).rebind(before,old,ReadAction.TYPE,"商品"))
    }

    @Test fun ellipsisNeedsVerificationAndAConflictingModelIsNeverAMatch() {
        val q="Nike HV1488-300 44.5"
        fun matches(value:String)=screen(Store.TB,1,node("搜索栏内容 "+value,120,125,620)).resultQueryMatches(q)
        assertEquals(true,matches(q))
        assertNull(matches("Nike HV1488-300…"))
        assertEquals(false,matches("Nike HV1488-301…"))
        assertEquals(false,matches("Nike HV1488-300"))
    }

    @Test fun resultHeaderReadsTheExactSearchTermAndIgnoresClearButton() {
        val p=fixture("jd-results-091")
        assertEquals(true,p.resultQueryMatches("小米手环"))
        assertEquals(false,p.resultQueryMatches("小米"))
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
