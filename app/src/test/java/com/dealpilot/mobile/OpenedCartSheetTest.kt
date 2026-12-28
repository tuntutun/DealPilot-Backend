package com.dealpilot.mobile

import org.junit.Assert.*
import org.junit.Test

/** 2026-12-28 runs 2a6dca4f / 9489a1b0 on Mi 10 (0.6.36): the Taobao cart spec arrow
 * opened TBXSkuActivity in a new window with no accessibility text. The lines below
 * follow that screen (1080x2340). Its heading "产品颜色（8）" was not in the heading
 * list, so the read timed out with "还没看到淘宝已选规格面板". */
class OpenedCartSheetTest {
    private val w=1080
    private val h=2340
    private fun sheet(heading:String="产品颜色（8）",footer:String?="确认")=listOfNotNull(
        Cell("235人说\"使用体验好\"",Box(110,245,470,295)),
        Cell("店铺优惠后¥484",Box(305,420,630,475)),
        Cell("优惠前¥599",Box(670,425,890,470)),
        Cell(heading,Box(48,705,315,752)),
        Cell("推荐 升级耐高温材质，能直接用沸水烫洗水路，...",Box(92,825,960,870)),
        Cell("【耐高温版】智能饮水机MAX2",Box(165,935,668,985)),
        Cell("¥484",Box(690,945,768,985)),
        Cell("【秋冬暖饮必备套装】智能饮水机...",Box(160,1080,736,1125)),
        Cell("【特制不粘涂层】智能饮水机MAX",Box(160,1200,718,1245)),
        Cell("饮水机MAX2+滤芯一盒",Box(150,1445,538,1490)),
        footer?.let { Cell(it,Box(495,2170,585,2225)) })

    @Test fun recordedSheetIsMissedByTheHeadingListButBoundAfterTheReaderOpensIt() {
        assertNull(CartSku.panel(sheet(),w,h))
        val box=requireNotNull(CartSku.openedSheet(sheet(),w,h))
        assertEquals(Box(w/32,h/10,w-w/32,h*96/100),box)
        // CompareImages.crop limits: an ordinary crop may not exceed 68% of the screen
        // (run 96caf283 stopped with "请让商品完整显示后继续"); a picker crop may use 88%.
        assertTrue(box.height>h*68/100)
        assertTrue(box.height<=h*88/100 && box.top>=h*23/1000 && box.bottom<=h*965/1000)
        for (line in sheet().filter { it.rect.top>=h/10 && it.rect.bottom<=h*96/100 })
            assertTrue(line.text,box.contains(line.rect))
    }

    @Test fun headingAndButtonWordingNoLongerMatter() {
        for (heading in listOf("产品颜色（8）","主机颜色","请选择套餐","Colour","款式"))
            for (footer in listOf("确认","选好了","OK",null))
                assertNotNull("$heading/$footer",CartSku.openedSheet(sheet(heading,footer),w,h))
    }

    @Test fun aVisibleCartOrAnEmptyWindowIsNeverASheet() {
        assertNull(CartSku.openedSheet(sheet()+Cell("结算(1)",Box(700,2160,1055,2270)),w,h))
        assertNull(CartSku.openedSheet(sheet()+Cell("合计: ¥484",Box(485,2170,675,2225)),w,h))
        assertNull(CartSku.openedSheet(emptyList(),w,h))
        assertNull(CartSku.openedSheet(listOf(Cell("加载中",Box(400,1100,680,1160))),w,h))
        // Status bar and the dimmed cart header above the sheet do not count as content.
        assertNull(CartSku.openedSheet(listOf(Cell("2:35",Box(198,40,272,85)),
            Cell("购物车(8)",Box(95,125,305,180)),Cell("加载中",Box(400,1100,680,1160))),w,h))
        assertNull(CartSku.openedSheet(sheet(),0,h))
    }
}
