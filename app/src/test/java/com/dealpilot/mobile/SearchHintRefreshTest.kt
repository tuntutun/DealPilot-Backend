package com.dealpilot.mobile

import org.junit.Assert.*
import org.junit.Test

/** Grey suggested words rotate in the home search bar of JD and Taobao. The
 * text-change event of that rotation is a page refresh, not manual input. */
class SearchHintRefreshTest {
    @Test fun onlyEditorTextChangesCountAsInput() {
        assertTrue(passiveTextRefresh(false,"android.widget.TextView"))
        assertTrue(passiveTextRefresh(false,null))
        assertFalse(passiveTextRefresh(true,"android.widget.EditText"))
        assertFalse(passiveTextRefresh(true,"android.widget.TextView"))
        // Without the source node, decide by the reported class only.
        assertTrue(passiveTextRefresh(null,"android.widget.TextView"))
        assertFalse(passiveTextRefresh(null,"android.widget.EditText"))
        assertFalse(passiveTextRefresh(null,"android.widget.AutoCompleteTextView"))
        assertFalse(passiveTextRefresh(null,null))
        assertFalse(passiveTextRefresh(null,""))
    }

    private fun passive(p:ComparePage,ref:String):Boolean {
        val n=requireNotNull(p.node(ref))
        return passiveTextRefresh(n.optBoolean("editable"),n.optString("className"))
    }

    @Test fun recordedHomeSuggestedWordsAreReadOnlyLabelsOutsideTheBoundEntry() {
        // jd-home-045: entry n98 "搜索栏", rotating word on TextView n100.
        val a=ComparePage(recordedSearchState("jd-home-045"),1)
        assertEquals("n98",requireNotNull(a.find(ReadAction.SEARCH)).getString("ref"))
        assertTrue(passive(a,"n100"))
        // jd-home-chips-091: entry n62, rotating word on TextView n65.
        val b=ComparePage(recordedSearchState("jd-home-chips-091"),1)
        assertEquals("n62",requireNotNull(b.find(ReadAction.SEARCH)).getString("ref"))
        assertTrue(passive(b,"n65"))
        // The word changing does not stop the bound entry from rebinding.
        val entry=requireNotNull(b.find(ReadAction.SEARCH))
        val rotated=ComparePage(recordedSearchState("jd-home-chips-091"),2)
        rotated.node("n65")!!.put("text","华为mate80")
        assertNotNull(rotated.rebind(b,entry,ReadAction.SEARCH,"耳机"))
    }

    @Test fun recordedSearchEditorStillCountsAsInput() {
        val p=ComparePage(recordedSearchState("jd-search-input-079"),1)
        val editor=requireNotNull(p.nodes.firstOrNull { it.optBoolean("editable") })
        assertFalse(passiveTextRefresh(editor.optBoolean("editable"),editor.optString("className")))
    }
}
