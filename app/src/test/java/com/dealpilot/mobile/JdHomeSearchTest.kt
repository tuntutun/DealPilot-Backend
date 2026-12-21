package com.dealpilot.mobile

import org.json.JSONObject
import org.junit.Assert.*
import org.junit.Test

class JdHomeSearchTest {
    private fun chips()=ComparePage(recordedSearchState("jd-home-chips-091"),1)

    @Test fun homeFeedAddIconDoesNotOverrideSearchBar() {
        val p=ComparePage(recordedSearchState("jd-home-045"),1)
        assertEquals("加入购物车",p.label(p.node("n83")!!))
        assertTrue(p.jdSearchHome)
        assertFalse(p.detail)
        assertNull(p.find(ReadAction.HOME))
        val entry=requireNotNull(p.find(ReadAction.SEARCH))
        assertEquals("n98",entry.getString("ref"))
        assertEquals(560 to 368,p.jdEntryPoint(entry))
        assertNull(p.jdEntryPoint(p.node("n102")!!))
        val other=ComparePage(recordedSearchState("jd-home-045"),2)
        other.node("n100")!!.put("text","新款手机 搜索栏")
        assertSame(other.node("n98"),other.rebind(p,entry,ReadAction.SEARCH,"耳机"))
    }

    @Test fun tapOnlyBetweenLastHotWordAndCameraOnRecordedHome() {
        val before=chips()
        val entry=requireNotNull(before.find(ReadAction.SEARCH))
        assertEquals("n62",entry.getString("ref"))
        assertEquals(661 to 270,before.jdEntryPoint(entry))
        val crowded=chips()
        crowded.node("n64")!!.getJSONObject("bounds").put("right",750)
        assertNull(crowded.jdEntryPoint(crowded.node("n62")!!))
        assertNull(crowded.rebind(before,entry,ReadAction.SEARCH,"耳机"))
    }

    @Test fun aRestoredCartCanUseOnlyTheBottomHomeTab() {
        fun cart()=ComparePage(recordedSearchState("jd-cart-search-home-070"),1)
        val p=cart()
        assertFalse(p.jdSearchHome)
        assertNull(p.find(ReadAction.SEARCH))
        val home=requireNotNull(p.find(ReadAction.HOME))
        assertEquals("n83",home.getString("ref"))
        assertNotNull(cart().rebind(p,home,ReadAction.HOME,"耳机"))
        val changed=cart()
        changed.node("n87")!!.put("text","领券")
        assertNull(changed.find(ReadAction.HOME))
        assertNull(changed.rebind(p,home,ReadAction.HOME,"耳机"))
    }

    private fun synthetic(dynamic:Boolean, vararg extra:JSONObject): ComparePage {
        val bar=node("",40,110,920,100,true)
        if (dynamic) bar.put("className","com.jingdong.app.mall.home.floor.view.view.title.SearchBoxDynamic")
        val button=node(if(dynamic) "拍照购" else "搜索 按钮",760,120,170,75,true).put("parentRef","n0")
        return screen(Store.JD,1,bar,button,node("热词",75,130,430,60,true).put("parentRef","n0"),
            node("购物车11",600,1840,180,90,true),node("我的京东",810,1840,180,90,true),*extra)
    }

    @Test fun recoveredWrapperNeedsASearchLabelAndCannotUseACameraAlone() {
        fun recovered(label:String):ComparePage {
            val p=synthetic(false,node("首页",12,1840,165,90,true).put("selected",true))
            p.node("n1")!!.put("text",label).getJSONObject("bounds").put("left",80).put("right",465)
            val raw=ComparePage(p.state,p.frame,true)
            assertNull(raw.find(ReadAction.SEARCH))
            return JdHomeSearch.afterMain(raw,1)
        }
        val p=recovered("搜索框")
        assertNotNull(p.jdEntryPoint(requireNotNull(p.find(ReadAction.SEARCH))))
        assertNull(recovered("拍照购").find(ReadAction.SEARCH))
    }

    @Test fun confirmedHomeNeverGrantsAStaleOrAmbiguousTap() {
        fun home(vararg extra:JSONObject, selected:Boolean=true):ComparePage {
            val p=synthetic(true,node("首页",12,1840,165,90,true).put("selected",selected),
                node("立即购买",800,1520,145,65,true),*extra)
            return ComparePage(p.state,p.frame,true)
        }
        assertNull(home().find(ReadAction.SEARCH))
        val ok=JdHomeSearch.afterMain(home(),1)
        val bar=requireNotNull(ok.find(ReadAction.SEARCH))
        assertNotNull(ok.jdEntryPoint(bar))
        assertFalse(JdHomeSearch.afterMain(home(),2).confirmedHome)
        assertFalse(JdHomeSearch.afterMain(home(selected=false),1).confirmedHome)
        for (bad in listOf(node("加入购物车",350,1520,335,65,true),
            node("立即购买",640,1810,280,85,true),node("搜索栏",40,260,900,90,true),
            node("搜本店",60,235),node("安全验证",60,530))) {
            val fresh=JdHomeSearch.afterMain(home(bad),1)
            assertNull(fresh.rebind(ok,bar,ReadAction.SEARCH,"耳机"))
        }
    }

    @Test fun dynamicWidgetAndSearchButtonAncestorBothBindToTheBar() {
        for (dynamic in listOf(true,false)) {
            val p=synthetic(dynamic)
            val entry=requireNotNull(p.find(ReadAction.SEARCH))
            assertEquals("n0",entry.getString("ref"))
            assertEquals(632 to 160,p.jdEntryPoint(entry))
            assertNotNull(synthetic(dynamic).rebind(p,entry,ReadAction.SEARCH,"耳机"))
        }
    }

    @Test fun rejectLocalSearchDetailCartOverlaysDuplicateBarsAndUnboundButtons() {
        for (extra in listOf(
                node("搜本店",60,235),node("小时达搜索",60,235),node("安全验证",60,530),
                node("加入购物车",200,1700,600,120,true),node("立即购买",600,1770,320,100,true),
                node("购物车(3)",100,45),node("搜索栏",40,260,900,90,true),
                node("",30,45).put("editable",true),node("关闭",810,810,80,80,true))) {
            val page=synthetic(true,extra)
            assertFalse(extra.toString(),page.jdSearchHome)
            assertNull(page.find(ReadAction.SEARCH))
        }
        val detached=synthetic(false)
        detached.node("n1")!!.remove("parentRef")
        assertNull(detached.find(ReadAction.SEARCH))
        val noTabs=synthetic(true)
        noTabs.node("n4")!!.put("text","其他")
        assertNull(noTabs.find(ReadAction.SEARCH))
    }
}
