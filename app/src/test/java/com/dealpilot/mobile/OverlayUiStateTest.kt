package com.dealpilot.mobile

import org.json.JSONArray
import org.json.JSONObject
import org.junit.Assert.*
import org.junit.Test

class OverlayUiStateTest {
    private fun state(status:String,stage:String):OverlayUiState {
        val task=JSONObject().put("id","task-a").put("guided",true).put("status",status).put("stage",stage)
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
        assertTrue(ui.busy);assertEquals("spark",ui.icon);assertFalse(ui.needsHandoff);assertFalse(ui.notice)
    }
    @Test fun errorIsStoppedWithRetryAndNeverOffersPause(){
        val ui=state("ERROR","read_offers")
        assertEquals("已停止",ui.pauseLabel);assertNull(ui.pauseAction);assertEquals("retry",ui.icon);assertTrue(ui.canRetry)
    }
    @Test fun pickingAProductKeepsTheOriginalHumanHandoffVisible(){
        val ui=state("HUMAN_WAIT","pick")
        assertTrue(ui.needsHandoff);assertFalse(ui.busy);assertEquals("hand",ui.icon);assertEquals("pause",ui.pauseAction)
    }
    @Test fun ordinaryRunningReadShowsRunningAndNoManualPrompt(){
        val ui=state("RUNNING","read_offers")
        assertTrue(ui.busy);assertEquals("spark",ui.icon);assertFalse(ui.canRetry);assertFalse(ui.needsHandoff)
    }
}
