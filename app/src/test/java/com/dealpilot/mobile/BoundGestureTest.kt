package com.dealpilot.mobile

import org.junit.Assert.*
import org.junit.Test

class BoundGestureTest {
    @Test fun bothDirectionsUseTouchesForEveryButtonIncludingClickableOnes() {
        for (site in Store.entries) {
            val page=screen(site,1,node("选项",120,700,300,80,true))
            val button=page.nodes.single()
            val nonTaps=setOf(ReadAction.TYPE,ReadAction.IME,ReadAction.FORWARD,ReadAction.BACKWARD)
            for (op in ReadAction.entries) {
                // JD requires its actual gap. Recorded home pages are in ObservedSearchReplayTest.
                if (site==Store.JD && op==ReadAction.SEARCH) {
                    assertNull(page.actionHit(op,button))
                    continue
                }
                val hit=requireNotNull(page.actionHit(op,button))
                assertEquals("$site $op",op !in nonTaps,hit.gesture)
                val tap=page.tapPoint(button,op,hit.area)
                if (op in nonTaps) assertNull(tap)
                else assertEquals("$site $op",Box(270,740,271,741),tap)
            }
        }
    }

    @Test fun cardUsesAnUnobstructedInteriorPointAndNeverTapsTheChildCartButton() {
        for (site in Store.entries) {
            fun point(childTop:Int):Box? {
                val page=screen(site,1,node("",32,680,595,1048,true),
                    node("加购物车",32,childTop,595,1728-childTop,true).put("parentRef","n0"))
                val parent=page.nodes.first()
                return page.tapPoint(parent,ReadAction.DETAIL,parent.box())
            }
            assertEquals(Box(329,1029,330,1030),point(1179))
            assertNull(point(681))
        }
    }

    @Test fun sameBoundsHomeSearchAliasDoesNotHideANestedDifferentAction() {
        fun home(child:String)=screen(Store.TB,1,
            node("搜索栏",70,80,690,84,true).put("resourceId","outer"),
            node(child,70,80,690,84,true).put("parentRef","n0").put("resourceId","inner"),
            node("首页",20,1820,155,95,true).put("selected",true),
            node("购物车",575,1820,155,95,true),node("我的",810,1820,155,95,true))
        val p=home("搜索框")
        val entry=requireNotNull(p.find(ReadAction.SEARCH))
        assertNotNull(p.tapPoint(entry,ReadAction.SEARCH,entry.box()))
        val other=home("立即购买")
        assertNull(other.tapPoint(other.nodes.first(),ReadAction.SEARCH,entry.box()))
    }

    @Test fun actionableCommerceParentCannotTakeOverTap() {
        val button=node("查看",280,600,400,140,true).put("parentRef","n0")
        val page=screen(Store.JD,1,node("立即购买",240,580,520,220,true),button)
        assertNull(page.tapPoint(button,ReadAction.DETAIL,button.box()))
    }

    @Test fun buttonCaptionMayBeNestedButAnotherControlOrAnOffscreenPointMustStopTheTap() {
        for (site in Store.entries) {
            val add=node("",200,1700,460,140,true)
            val caption=node("加入购物车",250,1740,360,60).put("parentRef","n0")
            val page=screen(site,1,add,caption)
            assertEquals(Box(430,1770,431,1771),page.tapPoint(add,ReadAction.PANEL,add.box()))
            assertNull(page.tapPoint(add,ReadAction.PANEL,Box(720,1700,820,1790)))
            val covered=screen(site,2,add,caption,node("立即购买",410,1720,300,110,true))
            assertNull(covered.tapPoint(add,ReadAction.PANEL,add.box()))
            val outside=node("规格",50,2100,230,70,true)
            assertNull(screen(site,3,outside).tapPoint(outside,ReadAction.OPTION,outside.box()))
        }
    }
}
