package com.dealpilot.mobile

import org.json.JSONArray
import org.json.JSONObject
import org.junit.Assert.*
import org.junit.Test

class OverlayUiStateTest {
    private fun state(status:String,stage:String,retryToken:String=""):OverlayUiState {
        val task=JSONObject().put("id","task-a").put("guided",true).put("status",status).put("stage",stage)
        if(retryToken.isNotEmpty())task.put("retry_current_step",JSONObject().put("token",retryToken).put("step",stage))
        if(status=="HUMAN_WAIT")task.put("manual_request",JSONObject().put("id","request-a").put("buttons",JSONArray().put(JSONObject().put("id","detail").put("label","我已选好，查看优惠"))))
        return OverlayUiState.from(OverlayProgress.from(JSONObject().put("task",task))!!,status)
    }
    @Test fun pausedOfferFailureRemainsPausedWithoutFailureDotOrRetry(){
        val ui=state("PAUSED","offers_wait")
        assertEquals("pause",ui.icon);assertEquals("恢复",ui.pauseLabel);assertEquals("resume",ui.pauseAction)
        assertFalse(ui.notice);assertFalse(ui.canRetry);assertFalse(ui.needsHandoff)
    }
    @Test fun savedCartReadIsBusyDespiteHumanWaitStatus(){
        val ui=state("HUMAN_WAIT","cart_reading")
        assertTrue(ui.busy);assertEquals("document",ui.icon);assertFalse(ui.needsHandoff);assertFalse(ui.notice)
    }
    @Test fun errorIsStoppedWithRetryAndNeverOffersPause(){
        val ui=state("ERROR","read_offers","failed-step-a")
        assertEquals("已停止",ui.pauseLabel);assertNull(ui.pauseAction);assertEquals("retry",ui.icon);assertTrue(ui.canRetry)
    }
    @Test fun pickingAProductKeepsTheOriginalHumanHandoffVisible(){
        val ui=state("HUMAN_WAIT","pick")
        assertTrue(ui.needsHandoff);assertFalse(ui.busy);assertEquals("hand",ui.icon);assertEquals("pause",ui.pauseAction)
    }
    @Test fun ordinaryRunningReadShowsRunningAndNoManualPrompt(){
        val ui=state("RUNNING","read_offers")
        assertTrue(ui.busy);assertEquals("offer",ui.icon);assertFalse(ui.canRetry);assertFalse(ui.needsHandoff)
    }
    @Test fun errorWithoutExplicitRetryCapabilityDoesNotExposeAnUnboundRetry(){
        val ui=state("ERROR","read_offers")
        assertEquals("retry",ui.icon);assertFalse(ui.canRetry);assertNull(ui.pauseAction)
    }
    @Test fun humanWaitStageNamesDoNotInventFailureOrRetry(){
        for(stage in listOf("pick","cart_select","cart_wait","cart_review","offers_wait","blocked")){
            val ui=state("HUMAN_WAIT",stage)
            assertEquals("hand",ui.icon);assertFalse(ui.canRetry);assertTrue(ui.needsHandoff)
        }
    }
    @Test fun explicitFailedHandoffShowsRetryButBusyAndPausedNeverDo(){
        assertTrue(state("HUMAN_WAIT","offers_wait","offer-failed").canRetry)
        for(status in listOf("RUNNING","QUEUED","PAUSED"))assertFalse(state(status,"read_offers","stale-capability").canRetry)
        assertFalse(state("HUMAN_WAIT","cart_reading","stale-capability").canRetry)
    }
    @Test fun foldedLabelDistinguishesWorkPauseAndHumanSelection(){
        assertEquals("搜索中",state("RUNNING","search").bookmarkLabel())
        assertEquals("读优惠中",state("RUNNING","read_offers").bookmarkLabel())
        assertEquals("等你选品",state("HUMAN_WAIT","pick").bookmarkLabel())
        assertEquals("已暂停",state("PAUSED","offers_wait").bookmarkLabel())
        assertEquals("本步未完成",state("ERROR","read_offers").bookmarkLabel())
        assertEquals("由你接手",state("PAUSED","offers_wait").bookmarkLabel(manual=true))
        assertEquals("正在暂停",state("RUNNING","read_offers").bookmarkLabel(manual=true,pausing=true))
    }
}
