package com.dealpilot.mobile

import kotlinx.coroutines.CompletableDeferred
import kotlinx.coroutines.runBlocking
import kotlinx.coroutines.yield
import org.junit.Assert.*
import org.junit.Test

class CartReadSequenceTest {
    private val sites=listOf(Store.JD,Store.TB)

    @Test fun d001_517a744707OverlapsTwoJdDecodesWithDistinct356ChildWalks()=runBlocking {
        val pulse=ObservationPulse {}
        val frames=CartReadSequence(Store.JD,sampleCart(Store.JD,35)) { 0 }
        var reads=0
        for (frame in 35L..36L) {
            val page=requireNotNull(frames.take())
            assertEquals(frame,page.frame)
            var reading=false
            val result=frames.decodeRow(page,pulse,{
                assertTrue(reading)
                assertNull(frames.take())
                frame
            }) { stale ->
                assertNotNull(stale)
                reading=true
                val walk=CartTreeRead("row_overlap",36,stale)
                repeat(356) { i ->
                    if (i==90) yield()
                    walk.child(8,false)
                    walk.check((i+1)*8L,11)
                    reads++
                }
                sampleCart(Store.JD,frame+1)
            }
            assertEquals(frame,result)
        }
        assertEquals(712,reads)
        assertEquals(37L,frames.take()?.frame)
    }

    @Test fun earlyTreeAndInterruptedWalkRequireAFreshTreeAfterDecode()=runBlocking {
        for (interrupted in listOf(false,true)) {
            val frames=CartReadSequence(Store.JD) { 0 }
            val pulse=ObservationPulse {}
            val release=CompletableDeferred<Unit>()
            var finished=false
            var calls=0
            val value=frames.decodeRow(sampleCart(Store.JD,35),pulse,{
                release.await()
                finished=true
                "local"
            }) { stale ->
                calls++
                if (stale!=null) {
                    assertFalse(finished)
                    release.complete(Unit)
                    if (interrupted) {
                        pulse.signal()
                        CartTreeRead("row_overlap",36,stale).check(10,1)
                        fail("obsolete walk continued")
                    }
                } else assertTrue(finished)
                sampleCart(Store.JD,35L+calls)
            }
            assertEquals("local",value)
            assertEquals(2,calls)
            assertEquals(37L,frames.take()?.frame)
        }
    }

    @Test fun updateAfterDecodeInvalidatesEvenTheLastChildBeforePublishing()=runBlocking {
        for (lastCheck in listOf(true,false)) {
            val pulse=ObservationPulse {}
            val frames=CartReadSequence(Store.JD) { 0 }
            var calls=0
            var decoded=false
            frames.decodeRow(sampleCart(Store.JD,35),pulse,{ decoded=true }) { stale ->
                calls++
                if (stale!=null) {
                    yield()
                    assertTrue(decoded)
                    assertFalse(stale())
                    pulse.signal()
                    if (lastCheck) {
                        CartTreeRead("row_overlap",36,stale).check(10,1)
                        fail("accepted a late change")
                    }
                }
                sampleCart(Store.JD,35L+calls)
            }
            assertEquals(2,calls)
            assertEquals(37L,frames.take()?.frame)
        }
    }

    @Test fun restoringTheOverlayBeforeTreeReadPreservesTheWakeUpAndNeverAddsASecondWalk()=runBlocking {
        val frames=CartReadSequence(Store.JD) { 0 }
        val release=CompletableDeferred<Unit>()
        val waits=mutableListOf<Long>()
        val pulse=ObservationPulse { waits+=it; yield() }
        var calls=0
        frames.decodeRow(sampleCart(Store.JD,35),pulse,{
            pulse.signal()
            release.await()
        }) { stale ->
            calls++
            assertFalse(requireNotNull(stale).invoke())
            release.complete(Unit)
            yield()
            sampleCart(Store.JD,36)
        }
        pulse.awaitChange()
        assertEquals(listOf(120L,120L),waits)
        assertEquals(1,calls)
        assertEquals(36L,frames.take()?.frame)
    }

    @Test fun neitherAnEarlyChangeNorATimeoutCanBeReplacedWithAnotherWalk()=runBlocking {
        for (issue in listOf("frame_changed","tree_timeout","window_switch")) {
            val frames=CartReadSequence(Store.JD)
            var calls=0
            try {
                frames.decodeRow(sampleCart(Store.JD,35),ObservationPulse {},{ "local" }) {
                    calls++
                    if (issue!="frame_changed") throw CompareHold("stop",issue)
                    sampleCart(Store.JD,36,qty=3)
                }
                fail("invalid snapshot accepted")
            } catch (e:CompareHold) { assertEquals(issue,e.observation) }
            assertEquals(1,calls)
            assertNull(frames.take())
        }
    }

    @Test fun blockedOcrCancelsTraversalAndCannotPublishATree()=runBlocking {
        val frames=CartReadSequence(Store.JD)
        var calls=0
        try {
            frames.decodeRow<Unit>(sampleCart(Store.JD,35),ObservationPulse {},{ throw CompareExit("blocked") }) {
                calls++
                yield()
                sampleCart(Store.JD,36)
            }
            fail("blocked OCR accepted")
        } catch (e:CompareExit) { assertEquals("blocked",e.hint) }
        assertEquals(1,calls)
        assertNull(frames.take())
    }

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
