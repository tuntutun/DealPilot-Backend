package com.dealpilot.mobile

import org.json.JSONObject
import org.junit.Assert.*
import org.junit.Test

/** Guard replay only; actual navigation remains subject to fresh native binding. */
class SearchHome070Test {
    private fun state()=javaClass.classLoader!!.getResourceAsStream("jd-cart-search-home-070.json")!!
        .bufferedReader().use { JSONObject(it.readText()).getJSONObject("state") }
    private fun node(s:JSONObject,id:String):JSONObject=s.getJSONArray("targets").let { a ->
        (0 until a.length()).map { a.getJSONObject(it) }.single { it.getString("ref")==id }
    }
    private fun permits(s:JSONObject,target:JSONObject?,bound:Boolean=true)=GuidedSurface.permits(
        "tap","RETURN_SEARCH_HOME",s,s,"com.dealpilot.mobile",true,
        boundNavigationTarget=bound,searchControl=target)

    @Test fun onlyBoundHomeTabIsPermittedOnRecordedCart() {
        val s=state();assertTrue(GuidedSurface.isCart(s))
        assertTrue(permits(s,node(s,"n83")))
        for(id in listOf("n17","n81","n86","n87"))assertFalse(permits(s,node(s,id)))
        assertFalse(permits(s,null));assertFalse(permits(s,node(s,"n83"),false))
    }
    @Test fun movedDisabledAmbiguousAndForeignHomeControlsReject() {
        val expected=node(state(),"n83")
        val moved=state();node(moved,"n83").getJSONObject("bounds").put("top",500)
        assertFalse(permits(moved,expected))
        val disabled=state();node(disabled,"n83").put("enabled",false)
        assertFalse(permits(disabled,node(disabled,"n83")))
        val duplicate=state();duplicate.getJSONArray("targets").put(JSONObject(expected.toString()).put("ref","duplicate"))
        assertFalse(permits(duplicate,expected))
        val foreign=state().put("packageName","com.taobao.taobao")
        assertFalse(permits(foreign,node(foreign,"n83")))
    }
    @Test fun protectedOrOfferPanelCannotBeEscapedThroughCartHome() {
        val protected=state().put("protectedShop",true)
        assertFalse(permits(protected,node(protected,"n83")))
        val changed=state();node(changed,"n87").put("text","领取奖励")
        assertFalse(permits(changed,node(changed,"n83")))
        val panel=state();node(panel,"n0").put("text","优惠明细");node(panel,"n4").put("text","关闭")
        assertFalse(permits(panel,node(panel,"n83")))
    }
    @Test fun selectionChangeRequiresAnotherObservation() {
        val expected=state();val current=state()
        node(current,"n78").put("checked",true)
        assertFalse(GuidedSurface.permits("tap","RETURN_SEARCH_HOME",current,expected,
            "com.dealpilot.mobile",true,boundNavigationTarget=true,searchControl=node(expected,"n83")))
    }
}
