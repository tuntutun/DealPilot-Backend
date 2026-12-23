package com.dealpilot.mobile

import org.json.JSONObject
import org.junit.Assert.*
import org.junit.Test

/** The two D001 traces have no saved frames. Reproduce their decision points
 * with archived JD controls, synthetic product geometry and simulated OCR. */
class JdSearchEvidenceTest {
    private fun home(main:Boolean=true,edit:(JSONObject)->Unit={}):ComparePage {
        val state=recordedSearchState("jd-home-045")
        // The real recorded button was a small icon and still takes the native path.
        target(state,"n83").getJSONObject("bounds").put("left",780)
        edit(state)
        return ComparePage(state,1,main)
    }
    private fun target(state:JSONObject,id:String)=state.getJSONArray("targets").objects()
        .single { it.getString("ref")==id }
    private fun add(state:JSONObject,n:JSONObject) {
        val nodes=state.getJSONArray("targets")
        nodes.put(n.put("ref","extra"+nodes.length()))
    }
    private val words=listOf(
        Cell("搜索",Box(1120,345,1200,390)),Cell("苹果折叠屏",Box(175,343,468,393)),
        Cell("￥999",Box(782,2250,903,2290)),Cell("加入购物车",Box(850,2400,1080,2450)),
        Cell("首页",Box(86,2645,170,2695)),Cell("购物车",Box(820,2645,960,2695)),
        Cell("我的",Box(1110,2645,1190,2695)))
    private val clear=CompareMask(Box(0,0,1280,2772),emptyList())
    internal fun locate(p:ComparePage=home(),ocr:List<Cell> = words,mask:CompareMask=clear)=
        JdSearchEvidence.locate(p,ocr,mask)

    @Test fun unknownMayReadButCannotOpenWithoutIndependentEvidence() {
        val unknown=screen(Store.JD,1,node("推荐",50,120))
        assertTrue(JdSearchEvidence.canRead(unknown))
        assertNull(locate(unknown))
        assertFalse(JdSearchEvidence.canRead(screen(Store.TB,1,node("推荐",50,120))))
        assertTrue(JdSearchEvidence.canRead(home(false)))
        assertNull(locate(home(false)))
        val normal=ComparePage(recordedSearchState("jd-home-045"),1,true)
        assertNotNull(JdHomeSearch.entry(normal))
        assertNull(locate(normal))
    }

    @Test fun nativeAnchorFailuresAreDistinguishableWithoutSavingPageText() {
        val failures=listOf(home(false) to "main_window",
            home { target(it,"n104").remove("parentRef") } to "submit_control",
            home { target(it,"n83").getJSONObject("bounds").put("left",470) } to "purchase_geometry")
        for ((page,expected) in failures) {
            val reasons=mutableListOf<String>()
            assertNull(JdSearchEvidence.locate(page,words,clear) { reasons+=it })
            assertEquals(listOf("native_anchor_"+expected),reasons)
        }
    }

    @Test fun purchaseConflictBindsOnlyTheNativeGapAndCropsOnlyTheSearchLabel() {
        val p=home()
        var reason=""
        assertNull(JdHomeSearch.entry(p) { reason=it })
        assertEquals("purchase_bar",reason)
        val b=requireNotNull(locate(p))
        assertEquals(words.first().rect,b.hint)
        assertNull(b.submit)
        assertEquals("搜索",b.label)
        assertTrue(b.region.contains(b.point))
        assertTrue(b.point.x in 469..955)
        assertFalse(words.any { it.rect.overlaps(b.point) })
        for (id in listOf("n101","n102","n103","n104"))
            assertFalse(p.node(id)!!.box().overlaps(b.point))
        assertTrue(SearchVision.matches(home(),b))
        val visual=SearchVisual(byteArrayOf(),true,b)
        assertTrue(visual.matchesJd(home()))
        assertSame(b,visual.claim())
        assertFalse(visual.matchesJd(home()))
        assertNull(visual.claim())
    }

    @Test fun selectedHeaderAndNestedChipsLeaveOnlyTheNarrowGapBeforeTheCamera() {
        val state=recordedSearchState("jd-home-chips-091")
        add(state,node("立即购买",592,1995,438,100,true))
        val p=ComparePage(state,1,true)
        val lines=listOf(Cell("搜索",Box(920,247,995,296)),Cell("小米手机",Box(144,250,410,290)),
            Cell("徕卡影像",Box(435,250,551,290)),Cell("￥599",Box(600,1925,750,1970)),
            Cell("首页",Box(190,2220,270,2260)),Cell("购物车",Box(685,2220,825,2260)),
            Cell("我的",Box(895,2220,980,2260)))
        val b=requireNotNull(locate(p,lines,CompareMask(Box(0,0,1080,2340),emptyList())))
        assertTrue(b.point.x in 560..762)
        assertFalse(b.point.overlaps(p.node("n64")!!.box()))
        assertFalse(b.point.overlaps(p.node("n67")!!.box()))
        assertFalse(b.point.overlaps(p.node("n68")!!.box()))
        target(state,"n55").put("text","首页")
        assertFalse(SearchVision.matches(ComparePage(state,2,true),b))
    }

    @Test fun onlySmallOcrLocalizationJitterIsAllowedBetweenTwoReads() {
        val original=requireNotNull(locate())
        fun shifted(dx:Int)=locate(ocr=listOf(Cell("搜索",Box(1120+dx,345,1200+dx,390)))+words.drop(1))
        assertTrue(JdSearchEvidence.same(original,shifted(5)))
        assertFalse(JdSearchEvidence.same(original,shifted(22)))
        assertFalse(JdSearchEvidence.same(original,null))
        val moved=home { target(it,"n102").getJSONObject("bounds").put("left",920) }
        assertFalse(JdSearchEvidence.same(original,requireNotNull(locate(moved))))
        assertFalse(SearchVision.matches(moved,original))
    }

    @Test fun missingMisplacedOrOccludedEvidenceAndHotWordsAtThePointNeverQualify() {
        for (i in listOf(0,2,4,5,6)) assertNull(locate(ocr=words.filterIndexed { index,_ -> index!=i }))
        assertNull(locate(ocr=words+words.first()))
        assertNull(locate(ocr=listOf(Cell("搜索",Box(32,345,112,390)))+words.drop(1)))
        assertNull(locate(ocr=words+Cell("推荐热词",Box(620,332,933,395))))
        assertNull(locate(ocr=words+Cell("隐私文字",Box(1090,332,1180,395))))
        assertNull(locate(ocr=words+Cell("立即购买",Box(250,2380,570,2460))))
        assertNull(locate(ocr=words+Cell("安全验证",Box(300,1300,800,1400))))
        for (i in listOf(0,1,2,4,5,6)) {
            val layer=CompareLayer(2,1,CoverSource.OTHER,words[i].rect)
            assertNull(locate(mask=clear.copy(layers=listOf(layer))))
        }
    }

    @Test fun fixedActionsOtherTabsDetailsAndRiskScreensNeverAuthorizeATap() {
        val original=requireNotNull(locate())
        val unsafe=listOf(
            home { add(it,node("立即购买",420,2350,330,100,true)) },
            home { target(it,"n83").getJSONObject("bounds").put("bottom",2560) },
            home { target(it,"n83").getJSONObject("bounds").put("left",470) },
            home { add(it,node("商品",50,130)); add(it,node("评价",310,130)) },
            home { target(it,"n105").put("text","首页 未选中") },
            home { target(it,"n107").put("selected",true) },
            home { target(it,"n108").put("selected",true) },
            home { target(it,"n109").put("text","其他") },
            home { target(it,"n104").remove("parentRef") },
            home { target(it,"n98").put("enabled",false); target(it,"n99").put("enabled",false) },
            home { add(it,node("",0,500,1000,650).put("className","android.app.Dialog")) },
            home { it.put("truncated",true) },home(false)
        )+listOf("店内搜索","立即登录","订单详情","安全验证","广告","正在直播","操作频繁")
            .map { label -> home { add(it,node(label,20,420)) } }
        for ((i,p) in unsafe.withIndex()) {
            assertNull(i.toString(),locate(p))
            assertFalse(i.toString(),SearchVision.matches(p,original))
        }
        assertFalse(SearchVision.matches(home { it.put("windowId",999) },original))
    }
}
