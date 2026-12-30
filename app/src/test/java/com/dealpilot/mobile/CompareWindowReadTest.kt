package com.dealpilot.mobile

import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.runBlocking
import org.json.JSONObject
import org.junit.Assert.*
import org.junit.Test

/** Geometry and steps from the 0.6.11 trial; no shopping screenshots or OCR text. */
class CompareWindowReadTest {
    private val display=Box(0,0,1280,2772)
    private val left=CompareLayer(2902,3,CoverSource.SYSTEM,Box(0,972,157,1266))
    private val lower=left.copy(box=Box(0,2102,157,2396))
    private val sku=Cell("已选 白色",Box(320,1140,650,1220),selected=true)
    private val sheet=Box(40,900,1240,2430)

    @Test fun windowFirstWithStrictFallbackBoundaries() = runBlocking {
        val modes=mutableListOf<ShotMode>()
        suspend fun run(api:Int,fault:CompareCaptureFault?=null,mode:ShotMode=ShotMode.AUTO):ShotMode {
            modes.clear()
            return chooseCompareShot(mode,api,{}) {
                modes+=it
                if (it==ShotMode.WINDOW && fault!=null) throw CompareCaptureFailure(fault)
                it
            }
        }
        assertEquals(ShotMode.DISPLAY,run(33))
        assertEquals(ShotMode.WINDOW,run(34))
        assertEquals(ShotMode.WINDOW,run(36))
        assertEquals(ShotMode.DISPLAY,run(36,mode=ShotMode.DISPLAY))
        assertEquals(listOf(ShotMode.DISPLAY),modes)
        for (fault in CompareCaptureFault.entries) {
            try {
                val result=run(36,fault)
                assertTrue(fault in setOf(CompareCaptureFault.COPY,CompareCaptureFault.INTERNAL,CompareCaptureFault.TIMEOUT))
                assertEquals(ShotMode.DISPLAY,result)
                assertEquals(listOf(ShotMode.WINDOW,ShotMode.DISPLAY),modes)
            } catch (hold:CompareHold) {
                assertEquals(CompareCaptureFault.WINDOW,fault)
                assertEquals("window_switch",hold.observation)
                assertEquals(listOf(ShotMode.WINDOW),modes)
            } catch (failure:CompareCaptureFailure) {
                assertEquals(fault,failure.reason)
                assertEquals(listOf(ShotMode.WINDOW),modes)
            }
        }
        try { run(36,CompareCaptureFault.INTERNAL,ShotMode.WINDOW); fail("probe silently switched") }
        catch (_:CompareCaptureFailure) { assertEquals(listOf(ShotMode.WINDOW),modes) }
    }

    @Test fun dialogOriginMapsExactlyOrIsDiscarded() {
        val dialog=Box(20,850,1260,2640)
        assertEquals(dialog,windowPlacement(display,dialog,1240,1790))
        assertNull(windowPlacement(display,dialog,1280,2772))
        assertNull(windowPlacement(display,dialog,620,895))
        assertNull(windowPlacement(display,Box(-1,0,1279,2772),1280,2772))
    }

    @Test fun cartWindowUsesPixelEvidenceForPaddingAndKeepsTouchGuards() {
        // Synthetic alpha only. The two device logs supply dimensions and overlay bounds.
        val tile=Box(104,104,1384,2876)
        val sheetPixels=tile.copy(top=1160)
        fun resolve(sheet:Box, stray:Pair<Int,Int>?=null) =
            cartWindowCrop(Store.TB,display,display,1488,2980) { area ->
                val pixels=IntArray(area.width*area.height)
                if (area.overlaps(sheet)) {
                    val from=maxOf(area.left,sheet.left)-area.left
                    val to=minOf(area.right,sheet.right)-area.left
                    for (y in maxOf(area.top,sheet.top) until minOf(area.bottom,sheet.bottom)) {
                        val offset=(y-area.top)*area.width
                        pixels.fill(-1,offset+from,offset+to)
                    }
                }
                if (stray!=null && stray.first in area.left until area.right && stray.second in area.top until area.bottom)
                    pixels[(stray.second-area.top)*area.width+stray.first-area.left]=0x01000000
                pixels
            }
        val crop=requireNotNull(resolve(sheetPixels))
        assertEquals(tile,crop)
        assertEquals(display,windowPlacement(display,display,crop.width,crop.height))
        val buffers=WindowBufferPolicy()
        buffers.observed(Store.TB,3911,display,display,crop.width,crop.height)
        assertEquals(ShotMode.AUTO,buffers.mode(Store.TB,3911,display,display))
        for (area in listOf(Box(0,2221,157,2378),Box(1123,1957,1280,2114))) {
            val physical=CompareMask(display,listOf(left.copy(box=area)))
            assertFalse(physical.forWindowRead().covers(area))
            assertThrows(CompareObstruction::class.java) { physical.requireVisible(area,"点击位置") }
        }
        for (stray in listOf(103 to 1500,1384 to 1722,701 to 103,828 to 2876))
            assertNull(resolve(sheetPixels,stray))
        for (wrong in listOf(Box(0,0,1488,2980),sheetPixels.copy(left=105),sheetPixels.copy(right=1383),
            sheetPixels.copy(bottom=2875),sheetPixels.copy(top=2850),Box(0,0,0,0)))
            assertNull(resolve(wrong))
    }

    @Test fun cartPaddingIsNotGuessedForOtherGeometryOrPlatforms() {
        fun reject(site:Store,w:Int,h:Int,pane:Box=display) {
            assertNull(cartWindowCrop(site,display,pane,w,h) { error("unexpected pixel read") })
        }
        reject(Store.JD,1488,2980)
        reject(Store.TB,1488,2980,display.copy(top=120))
        reject(Store.TB,1280,2772)
        reject(Store.TB,1487,2979)
        reject(Store.TB,1488,2982)
        reject(Store.TB,2560,4052)
    }

    @Test fun windowEvidenceIsSeparateFromPhysicalTouch() {
        val keyboard=CompareLayer(32,2,CoverSource.KEYBOARD,Box(0,2080,1280,2772))
        val app=CompareLayer(2964,1,CoverSource.OTHER,Box(0,152,1279,438))
        val mask=CompareMask(display,listOf(left,keyboard,app))
        val image=mask.forWindowRead()
        assertFalse(image.covers(left.box))
        assertTrue(image.covers(keyboard.box))
        assertTrue(image.covers(Box(819,365,820,366)))
        assertThrows(CompareObstruction::class.java) { mask.requireVisible(left.box,"点击位置") }
        assertThrows(CompareObstruction::class.java) { mask.copy(layers=listOf(left.copy(box=display))).requireIsolated() }
    }

    @Test fun jdOwnLiveWindowIsReadAroundOnlyAfterTheModelChoseIt() {
        // Run 12-30 15:33 (975b8519): 采销直播中 at 832,357-1052,742 over a 1080x2340 detail page.
        val screen=Box(0,0,1080,2340)
        val gallery=Box(0,180,1080,880)
        val title=Cell("小佩宠物无线饮水机MAX2 锂电款猫咪饮水机",Box(40,600,700,660))
        val live=CompareLayer(817,1,CoverSource.OTHER,Box(832,357,1052,742),sameApp=true)
        val mask=CompareMask(screen,listOf(live))
        // No geometric exemption any more: without the model's READ_AROUND it is a cover.
        assertThrows(CompareObstruction::class.java) { mask.readRegion(gallery,"商品主图",emptyList(),listOf(title),false) }
        mask.readRegion(gallery,"商品主图",emptyList(),listOf(title),false,readAround=setOf(817))
        // Still a blocker for a tap under it, and for a selection it hides.
        assertThrows(CompareObstruction::class.java) { mask.requireVisible(Box(900,400,960,460),"点击位置") }
        val chosen=Cell("已选 白色",Box(860,500,1000,540))
        assertThrows(CompareObstruction::class.java) {
            mask.readRegion(gallery,"商品主图",listOf(chosen),listOf(title),false,readAround=setOf(817))
        }
        // Another app's window can never be read around, whatever was allowed.
        assertThrows(CompareObstruction::class.java) {
            CompareMask(screen,listOf(live.copy(sameApp=false))).readRegion(gallery,"商品主图",emptyList(),listOf(title),false,readAround=setOf(817))
        }
        // Nothing readable in the visible part: nothing to read around it.
        assertThrows(CompareObstruction::class.java) {
            mask.readRegion(gallery,"商品主图",emptyList(),emptyList(),false,readAround=setOf(817))
        }
    }

    @Test fun coverWaitAsksTheModelOnlyForTheShoppingAppsOwnWindowOverARead() = kotlinx.coroutines.runBlocking {
        val live=CompareLayer(817,1,CoverSource.OTHER,Box(832,357,1052,742),sameApp=true)
        val screen=Box(0,0,1080,2340)
        var clock=0L
        val wait=CoverWait({ clock },{ clock+=11_000 },{},{})
        var reads=0
        val asked=mutableListOf<Pair<String,Int>>()
        var around=false
        val result=wait.read({ CompareMask(screen,listOf(live)) },{ cover,attempt ->
            asked+=cover.field to attempt
            around=true
            CoverStep.READ_AROUND
        }) {
            reads++
            if (!around) throw CompareObstruction(live,Box(0,180,1080,880),"商品主图",1080)
            "read"
        }
        assertEquals("read",result)
        assertEquals(listOf("商品主图" to 1),asked)
        assertEquals(2,reads)
        // A tap field, another app or ASK_USER keep the old wait-then-ask-the-user path.
        for ((layer,field) in listOf(live to "候选商品卡",live.copy(sameApp=false) to "商品主图")) {
            var judged=0
            assertThrows(CompareHold::class.java) {
                kotlinx.coroutines.runBlocking {
                    wait.read({ CompareMask(screen,listOf(layer)) },{ _,_ -> judged++; CoverStep.READ_AROUND }) {
                        throw CompareObstruction(layer,Box(0,180,1080,880),field,1080)
                    }
                }
            }
            assertEquals(0,judged)
        }
        var judged=0
        assertThrows(CompareHold::class.java) {
            kotlinx.coroutines.runBlocking {
                wait.read({ CompareMask(screen,listOf(live)) },{ _,_ -> judged++; CoverStep.ASK_USER }) {
                    throw CompareObstruction(live,Box(0,180,1080,880),"商品主图",1080)
                }
            }
        }
        assertEquals(1,judged)
    }

    @Test fun edgeObstructionNeedsReadableEvidenceAndCannotHideSelection() {
        for (menu in listOf(left,lower)) {
            val mask=CompareMask(display,listOf(menu))
            assertTrue(mask.covers(sheet))
            mask.readRegion(sheet,"已选规格面板",listOf(sku),listOf(sku),true)
            val option=sku.copy(text="白色",selected=false)
            mask.readRegion(sheet,"已选规格面板",listOf(option),listOf(option),true,"白色")
            assertThrows(CompareObstruction::class.java) {
                mask.readRegion(sheet,"已选规格面板",listOf(option),listOf(option),true,"黑色")
            }
            assertThrows(CompareObstruction::class.java) {
                mask.readRegion(sheet,"已选规格面板",listOf(sku.copy(rect=menu.box)),listOf(sku),true)
            }
        }
    }

    @Test fun onlyTheReplacedCardIsDroppedAndAConflictingQueryStillStopsTheRead() {
        fun results(extra:JSONObject?=null):ComparePage {
            val state=recordedSearchState("jd-results-091")
            if (extra!=null) state.getJSONArray("targets").put(extra.put("ref","badge"))
            return ComparePage(state,1)
        }
        val original=results()
        val cards=original.listings()
        assertTrue(cards.isNotEmpty())
        val badge=results(node("每日推荐",300,310).put("selected",true))
        assertNotEquals(original.selected,badge.selected)
        assertTrue(original.sameResultPage(badge,"小米手环"))
        assertEquals(cards.size,badge.resultRegions(cards).size)
        assertFalse(original.sameResultPage(badge,"蓝牙耳机"))
        assertFalse(original.sameResultPage(results(node("安全验证",0,0)),"小米手环"))
        val moved=results()
        val first=moved.listings().first()
        val card=first.node.box()
        first.node.getJSONObject("bounds").put("top",card.top+1).put("bottom",card.bottom+1)
        // Moving the parent alone clips the title. Only an intact card qualifies.
        assertTrue(original.sameResultPage(moved,"小米手环"))
        assertEquals(cards.drop(1).map { it.key },moved.resultRegions(cards).map { it.first.key })
        for (child in moved.nodes.filter { it.optString("parentRef")==first.node.getString("ref") }) {
            val r=child.box()
            child.getJSONObject("bounds").put("top",r.top+1).put("bottom",r.bottom+1)
        }
        assertEquals(cards.size,moved.resultRegions(cards).size)
        assertNull(moved.rebind(original,cards.first().node,ReadAction.DETAIL,""))
        first.node.getJSONObject("bounds").put("top",card.top+10).put("bottom",card.bottom)
        assertTrue(original.sameResultPage(moved,"小米手环"))
        assertNull(moved.rebind(original,cards.first().node,ReadAction.DETAIL,""))
    }

    @Test fun retryBudgetIsOnlyForTransientReads() = runBlocking {
        val trace=mutableListOf<String>()
        val n=observeResults({ trace+=it }) { if(it<3) throw CompareHold("moving","result_moving") else it }
        assertEquals(3,n)
        assertTrue(trace.last().contains("recovered"))
        for (reason in listOf("window_switch","window_moving","result_moving","guard","cancel")) {
            var calls=0
            try {
                observeResults<Unit>({}) {
                    calls++
                    if (reason=="cancel") throw CancellationException()
                    throw CompareHold("stop",reason)
                }
                fail("unbounded retry")
            } catch (_:CancellationException) { assertEquals("cancel",reason) }
            catch (e:CompareHold) { assertEquals(reason,e.observation) }
            assertEquals(if (reason in listOf("guard","cancel")) 1 else 4,calls)
        }
    }

    @Test fun onlyStationarySearchRefreshCanBeIgnoredOnEitherPlatform() {
        for (step in CompareStep.entries) {
            assertEquals(step in setOf(CompareStep.SEARCH,CompareStep.COLLECT),passiveSearchRefresh(step,Store.JD,0,0))
            assertFalse(passiveSearchRefresh(step,Store.JD,4,0))
            assertFalse(passiveSearchRefresh(step,Store.JD,0,-2))
            for (site in listOf(Store.TB,Store.TM)) {
                assertEquals(step in setOf(CompareStep.SEARCH,CompareStep.COLLECT),passiveSearchRefresh(step,site,0,0))
                assertFalse(passiveSearchRefresh(step,site,1,0))
                assertFalse(passiveSearchRefresh(step,site,0,1))
            }
            assertFalse(passiveSearchRefresh(step,null,0,0))
        }
    }

    @Test fun refreshAfterEntryAndSubmitRequiresCurrentWindowAndNoUserAction() {
        val progress=SearchProgress().apply { requireHome=true }
        fun refresh(input:Boolean=false,sameWindow:Boolean=true)=
            progress.stationaryRefresh(CompareStep.SEARCH,Store.TB,0,0,input) { sameWindow }
        assertFalse(refresh()) // home still uses its bounded settle policy
        progress.requireHome=false
        progress.entrySent=true
        assertTrue(refresh())
        progress.types=1
        progress.readBack=true
        progress.submitted=true
        assertTrue(refresh())
        assertFalse(refresh(input=true))
        assertFalse(refresh(sameWindow=false))
    }

    @Test fun useOnlyAnUnobscuredGapWithinTheSameSearchBar() {
        val p=ComparePage(recordedSearchState("jd-home-045"),1)
        val entry=requireNotNull(p.find(ReadAction.SEARCH))
        val (x,y)=p.jdEntryPoint(entry)!!
        val small=Box(x-12,y-20,x+12,y+20)
        val other=JdHomeSearch.point(p,entry,listOf(small))!!
        assertTrue(entry.box().contains(Box(other.first,y,other.first+1,y+1)))
        assertFalse(other.first in small.left..small.right)
        assertNull(JdHomeSearch.point(p,entry,listOf(Box(0,152,1279,438))))
    }

    @Test fun onlyUniqueBoundAdDismissalSurvivesFreshObservation() {
        fun page(label:String="关闭", body:String="广告",vararg extra:JSONObject)=screen(Store.TB,1,
            node("",80,400,850,900).put("resourceId","poplayer"),
            node(body,180,550).put("parentRef","n0"),
            node(label,710,460,76,76,true).put("parentRef","n0"),*extra)
        val op=ReadAction.DISMISS_AD
        val p=page()
        val close=requireNotNull(p.find(op))
        assertNotNull(page().rebind(p,close,op,""))
        assertNull(page("领取").rebind(p,close,op,""))
        for (body in listOf("安全验证","选择规格","开通会员","已选 红色","金额明细","请确认")) {
            assertNull(page("关闭",body).find(op))
        }
        assertNull(page("关闭","广告",node("×",310,470,72,72,true).put("parentRef","n0")).find(op))
        assertNull(page("关闭","广告",node("立即登录",30,1600)).find(op))
        assertNull(sampleCart(Store.JD,1).find(op))
    }
}
