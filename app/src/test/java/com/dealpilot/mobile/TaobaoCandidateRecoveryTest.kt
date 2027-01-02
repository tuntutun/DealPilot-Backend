package com.dealpilot.mobile

import org.junit.Assert.*
import org.junit.Test

class TaobaoCandidateRecoveryTest {
    // D001 e190a8b31. Only the shortcut bounds and event timing were recorded.
    // Exercise both possible list callbacks against a synthetic wide card.
    @Test fun backwardCallbackIsBoundToOneRecentScrollInTheSameWindow() {
        val list=Box(0,300,1280,2700)
        val moved=list.copy(top=580)
        fun accepts(box:Box?,window:Int=10343,dy:Int=-1280,dx:Int=0,at:Long=1229,
                    touched:Boolean=false,tracked:Boolean=true):Boolean {
            val e=ExpectedEvent(Store.TB,4096,1800,list,window=10343,
                scroll=CompareScroll(1000,false),taobaoResults=tracked)
            return e.accepts(Store.TB.pkg,4096,at,box,"",window,at,at,dx,dy,touched)
        }
        assertTrue(accepts(moved))
        assertTrue(accepts(null))
        assertFalse(accepts(moved,tracked=false))
        assertFalse(accepts(moved,window=10344))
        assertFalse(accepts(moved,dy=1280))
        assertFalse(accepts(moved,dx=10))
        assertFalse(accepts(moved,at=1801))
        assertFalse(accepts(moved,touched=true))
        assertFalse(accepts(Box(0,600,350,1800)))
    }

    @Test fun returnScrollRebindsTheResultsContainerOnlyForTheOriginalSearch() {
        val query="测试床垫"
        fun page(q:String,top:Int,window:Int=1):ComparePage {
            val page=screen(Store.TB,1,node("搜索栏内容 $q",50,70,540),node("综合",10,160),
                node("",0,top,1000,1900-top).put("verticalScroll",true).put("scrollBackward",true))
            return ComparePage(page.state.put("windowId",window),top.toLong())
        }
        val old=page(query,240)
        val op=ReadAction.BACKWARD
        val container=requireNotNull(old.find(op))
        val live=page(query,360)
        assertSame(requireNotNull(live.find(op)),live.rebind(old,container,op,query))
        assertNull(page("其他商品",360).rebind(old,container,op,query))
        assertNull(page(query,360,2).rebind(old,container,op,query))
        assertNull(live.rebind(old,container,op,"其他商品"))
    }

    @Test fun onlyASmallRightSystemShortcutMayClipAWideTaobaoCard() {
        val display=Box(0,0,1280,2772)
        val card=Box(27,580,1252,1035)
        val bubble=CompareLayer(10240,3,CoverSource.SYSTEM,Box(1123,647,1280,804))
        val mask=CompareMask(display,listOf(bubble))
        mask.requireResultCard(Store.TB,card,"候选商品")
        mask.requireResultCard(Store.TB,card,"候选商品卡")
        mask.requireVisible(Box(card.x,card.y,card.x+1,card.y+1),"实际点击点")
        fun blocked(check:()->Unit) {
            try { check(); fail("must remain obstructed") } catch (_:CompareObstruction) {}
        }
        blocked { mask.requireVisible(Box(1170,700,1171,701),"实际点击点") }
        blocked { mask.requireVisible(card,"规格选项") }
        blocked { mask.requireResultCard(Store.TM,card,"其他应用") }
        blocked { mask.requireResultCard(Store.TB,card.copy(left=680),"窄卡") }
        blocked { mask.copy(layers=listOf(bubble,bubble.copy(id=2))).requireResultCard(Store.TB,card,"多个窗口") }
        for (layer in listOf(bubble.copy(source=CoverSource.OTHER),bubble.copy(source=CoverSource.OWN),
            bubble.copy(source=CoverSource.KEYBOARD),bubble.copy(type=1),
            bubble.copy(box=Box(0,620,157,777)),bubble.copy(box=Box(620,700,735,820)),
            bubble.copy(box=Box(1070,620,1280,965)))) {
            blocked { CompareMask(display,listOf(layer)).requireResultCard(Store.TB,card,"候选商品卡") }
        }
    }

    @Test fun thePhysicalPointStillAvoidsPriceAndPurchaseControls() {
        fun point(text:String,top:Int=400,click:Boolean=false):Box? {
            val p=screen(Store.TB,1,node("",20,320,900,480,true),
                node(text,380,top,260,250,click).put("parentRef","n0"))
            val card=p.nodes.first()
            return p.tapPoint(card,ReadAction.DETAIL,card.box())
        }
        assertEquals(Box(470,480,471,481),point("￥599",540))
        assertNull(point("￥599"))
        assertNull(point("＋"))
        assertNull(point("加购",click=true))
        assertNull(point("立即购买"))
        assertNotNull(point("测试床垫 599元 51人付款"))
    }
}
