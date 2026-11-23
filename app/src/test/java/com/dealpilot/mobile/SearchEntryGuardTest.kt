package com.dealpilot.mobile

import org.json.JSONObject
import org.junit.Assert.*
import org.junit.Test

class SearchEntryGuardTest {
    private fun home() = JSONObject(requireNotNull(javaClass.getResourceAsStream("/jd-home-045.json"))
        .bufferedReader().use { it.readText() })
    private fun node(s: JSONObject, ref: String): JSONObject = s.getJSONArray("targets").let { a ->
        (0 until a.length()).map { a.getJSONObject(it) }.single { it.optString("ref")==ref }
    }
    @Test fun rotatingJdHintsAndCategoryMotionDoNotInvalidateTheUnchangedEntry() {
        val old=home(); val next=home(); val target=node(old,"n98")
        node(next,"n100").put("text","mac bookpro m5 搜索栏").put("value","mac bookpro m5")
        node(next,"n94").getJSONObject("bounds").put("left",377)
        assertTrue(SearchEntryGuard.stable(old,next,target))
        assertFalse(GuidedSurface.permits("tap","OPEN_SEARCH",next,old,"host",true,boundSearchTarget=true))
        assertTrue(GuidedSurface.permits("tap","OPEN_SEARCH",next,old,"host",true,
            boundSearchTarget=true,searchControl=target))
        assertFalse(GuidedSurface.permits("tap","SUBMIT_SEARCH",next,old,"host",true,
            boundSearchTarget=true,searchControl=target))
    }
    @Test fun changedTargetScopeWindowOrMissingControlStillRefuse() {
        val old=home();val target=node(old,"n98")
        fun refused(change:(JSONObject)->Unit) {
            val next=home();change(next);assertFalse(SearchEntryGuard.stable(old,next,target))
        }
        refused { node(it,"n98").getJSONObject("bounds").put("left",40) }
        refused { node(it,"n98").put("enabled",false) }
        refused { node(it,"n98").put("text","店内搜索") }
        refused { node(it,"n100").put("text","小时达搜索") }
        refused { it.put("windowId",999) }
        refused { it.put("packageName","other.app") }
        refused { node(it,"n105").put("text","");node(it,"n109").put("text","") }
        assertFalse(SearchEntryGuard.stable(old,old,null))
        assertFalse(SearchEntryGuard.stable(old,old,node(old,"n102")))
    }
}
