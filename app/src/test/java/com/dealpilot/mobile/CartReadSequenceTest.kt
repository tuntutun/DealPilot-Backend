package com.dealpilot.mobile

import org.junit.Assert.*
import org.junit.Test

class CartReadSequenceTest {
    private val sites=listOf(Store.JD,Store.TB)

    @Test fun twoIndependentShotsNeedOnlyEntryAndTwoTrailingTreesOnEitherSide() {
        for (site in sites) {
            var time=0L
            var trees=0L
            fun fresh()=sampleCart(site,++trees)
            val frames=CartReadSequence(site,fresh()) { time }
            val seen=mutableListOf<Long>()
            repeat(2) {
                time+=380
                val opening=frames.take() ?: fresh()
                seen+=opening.frame
                time+=2700
                frames.complete(opening,fresh())
            }
            assertEquals(listOf(1L,2L),seen)
            assertEquals(3L,trees)
        }
    }

    @Test fun silentGapFailedReadAndStoreChangeAlwaysRequireAFreshTree() {
        var time=7L
        for (site in sites) {
            val entry=sampleCart(site,1)
            val frames=CartReadSequence(site,entry) { time }
            assertSame(entry,frames.take())
            assertNull(frames.take())
            frames.complete(entry,sampleCart(site,2))
            time+=501
            assertNull(frames.take())
            assertNull(CartReadSequence(sites.single { it!=site },entry).take())
            assertNull(CartReadSequence(site,screen(site,3,node("安全验证",10,300))).take())
        }
    }

    @Test fun onlyAFreshMatchingTrailingObservationCanBeCarried() {
        for (site in sites) {
            val first=sampleCart(site,1)
            val changedWindow=sampleCart(site,2).state.put("windowId",8)
            for (other in listOf(first,sampleCart(site,2,selected=false),sampleCart(site,2,qty=3),
                screen(site,2,node("安全验证",10,300)),ComparePage(changedWindow,2),
                sampleCart(sites.single { it!=site },2))) {
                val frames=CartReadSequence(site)
                try {
                    frames.complete(first,other)
                    fail("changed page accepted")
                } catch (e:CompareHold) { assertEquals("frame_changed",e.observation) }
                assertNull(frames.take())
            }
        }
    }

    @Test fun aMovingBannerDoesNotHideRepeatedMissesButAChangedRowOrFooterDoes() {
        val p=sampleCart(Store.TB,1)
        val mask=CompareMask(Box(0,0,p.width,p.height),emptyList())
        fun key(extra:Cell)=MissingRow.from(p,mask,p.cells+extra)
        val a=Cell("倒计时",Box(280,1120,660,1180))
        assertEquals(key(a),key(a.copy(text="促销活动")))
        assertNotEquals(key(a),key(a.copy(rect=Box(285,522,656,560))))
        assertNotEquals(key(a),key(a.copy(rect=Box(285,1750,650,1810))))
        assertNotEquals(key(a),key(a.copy(checked=true)))
    }

    @Test fun taobaoZoomBindsOnlyAnExplicitChipOnTheCheckedRow() {
        val p=sampleCart(Store.TB,1)
        val cells=p.cells.filterNot { it.text.startsWith("×") }+Cell("店铺",Box(50,241,111,307),true)
        val crop=requireNotNull(CartQuantityZoom.region(p,cells))
        val chip=Cell("× 2",Box(60,(540-crop.top)*2,202,(570-crop.top)*2))
        val extra=CartQuantityZoom.translate(crop,listOf(chip,chip.copy(text="2"),
            chip.copy(text="¥2"),chip.copy(text="赠×2"),chip.copy(rect=chip.rect.copy(left=0))))
        assertEquals(listOf(Cell("×2",Box(770,540,841,570))),extra)
        assertNull(CartQuantityZoom.region(p,cells+extra))
        assertNull(CartQuantityZoom.region(sampleCart(Store.JD,1),cells))
        assertNull(CartQuantityZoom.region(p,cells.filterNot { it.checked==true }))
        val arrow=Box(611,470,626,478)
        fun locate(words:List<Cell>)=CartSku.locate(Store.TB,p.width,p.height,words) {
            if ("EU42" in it.text) arrow else null
        }
        assertEquals(2,locate(cells+extra).qty)
        try { locate(cells+extra.single().copy(text="×3")); fail("wrong quantity") }
        catch (e:CompareHold) { assertTrue(e.observation.startsWith("count_mismatch")) }
    }
}
