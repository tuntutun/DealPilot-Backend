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

    @Test fun recoveryImagesIncludeConflictingSuffixesButExcludeHistoryAndSensitiveText() {
        val editor=screen(Store.JD,1,node("",105,108,580,72).put("editable",true),
            node("搜索",740,110,159,62,true),node("搜索历史",180,305))
        val field=editor.searchField!!.box()
        val areas=SearchHeader.areas(editor,false,emptyList(),clear)
        assertTrue(field in areas)
        assertFalse(areas.any { it.bottom>200 })
        assertTrue(SearchHeader.areas(editor,false,listOf(Cell("电话",field)),clear).isEmpty())
        assertTrue(SearchHeader.areas(editor,false,emptyList(),CompareMask(clear.pane,
            listOf(CompareLayer(1,1,CoverSource.OTHER,field)))).isEmpty())
        val result=screen(Store.TB,2,node("综合",40,275),node("无搜索结果",120,450))
        val term=Cell("X201",Box(145,125,296,180))
        val row=Cell("X201",Box(125,510,336,600))
        val suffix=Cell("Pro",Box(325,125,383,180))
        val line=SearchHeader.areas(result,true,listOf(term,suffix,row),clear).single()
        assertTrue(line.contains(term.rect) && line.contains(suffix.rect))
        assertFalse(line.overlaps(row.rect))
        val fallback=SearchHeader.areas(result,true,listOf(row),clear).single()
        assertFalse(fallback.overlaps(row.rect))
        assertTrue(SearchHeader.areas(result,true,listOf(Cell("电话",term.rect)),clear).isEmpty())
    }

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

    @Test fun unusableTaobaoNodeStillAllowsAnIndependentlyBoundVisualField() {
        fun page(frame:Long,vararg extra:JSONObject):ComparePage {
            val p=home(Store.TB,7,true,node("搜索栏",112,150,260,100,true),
                node("搜索",773,150,165,100,true),*extra)
            return ComparePage(p.state,frame)
        }
        val p=page(1)
        assertNull(p.find(ReadAction.SEARCH))
        assertTrue(SearchVision.available(Store.TB,p))
        val field=requireNotNull(scan(p))
        assertTrue(field.canOpen)
        assertTrue(hint.rect.contains(field.point))
        val r=TaobaoHomeRefresh().apply { begin(0); observe(p) }
        assertTrue(r.defer(7,0,22,300,320,input=false,offset=true))
        assertFalse(r.visualReady(p,page(2),field,410))
        assertTrue(r.visualReady(p,page(2),field,720))
        for (other in listOf("拍照","直播","搜索本店","搜索框","登录验证")) {
            val changed=page(3,node(other,128,150,256,105,true))
            assertNull(scan(changed))
            assertFalse(r.visualReady(p,changed,field,720))
        }
        assertNull(scan(page(4),listOf(submit)))
        assertNull(scan(page(5),listOf(hint.copy(rect=Box(350,180,530,220)),submit)))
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
