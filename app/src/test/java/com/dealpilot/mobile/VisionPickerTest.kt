package com.dealpilot.mobile

import kotlinx.coroutines.runBlocking
import org.json.JSONArray
import org.json.JSONObject
import org.junit.Assert.*
import org.junit.Test

class VisionPickerTest {
    private class Sheet(val site:Store=Store.JD,val review:Boolean=false,val split:Boolean=false,
                        val alternatives:Boolean=false):ComparePort {
        val run=CompareRun(if (site==Store.JD) Store.TB else Store.JD,site,CompareClock { 0L },emptyList(),0,true)
        val replay=CartReplay("near",true,object:ReplayJournal {
            override fun store(operation:String,site:Store,kind:String):Boolean=error("unexpected write")
            override fun clear(operation:String)=error("unexpected receipt")
        })
        var nativeSheet=false
        var image=0
        var window=2
        var frame=0L
        val actions=mutableListOf<String>()
        val previous=mutableListOf<String>()
        val stalled=mutableListOf<Boolean>()
        val blocked=mutableListOf<String>()
        var nextImage:(Int)->Int={ it+1 }
        val checks=mutableListOf<String>()
        val photos=mutableListOf<List<String>>()
        val answers=ArrayDeque<JSONObject>()
        var traceChange:(JSONObject)->Unit={}
        var receipt="sent"
        var backs=0

        init {
            run.clock.switch()
            run.step=CompareStep.NEXT
            run.selection=JSONObject().put("item","跑鞋").put("qty",1).put("specs",JSONArray(listOf("405","42.5")))
            run.reference="source"
            run.brief=SourceProduct.from(run)
            run.candidate=JSONObject().put("id",3)
            run.visit.accepted(ReadAction.DETAIL)
            run.visit.accepted(ReadAction.PANEL)
            run.replay=replay
            replay.pickerSent()
            run.capabilities(JSONObject().put("toolPlan",1).put("cartVision",1).put("skuVision",1)
                .put("detailPicker",1).put("visualPicker",1).put("panelScan",1).put("pickerGroups",1)
                .put("cartFlow",1).put("imageMatch",1).put("visionPicker",1).put("pickerReadBudget",SCAN_READ_BUDGET)
                .put("pickerReads",0).put("calls",0).put("tapReview",if (review) 1 else 0)
                .put("splitPicker",if (split) 1 else 0).put("pickerAlternatives",if (alternatives) 1 else 0))
        }

        fun answer(action:String,target:String="",confirmed:Boolean=true) {
            val box=if (target.isNotEmpty()) listOf(200,430,530,500) else listOf(0,0,0,0)
            val result=JSONObject().put("action",action).put("confirmed",confirmed)
            if (!split || target.isNotEmpty()) result.put("target",target).put("box",JSONArray(box))
            if (action=="READY") result.put("selected",JSONArray(listOf("405","42.5")))
            else if (!split) result.put("selected",JSONArray())
            answers+=result
        }
        private suspend fun request(name:String,payload:JSONObject):JSONObject {
            assertEquals("compare_vision",name)
            assertEquals("sku_view",payload.getString("stage"))
            val context=payload.getJSONObject("context")
            assertEquals(if (alternatives) 14 else if (split) 12 else if (review) 11 else 9,context.length())
            if (alternatives) {
                assertEquals(1,context.getInt("pickerAlternatives"))
                blocked+=context.getString("blockedScroll")
            }
            if (split) assertEquals(1,context.getInt("splitPicker"))
            if (review) {
                assertEquals(1,context.getInt("tapReview"))
                checks+=context.getString("recheck")
            }
            assertEquals(3,context.getInt("id"))
            assertEquals(1,context.getInt("visionPicker"))
            assertFalse(context.getBoolean("atBottom"))
            for (key in listOf("visible","options","picked")) assertEquals(0,context.getJSONArray(key).length())
            previous+=context.getString("previousTap")
            stalled+=context.getBoolean("stalled")
            val crops=payload.getJSONArray("crops")
            val extra=if (review && previous.last().isNotEmpty()) 1 else 0
            assertEquals(context.getInt("panelPages")+1+extra,crops.length())
            assertEquals("source",crops.getString(0))
            photos+=(1 until crops.length()).map { crops.getString(it) }
            assertEquals("v$image",photos.last().last())
            val result=answers.removeFirst()
            val reply=JSONObject().put("calls",run.calls+1).put("pickerReads",run.calls+1)
                .put("pickerReadBudget",SCAN_READ_BUDGET).put("result",result)
            if (review) {
                val state=when {
                    result.optBoolean("retap") -> "MISSED"
                    previous.last().isEmpty() -> "NONE"
                    else -> "APPLIED"
                }
                val trace=JSONObject().put("sheetOpen",true).put("tapState",state).put("rawAction",result.getString("action"))
                traceChange(trace)
                reply.put("pickerTrace",trace)
            }
            return reply
        }
        suspend fun inspect() {
            val session=ComparisonSession(run,this,::request,{},{})
            FullPicker(session,ReplayEngine(run,session.ui,session.request,session.status,session.log))
                .inspect(screen(site,0))
        }
        suspend fun hold(code:String) {
            try { inspect(); fail("missing pause") } catch (e:CompareHold) { assertEquals(code,e.observation) }
            assertNull(replay.visual)
            assertFalse(run.written)
        }
        override fun page(store:Store):ComparePage {
            val p=if (nativeSheet) screen(store,++frame,node("尺码",100,800),node("数量",100,1500),
                node("关闭规格",800,540),node("加入购物车",400,1800,350)) else screen(store,++frame)
            return ComparePage(p.state.put("windowId",window),frame)
        }
        override suspend fun readPicker(site:Store,p:ComparePage):PickerFrame {
            val view=image
            return VisualPicker.visionFrame(p,emptyList(),byteArrayOf(view.toByte())) { x,y ->
                if ((x/18+y/18+view)%2==0) 0x222222 else 0xeeeeee
            }.also { assertFalse(it.panel); assertTrue(it.options.isEmpty() && it.highlights.isEmpty()) }
        }
        override suspend fun movePicker(site:Store,move:PickerMove):Boolean {
            assertFalse(replay.pickerPending)
            assertNull(move.label)
            assertEquals(image,move.before.crop.single().toInt())
            val touch=move.touch
            if (touch!=null) {
                assertFalse(move.visualMotion)
                assertNull(move.motion)
                assertEquals(Box(200,430,530,500),touch.box)
                assertNotNull(touch.point(move.before,move.before))
                actions+=if (touch.expand) "expand" else touch.target
            } else {
                assertTrue(move.visualMotion)
                actions+=if (requireNotNull(move.motion).forward) "down" else "up"
            }
            move.dispatched=receipt!="rejected"
            if (receipt!="stalled") image=nextImage(image)
            if (receipt=="cancel") throw CompareHold("interrupted","test_pause")
            return receipt=="sent" || receipt=="stalled"
        }
        override fun encode(bytes:ByteArray)="v"+bytes.single()
        override suspend fun waitPage(store:Store,ready:(ComparePage)->Boolean):ComparePage=error("unexpected wait")
        override suspend fun act(site:Store,old:ComparePage,op:ReadAction,n:JSONObject?,q:String):Boolean=error("unexpected tap")
        override suspend fun back(site:Store) { backs++ }
        override suspend fun launch(store:Store)=error("unexpected launch")
        override suspend fun product(site:Store,p:ComparePage):ProductRead=error("unexpected product")
        override suspend fun cards(site:Store,p:ComparePage,cards:List<Listing>):List<Candidate> =error("unexpected search")
        override suspend fun readCart(site:Store,p:ComparePage,target:CartTarget):Observation=error("unexpected cart")
    }

    @Test fun directionsNeedNoTapBoxAndEachGestureGetsANewImage()=runBlocking {
        for (site in listOf(Store.JD,Store.TB)) with(Sheet(site,review=true,split=true)) {
            answer("SCROLL")
            answer("PICK","42.5")
            answer("BACKWARD")
            answer("EXPAND","展开款式")
            answer("READY")
            inspect()
            assertEquals(listOf("down","42.5","up","expand"),actions)
            assertEquals(listOf("","","42.5","","展开款式"),previous)
            assertEquals(listOf(listOf("v0"),listOf("v0","v1"),listOf("v1","v2"),
                listOf("v2","v3"),listOf("v3","v4")),photos)
            val route=requireNotNull(replay.visual)
            assertEquals(listOf("v4"),route.photos(route.chosen).map(::encode))
            assertEquals(listOf("405","42.5"),route.chosen.visionSelection)
            assertFalse(run.written)
        }
    }

    @Test fun splitActionsRejectMixedOrMissingFieldsAndClosedSheets()=runBlocking {
        for (mode in listOf("mixed","box","selected","closed","direction","retap")) with(Sheet(review=true,split=true)) {
            repeat(2) {
                when (mode) {
                    "mixed" -> answer("SCROLL","42.5")
                    "box" -> answer("PICK")
                    "selected" -> { answer("READY"); answers.last().remove("selected") }
                    "closed" -> { answer("SCROLL"); traceChange={ it.put("sheetOpen",false) } }
                    "direction" -> { answer("BACKWARD"); traceChange={ it.put("rawAction","SCROLL") } }
                    "retap" -> { answer("SCROLL",confirmed=false); answers.last().put("retap",true) }
                }
            }
            hold("picker_unresolved")
            assertTrue(actions.isEmpty())
            assertEquals(listOf("","format"),checks)
            assertTrue(replay.pickerPending)
        }
    }

    @Test fun unclearTapCannotBeClearedByADirection()=runBlocking {
        with(Sheet(review=true,split=true)) {
            answer("PICK","405")
            repeat(2) { answer("SCROLL") }
            traceChange={ if (it.optString("rawAction")=="SCROLL") it.put("tapState","UNCLEAR") }
            hold("picker_unresolved")
            assertEquals(listOf("405"),actions)
            assertEquals("405",run.visit.picker?.previousTap)
            assertEquals(listOf("v0","v1"),photos.last())
        }
    }

    @Test fun compareBeforeAndAfterButBindOnlyTheCurrentSelection()=runBlocking {
        for (site in listOf(Store.TB,Store.JD)) with(Sheet(site,review=true)) {
            answer("PICK","405")
            answer("PICK","42.5")
            answer("READY")
            inspect()
            assertEquals(listOf("405","42.5"),actions)
            assertEquals(listOf(listOf("v0"),listOf("v0","v1"),listOf("v1","v2")),photos)
            val route=requireNotNull(replay.visual)
            assertEquals(listOf("v2"),route.photos(route.chosen).map(::encode))
            assertNull(run.visit.picker?.beforeTap)
            assertFalse(run.written)
        }
    }

    private fun Sheet.miss(target:String="405") {
        answer("PICK",target,confirmed=false)
        answers.last().put("retap",true)
    }

    @Test fun aMissCanRepeatOneOrdinaryOptionOnlyWithCompletionAndUnchangedSheet()=runBlocking {
        for (split in listOf(false,true)) with(Sheet(review=true,split=split)) {
            receipt="stalled"
            answer("PICK","405")
            miss()
            miss()
            hold("picker_unchanged")
            assertEquals(listOf("405","405"),actions)
            assertEquals(listOf("","405","405"),previous)
        }
        for (mode in listOf("timeout","expand","changed","other","closed"))
            for (split in listOf(false,true)) with(Sheet(review=true,split=split)) {
                receipt=when (mode) {
                    "changed" -> "sent"
                    "timeout" -> "timeout"
                    else -> "stalled"
                }
                answer(if (mode=="expand") "EXPAND" else "PICK","405")
                if (mode=="closed") traceChange={ if (it.optString("tapState")=="MISSED") it.put("sheetOpen",false) }
                miss(if (mode=="other") "42.5" else "405")
                hold("picker_unchanged")
                assertEquals(1,actions.size)
            }
    }

    @Test fun readingUnclearOptionsNeedsSeparateSheetEvidenceToPermitSkipping()=runBlocking {
        for (open in listOf(false,true)) with(Sheet(review=true)) {
            nativeSheet=open
            repeat(2) { answer("REOBSERVE") }
            hold("picker_unresolved")
            assertEquals(open,run.canSkip)
            assertEquals(!open,replay.pickerPending)
            assertTrue(actions.isEmpty())
        }
    }

    @Test fun unchangedReobservationsDoNotRestartOnEveryResume()=runBlocking {
        with(Sheet(review=true)) {
            answer("PICK","405")
            repeat(3) { answer("REOBSERVE",confirmed=false) }
            hold("picker_unresolved")
            repeat(2) { run.revision+=2; hold("picker_unresolved") }
            assertEquals(listOf("","","unclear","unclear"),checks)
            assertEquals(listOf("405"),actions)
            assertEquals(listOf("v0","v1"),photos.last())
            image++
            answer("READY")
            inspect()
            assertEquals(listOf("v0","v2"),photos.last())
            assertEquals("",checks.last())
        }
    }

    @Test fun bothStoresFollowOnlyCurrentImageActionsAndDiscardPreTapEvidence()=runBlocking {
        for (site in listOf(Store.JD,Store.TB)) with(Sheet(site)) {
            answer("PICK","405")
            answer("SCROLL")
            answer("PICK","42.5")
            answer("BACKWARD")
            answer("READY")
            inspect()
            assertEquals(listOf("405","down","42.5","up"),actions)
            assertEquals(listOf("","405","","42.5",""),previous)
            assertEquals(listOf(listOf("v0"),listOf("v1"),listOf("v1","v2"),listOf("v3"),listOf("v3","v4")),photos)
            val route=requireNotNull(replay.visual)
            assertEquals(listOf("405","42.5"),route.chosen.visionSelection)
            assertEquals(listOf("v3","v4"),route.photos(route.chosen).map(::encode))
            assertTrue(route.moves.isEmpty())
            assertFalse(run.written)
        }
    }

    @Test fun visibleSizeCanBeChosenBeforeColorAndAppliancesNeedNoShoeGroups()=runBlocking {
        for (choices in listOf(listOf("42.5","405"),listOf("全自动制冷款","2 L"))) with(Sheet()) {
            run.selection!!.put("item",if (choices.first()=="42.5") "跑鞋" else "饮水机")
                .put("specs",JSONArray(choices))
            run.brief=SourceProduct.from(run)
            answer("PICK",choices.first())
            answer("SCROLL")
            answer("PICK",choices.last())
            answer("READY")
            answers.last().put("selected",JSONArray(choices))
            inspect()
            assertEquals(listOf(choices.first(),"down",choices.last()),actions)
            assertEquals(listOf("",choices.first(),"",choices.last()),previous)
            assertEquals(choices,replay.visual?.chosen?.visionSelection)
        }
    }

    @Test fun timedOutOrInterruptedTapRequiresFreshConfirmationOnResume()=runBlocking {
        for (mode in listOf("timeout","cancel")) with(Sheet()) {
            receipt=mode
            answer("EXPAND","展开款式")
            if (mode=="timeout") {
                repeat(2) { answer("REOBSERVE",confirmed=false) }
                hold("picker_unresolved")
                assertEquals(listOf("","展开款式","展开款式"),previous)
            } else hold("test_pause")
            assertEquals("展开款式",run.visit.picker?.previousTap)
            run.revision+=2
            image=9
            answer("READY")
            inspect()
            assertEquals("展开款式",previous.last())
            assertEquals(listOf("v9"),photos.last())
            assertEquals(listOf("expand"),actions)
            assertEquals("",run.visit.picker?.previousTap)
        }
    }

    @Test fun onlyAnUnsentTapMayBeReconsideredOnce()=runBlocking {
        with(Sheet()) {
            receipt="rejected"
            repeat(2) { answer("PICK","405") }
            hold("picker_changed")
            assertEquals(listOf("405","405"),actions)
            assertEquals(listOf("",""),previous)
            assertEquals(listOf(false,true),stalled)
            assertEquals(listOf(listOf("v0"),listOf("v1")),photos)
        }
    }

    @Test fun localVetoKeepsPriorConfirmationAndReportsAnUnsentAction()=runBlocking {
        with(Sheet()) {
            answer("PICK","405")
            answer("PICK","尺码表")
            answer("READY")
            inspect()
            assertEquals(listOf("405"),actions)
            assertEquals(listOf("","405",""),previous)
            assertEquals(listOf(false,false,true),stalled)
            assertEquals(setOf("405"),run.visit.picker?.visionTaps)
            assertEquals(listOf("v1"),photos.last())
            assertFalse(run.written)
        }
    }

    @Test fun noAutomaticReverseOrRetryOnAStalledSheet()=runBlocking {
        for (split in listOf(false,true)) with(Sheet(review=split,split=split)) {
            receipt="stalled"
            repeat(2) { answer("SCROLL") }
            hold("panel_incomplete")
            assertEquals(listOf(false,true),stalled)
            assertEquals(listOf("down"),actions)
            assertEquals(0,backs)
        }
    }

    @Test fun aWindowChangeCannotConsumeAPendingTap()=runBlocking {
        with(Sheet()) {
            receipt="cancel"
            answer("PICK","405")
            hold("test_pause")
            run.revision+=2
            window++
            hold("picker_changed")
            assertEquals("405",run.visit.picker?.previousTap)
            assertEquals(listOf("405"),actions)
            assertEquals(1,photos.size)
        }
    }

    @Test fun revisitingAGroupLetsTheModelSkipOnlyThisListingOnBothStores()=runBlocking {
        for (site in listOf(Store.JD,Store.TB)) with(Sheet(site,true,true,true)) {
            run.order=listOf(requireNotNull(run.candidate),JSONObject().put("id",1).put("match","same"))
            if (site==Store.TB) run.clock.align(JSONObject().put("remainingMs",47_000))
            nextImage={ 1-it }
            answer("SCROLL")
            answer("BACKWARD")
            answer("ABSENT")
            try { inspect(); fail("expected next candidate") } catch (e:CompareNext) {
                assertFalse(e.hint.contains("无货"))
                run.skip(e.hint)
            }
            assertEquals(listOf("","",if (site==Store.TB) "BOTH" else "SCROLL"),blocked)
            assertEquals(listOf("v0","v1","v0"),photos.last())
            assertEquals(listOf("down","up"),actions)
            assertEquals(1,backs)
            assertEquals(1,run.index)
            assertEquals(1,run.order[run.index].getInt("id"))
            assertNull(replay.visual)
            assertFalse(run.written)
        }
    }

    @Test fun repeatedScrollIsNotEvidenceAndCannotMoveAgain()=runBlocking {
        with(Sheet(review=true,split=true,alternatives=true)) {
            nextImage={ 1-it }
            answer("BACKWARD")
            answer("SCROLL")
            answer("BACKWARD")
            hold("panel_incomplete")
            assertEquals(listOf("up","down"),actions)
            assertEquals("BACKWARD",blocked.last())
            assertEquals(0,backs)
        }
    }

    @Test fun pickingOnARevisitedViewStartsAFreshPass()=runBlocking {
        with(Sheet(review=true,split=true,alternatives=true)) {
            nextImage={ 1-it }
            answer("SCROLL")
            answer("BACKWARD")
            answer("PICK","42.5")
            answer("BACKWARD")
            answer("READY")
            inspect()
            assertEquals(listOf("","","SCROLL","",""),blocked)
            assertEquals(listOf("down","up","42.5","up"),actions)
            assertEquals(0,backs)
        }
    }

    @Test fun absenceRequiresNegotiationValidReceiptAndStableGroup()=runBlocking {
        for (mode in listOf("legacy","mixed","closed","unstable")) with(Sheet(Store.JD,true,true,mode!="legacy")) {
            repeat(2) { answer("ABSENT",if (mode=="mixed") "42.5" else "") }
            if (mode=="closed") traceChange={ it.put("sheetOpen",false) }
            if (mode=="unstable") traceChange={ image++ }
            hold(if (mode=="unstable") "picker_changed" else "picker_unresolved")
            assertTrue(actions.isEmpty())
            assertEquals(0,backs)
        }
    }

    @Test fun onlyExplicitTargetOutOfStockMovesToNextCandidate()=runBlocking {
        with(Sheet()) {
            answer("OUT")
            try { inspect(); fail("expected next candidate") } catch (_:CompareNext) { }
            assertEquals(1,backs)
            assertTrue(actions.isEmpty())
            assertFalse(run.written)
        }
        with(Sheet()) {
            replay.sheetSeen()
            answer("OTHER")
            hold("picker_changed")
            assertEquals(0,backs)
        }
    }
}
