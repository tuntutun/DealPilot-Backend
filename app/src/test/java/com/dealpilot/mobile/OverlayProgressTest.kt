package com.dealpilot.mobile

import org.json.JSONArray
import org.json.JSONObject
import org.junit.Assert.*
import org.junit.Test
import java.time.Instant

class OverlayProgressTest {
    @Test fun serverDeclaredRetryChoiceRemainsBoundToItsFailureToken(){
        val task=JSONObject().put("id","t").put("guided",true).put("status","HUMAN_WAIT")
            .put("stage","offers_wait").put("retry_current_step",JSONObject()
                .put("token","failure-a").put("choice","picture_offers"))
            .put("manual_request",JSONObject().put("id","handoff-a").put("buttons",JSONArray()
                .put(JSONObject().put("id","picture_offers").put("label","重试查优惠"))
                .put(JSONObject().put("id","read_offers").put("label","读取已打开的优惠"))))
        val progress=OverlayProgress.from(JSONObject().put("task",task))!!
        assertEquals("failure-a",progress.retryToken)
        assertEquals("picture_offers",progress.retryChoice)
        assertEquals("picture_offers",progress.primaryChoice(false)?.first)
        assertEquals("read_offers",progress.primaryChoice(true)?.first)
        task.remove("retry_current_step")
        val ordinary=OverlayProgress.from(JSONObject().put("task",task))!!
        assertEquals("",ordinary.retryToken);assertEquals("",ordinary.retryChoice)
    }
    @Test fun finishedOrInactiveShopSessionsNeverReopenTheOverlay() {
        val task = JSONObject().put("id", "t").put("guided", true).put("status", "COMPLETED")
            .put("stage", "result").put("cart_observing", true)
        assertNull(OverlayProgress.from(JSONObject().put("task", task)))
        task.put("status", "HUMAN_WAIT").put("overlay_active", false)
        assertNull(OverlayProgress.from(JSONObject().put("task", task)))
        task.put("overlay_active", true).put("stage", "cart_wait")
        assertNotNull(OverlayProgress.from(JSONObject().put("task", task)))
    }
    @Test fun savedCartAnalysisShowsProgressWithoutRequestingUserInput() {
        val task = JSONObject().put("id", "t").put("guided", true).put("status", "HUMAN_WAIT")
            .put("stage", "cart_reading").put("step", 6).put("cart_summary", "合计待核")
            .put("manual_request", JSONObject().put("id", "i").put("type", "guided_shop").put("buttons", JSONArray()))
        val progress = OverlayProgress.from(JSONObject().put("task", task))!!
        assertEquals("正在核价", progress.state)
        assertTrue(progress.headline.contains("证据已保存，正在核价"))
        assertTrue(progress.choices.isEmpty())
        assertFalse(progress.body.contains("等待你操作"))
    }
    @Test fun guidedSummaryKeepsInstructionsAndBackendActionIdsWithoutTheFullRoute() {
        val buttons = JSONArray().put(JSONObject().put("id", "selected_cart_ready").put("label", "已选好，核对合计"))
            .put(JSONObject().put("id", "refresh_cart").put("label", "重新读取购物车"))
        val task = JSONObject().put("id", "t").put("guided", true).put("status", "HUMAN_WAIT")
            .put("platform", "JD").put("stage", "cart").put("step", 6).put("title", "降噪耳机")
            .put("message", "请先由你勾选待核价商品。")
            .put("manual_request", JSONObject().put("id", "invitation-1").put("type", "guided_shop")
                .put("title", "购物车由你勾选").put("buttons", buttons))
        val progress = OverlayProgress.from(JSONObject().put("task", task))!!
        assertEquals("invitation-1", progress.invitation)
        assertEquals(listOf("selected_cart_ready" to "已选好，核对合计", "refresh_cart" to "重新读取购物车"), progress.choices)
        assertTrue(progress.summary.contains("请先由你勾选待核价商品。"))
        assertTrue(progress.summary.contains("购物车由你勾选"))
        assertFalse(progress.summary.contains("完整流程"))
        assertTrue(progress.body.contains("完整流程"))
    }
    @Test fun longHandoffAndActualCheckpointRemainReadable() {
        val instruction = "请回到所选商品详情，确认商品型号后继续。".repeat(30)
        val task = JSONObject().put("id", "t").put("status", "PAUSED").put("phase", "DETAIL_OFFER")
            .put("platform", "TAOBAO_FAMILY").put("side", "SOURCE").put("stage", "detail_offer")
            .put("offer_stage", "CLOSING_PANEL").put("title", "所选商品")
            .put("manual_request", JSONObject().put("title", "需要确认商品").put("instructions", instruction))
        val progress = OverlayProgress.from(JSONObject().put("task", task))!!
        assertEquals("所选商品", progress.title)
        assertTrue(progress.body.contains(instruction))
        assertTrue(progress.body.contains("第 5/8 步"))
        assertTrue(progress.body.contains("关闭优惠面板"))
        assertFalse(progress.canPause)
        assertFalse(progress.body.contains("DETAIL_OFFER"))
    }

    @Test fun parallelWorkDisplaysBothReadersAndTheirWaitTimes() {
        val task = JSONObject().put("id", "t").put("status", "RUNNING").put("phase", "DETAIL_OFFER")
        val roles = JSONArray()
        for (section in listOf("identity", "discount")) roles.put(JSONObject().put("task_id", "t").put("section", section)
            .put("started_at", "2026-11-13T06:00:00Z"))
        val progress = OverlayProgress.from(JSONObject().put("task", task).put("active_roles", roles), Instant.parse("2026-11-13T06:00:09Z"))!!
        assertTrue(progress.body.contains("并行处理"))
        assertTrue(progress.body.contains("商品身份（已等待 9 秒）"))
        assertTrue(progress.body.contains("优惠入口与条件（已等待 9 秒）"))
    }

    @Test fun hidingSurvivesPollingNestedCaptureAndForegroundChanges() {
        val state = OverlayVisibility()
        state.update("t", true)
        state.suppress(); state.suppress()
        state.update("t", true)
        assertFalse(state.visible)
        state.restore()
        assertFalse(state.visible)
        state.hide(); state.restore()
        assertFalse(state.visible)
        state.update("t", false); state.update("t", true)
        assertFalse(state.visible)
        state.show()
        assertTrue(state.visible)
        state.hide(); state.update("new-task", true)
        assertTrue(state.visible)
    }

    @Test fun captureRestoreDoesNotReopenWindowOverTheWorkbench() {
        val state = OverlayVisibility()
        state.update("t", true); state.suppress()
        state.update("t", false); state.restore()
        assertFalse(state.visible)
        state.update("t", true)
        assertTrue(state.visible)
    }
    @Test fun aFailedTaskStaysVisibleWithoutPauseOrScreenHold() {
        val task = JSONObject().put("id", "t").put("status", "ERROR").put("phase", "CART").put("error", "豆包请求失败")
        val status = JSONObject().put("task", task)
        val progress = OverlayProgress.from(status)!!
        assertEquals("已中断", progress.state)
        assertTrue(progress.body.contains("豆包请求失败"))
        assertFalse(progress.canPause)
        assertFalse(OverlayProgress.keepsScreenOn(status))
    }
    @Test fun onlyAnAutomatedRunKeepsTheScreenOn() {
        fun status(state: String, manual: Boolean = false) = JSONObject().put("task", JSONObject().put("id", "t").put("status", state)
            .apply { if (manual) put("manual_request", JSONObject().put("title", "请选择")) })
        assertTrue(OverlayProgress.keepsScreenOn(status("RUNNING")))
        assertFalse(OverlayProgress.keepsScreenOn(status("HUMAN_WAIT", manual = true)))
        assertFalse(OverlayProgress.keepsScreenOn(status("PAUSED")))
        assertFalse(OverlayProgress.keepsScreenOn(JSONObject()))
    }
}
