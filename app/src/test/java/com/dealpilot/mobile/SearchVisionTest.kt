package com.dealpilot.mobile

import org.json.JSONObject
import org.junit.Assert.*
import org.junit.Test

class SearchVisionTest {
    private val hint=Cell("搜索商品",Box(148,180,328,220))
    private val submit=Cell("搜索",Box(805,181,901,221))
    private val prompt=listOf(hint,submit)
    private val clear=CompareMask(Box(0,0,1000,2000),emptyList())

    private fun home(site:Store=Store.JD,window:Int=7,selected:Boolean=true,vararg extra:JSONObject):ComparePage {
        val screen=screen(site,1L,
            node("首页",12,1820,165,90,true).put("selected",selected),
            node("购物车",570,1820,180,90,true),node("我的",802,1820,180,90,true),*extra)
        return ComparePage(screen.state.put("windowId",window),1L,site==Store.JD)
    }

    private fun scan(p:ComparePage=home(),words:List<Cell> = prompt,mask:CompareMask=clear,
                     pixel:(Int,Int)->Int={ _,_ -> -1 })=
        SearchVision.locate(Store.entries.single { it.pkg==p.pkg },p,words,mask,pixel)

    @Test fun onlyThePlaceholderCanBeTappedAndTheBindingIsSingleUse() {
        for (site in Store.entries) {
            val p=home(site)
            assertNull(p.find(ReadAction.SEARCH))
            val bound=requireNotNull(scan(p))
            assertTrue(bound.canOpen)
            assertTrue(hint.rect.contains(bound.point))
            assertFalse(submit.rect.contains(bound.point))
            assertEquals(1,bound.point.width)
            assertEquals(1,bound.point.height)
            assertEquals(bound,scan(home(site)))
            assertTrue(SearchVision.matches(home(site),bound))
            val visual=SearchVisual(byteArrayOf(1),true,bound)
            assertSame(bound,visual.claim())
            assertNull(visual.claim())
            assertNull(SearchVisual(byteArrayOf(1),true).claim())
        }
    }

    @Test fun singleLabelNeedsContrastingFieldEdgesAndAPlainLane() {
        val textOnly=requireNotNull(scan(words=listOf(hint)))
        assertFalse(textOnly.canOpen)
        assertNull(SearchVisual(byteArrayOf(1),true,textOnly).claim())
        val field=scan(words=listOf(hint)) { _,y -> if (y in 156..244) -1 else 0xff220000.toInt() }
        assertTrue(requireNotNull(field).canOpen)
        assertFalse(requireNotNull(scan { x,_ -> if (x in 475..576) 0 else -1 }).canOpen)
    }

    @Test fun aButtonAloneHotwordOrOverlappingLabelIsNeverOffered() {
        for (labels in listOf(listOf(submit),listOf(hint.copy(text="热销耳机"),submit),
            listOf(hint.copy(text="搜索淘宝商品"),submit),prompt+hint,
            prompt+Cell("搜索本店",Box(50,90,290,130)),prompt+Cell("验证码",Box(50,300,290,330)))) {
            assertNull(scan(words=labels))
        }
        for (text in listOf("直播","拍照购","广告","13800001111","搜索","领券")) {
            val extra=Box(450,180,610,225)
            assertNull(scan(words=prompt+Cell(text,extra)))
            assertNull(scan(home(Store.JD,7,true,node(text,450,180,160,45,true))))
        }
    }

    @Test fun changeOfHomeControlMaskWindowOrCaptionInvalidatesTheVisualTool() {
        val bound=requireNotNull(scan())
        for (page in listOf(home(window=8),home(selected=false),home(Store.TB),
            home(Store.JD,7,true,node("加入购物车",500,1700,340,100,true)),
            home(Store.JD,7,true,node("安全验证",100,900)),
            home(Store.JD,7,true,node("",90,156,808,82,true)),
            home(Store.JD,7,true,node("搜索栏",90,156,808,82,true)),
            sampleCart(Store.JD,1))) assertFalse(SearchVision.matches(page,bound))
        val obstruction=CompareLayer(23,4,CoverSource.OTHER,Box(50,150,216,265))
        assertNull(scan(mask=clear.copy(layers=listOf(obstruction))))
        assertNotEquals(bound,scan(words=listOf(hint.copy(text="全站搜索"),submit)))
        assertNotEquals(bound,scan(words=listOf(hint.copy(rect=Box(144,180,324,220)),submit)))
    }
}
