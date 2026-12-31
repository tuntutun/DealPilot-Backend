package com.dealpilot.mobile

import org.junit.Assert.*
import org.junit.Test

/** Synthetic geometry only. No screenshots, store details or original item IDs. */
class VisualPickerBoundsTest {
    private fun read(p:ComparePage,rows:List<Cell>)=
        VisualPicker.frame(p,rows,byteArrayOf(1),true) { _,_->0 }

    @Test fun visibleSizesReachTheListEdgeAndStockBadgesDoNotDisableTheWholeSheet() {
        // 1280 x 2772. First row ends at 2416; the next row is clipped
        // at 2498. The fixed add caption starts at 2578.
        val state=screen(Store.JD,1,node("",0,993,1280,1505).put("verticalScroll",true)
            .put("scrollForward",true)).state.put("width",1280).put("height",2772)
        val page=ComparePage(state,1)
        val sizes=listOf("38.5","39","40","40.5","41","42")
        val centres=listOf(138,316,479,657,834,999)
        val rows=listOf(
            Cell("编号：12345678",Box(470,687,911,725)),Cell("数量 1",Box(540,805,650,855)),
            Cell("更多系列",Box(57,1092,230,1134)),Cell("款式甲",Box(57,1240,243,1290),selected=true),
            Cell("颜色(1)",Box(57,1539,237,1579)),Cell("AB1234-405",Box(105,2033,380,2070),selected=true),
            Cell("尺码",Box(57,2248,147,2291)),Cell("加入购物车",Box(522,2578,757,2623)))+
            centres.take(4).map { Cell("无货",Box(it,2321,it+82,2363)) }+
            centres.mapIndexed { i,x -> Cell(sizes[i],Box(x-38,2381,x+38,2416),selected=i==5) }
        val badges=centres.drop(1).map { Cell("无货",Box(it,2465,it+82,2498)) }
        val clipped=Cell("42.5",Box(86,2488,187,2520))
        val first=read(page,rows+badges+clipped)
        val fresh=read(page,rows)
        assertTrue(first.panel)
        assertFalse(first.unavailable)
        assertTrue(first.viewport.canContinue(true))
        assertEquals(sizes,first.jd?.sizes)
        assertEquals("42",first.jd?.selectedSize)
        assertTrue(first.options.none { it.label=="无货" || it.label=="42.5" })
        assertTrue(first.sameProductAndCount(fresh))
        assertNotNull(VisualPicker.rebound(first,fresh,"41"))
        val progress=JdPickerProgress()
        progress.rememberFirst(first)
        assertTrue(progress.atStart(fresh))
    }

    @Test fun ocrFooterExtendsTheSafeRegionOnlyWithVisibleEvidence() {
        for (site in listOf(Store.JD,Store.TB,Store.TM)) {
            val page=screen(site,1)
            val rows=listOf(Cell("套餐",Box(50,1370,150,1420)),Cell("标准版",Box(90,1745,350,1788)),
                Cell("隐藏项",Box(100,1825,350,1865)))
            val add=Cell("加入购物车",Box(350,1860,630,1910))
            val visible=read(page,rows+add)
            assertEquals(listOf("标准版"),visible.options.map { it.label })
            assertTrue(visible.viewport.area.bottom<add.rect.top)
            assertTrue(read(page,rows).options.isEmpty())
            val confirm=read(page,rows+add.copy(text="确定"))
            assertEquals(listOf("标准版"),confirm.options.map { it.label })
            assertNull(confirm.footer)
        }
    }

    @Test fun visibleTextCannotOverrideNativeButtonBoundsOrDisabledControls() {
        for (site in listOf(Store.JD,Store.TB)) {
            val rows=listOf(Cell("容量",Box(50,1020,230,1070)),Cell("2L",Box(90,1290,170,1340)),
                Cell("3L",Box(90,1470,170,1520)),Cell("4L",Box(90,1630,170,1680)),
                Cell("5L",Box(90,1700,170,1740)),Cell("加入购物车",Box(355,1770,645,1820)))
            val page=screen(site,1,node("3L",75,1450,120,100,true).put("enabled",false),
                node("加入购物车",25,1650,950,240,true))
            val frame=read(page,rows)
            assertEquals(1650,frame.viewport.area.bottom)
            assertEquals(listOf("2L"),frame.options.map { it.label })
            val disabled=screen(site,2,node("加入购物车",25,1650,950,240,true).put("enabled",false))
            assertNull(read(disabled,rows).footer)
        }
    }

    @Test fun globalShortageStockActionsAndServiceAreaRemainProtected() {
        for (site in listOf(Store.JD,Store.TB)) {
            val page=screen(site,1)
            val rows=listOf(Cell("套餐",Box(50,815,195,870)),Cell("单机",Box(100,933,250,993),selected=true),
                Cell("无 货",Box(520,933,610,987)),Cell("双机",Box(500,933,710,987)),
                Cell("优选服务",Box(60,1340,250,1400)),Cell("两年延保",Box(75,1440,350,1500)))
            val add=Cell("加入购物车",Box(355,1800,645,1850))
            assertEquals(listOf("单机"),read(page,rows+add).options.map { it.label })
            for (label in listOf("到货通知","通知我","无货","已售罄","缺货","库存不足","无货订购")) {
                val stock=Cell(label,Box(680,1800,945,1850))
                assertTrue(read(page,rows+stock).unavailable)
                val stopped=read(page,rows+add+stock)
                assertTrue(stopped.unavailable)
                assertFalse(stopped.sameButton(stopped,1))
            }
            for (label in listOf("当前规格无货","该地区暂时无货","所选商品库存不足","该商品已售罄")) {
                assertTrue(read(page,rows+add+Cell(label,Box(80,560,635,620))).unavailable)
            }
        }
    }
}
