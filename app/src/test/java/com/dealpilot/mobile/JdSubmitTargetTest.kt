package com.dealpilot.mobile

import org.json.JSONObject
import org.junit.Assert.*
import org.junit.Test

/** Only recognises a candidate and checks a second snapshot. No dispatch is simulated. */
class JdSubmitTargetTest {
    private val term="小米手环"
    private fun data(name:String)=JSONObject(requireNotNull(javaClass.getResourceAsStream("/$name.json"))
        .bufferedReader().use { it.readText() })

    private fun recorded(value:String=term)=recordedSearchState("jd-search-input-idle-091").also {
        target(it,"n2").put("text",value).put("value",value)
    }

    private fun target(s:JSONObject,ref:String)=s.getJSONArray("targets").objects().single { it.optString("ref")==ref }
    private fun submit(s:JSONObject)=SearchInputGuard.submitTarget(s)
    private fun stable(a:JSONObject,b:JSONObject,n:JSONObject?)=
        SearchInputGuard.stable(a,b,n,"SUBMIT_SEARCH",compare=true)

    @Test fun recordedIdleEditorCanReceiveTextButCannotSubmitAnEmptyFieldOrHint() {
        val idle=recorded("")
        assertNull(submit(idle))
        assertTrue(SearchInputGuard.stable(idle,recorded(""),target(idle,"n2"),"TYPE_SEARCH",compare=true))
        val hint=recorded()
        target(hint,"n2").put("hintShown",true)
        assertNull(submit(hint))
        assertFalse(stable(hint,hint,target(hint,"n6")))
    }

    @Test fun recorded091VisibleLabelBindsOnlyAfterAnUnchangedReadBack() {
        val old=recorded()
        val current=recorded()
        val label=target(old,"n6")
        assertFalse(label.getBoolean("clickable"))
        assertSame(label,submit(old))
        assertTrue(stable(old,current,label))
        assertFalse(stable(old,current,target(old,"n5")))
        assertFalse(stable(old,recorded("其他商品"),label))
        assertFalse(SearchInputGuard.stable(old,current,label,"SUBMIT_SEARCH"))
        target(current,"n6").put("clickable",true)
        assertFalse(stable(old,current,label))
    }

    @Test fun parentStaysPreferredAndDisabledParentCannotBeBypassed() {
        val fixture=data("jd-search-parent-native-096")
        val old=fixture.getJSONObject("before")
        val fresh=fixture.getJSONObject("after")
        assertSame(target(old,"n5"),submit(old))
        assertTrue(stable(old,fresh,submit(old)))
        assertFalse(stable(old,fresh,target(old,"n6")))
        target(fresh,"n5").put("enabled",false)
        assertNull(submit(fresh))
        assertFalse(stable(old,fresh,submit(old)))
        target(fresh,"n5").put("enabled",true).put("clickable",false)
        assertSame(target(fresh,"n6"),submit(fresh))
        assertFalse(stable(old,fresh,submit(old)))
    }

    @Test fun ambiguousCoveredDisabledOrNonGlobalLabelsNeverSupplyATap() {
        val old=recorded()
        fun reject(change:(JSONObject)->Unit) {
            val page=recorded()
            change(page)
            assertNull(submit(page))
            assertFalse(stable(old,page,submit(old)))
        }
        reject { it.put("packageName",Store.TB.pkg) }
        reject { it.put("packageName",Store.TM.pkg) }
        reject { it.put("searchScope","UNKNOWN") }
        reject { it.put("search_scope","SHOP") }
        reject { it.put("truncated",true) }
        reject { target(it,"n1").put("text","关闭") }
        reject { target(it,"n3").put("text","搜本店") }
        reject { target(it,"n3").put("editable",true) }
        reject { target(it,"n6").put("enabled",false) }
        reject { target(it,"n6").put("checked",false) }
        reject { target(it,"n6").put("text","搜索并购买") }
        reject { target(it,"n6").put("parentRef","n6") }
        reject { target(it,"n6").getJSONObject("bounds").put("left",20) }
        reject { target(it,"n5").put("text","搜索") }
        reject { target(it,"n8").put("resourceId","dialog") }
        reject { it.getJSONArray("targets").put(node("立即领取",942,255,120,900,true).put("ref","cover")) }
    }

    @Test fun aClickableControlIsStillLocatedWithoutABackKeyButDoesNotPassTheDispatchGuard() {
        val frame=screen(Store.JD,1,node("搜索",800,105,120,60,true),
            node(term,100,105,650,60).put("editable",true).put("value",term)).state
        assertSame(target(frame,"n0"),submit(frame))
        assertFalse(stable(frame,frame,submit(frame)))
    }
}
