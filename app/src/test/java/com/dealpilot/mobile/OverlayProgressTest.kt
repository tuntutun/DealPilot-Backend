package com.dealpilot.mobile

import org.json.JSONArray
import org.json.JSONObject
import org.junit.Assert.*
import org.junit.Test
import java.time.Instant

class OverlayProgressTest {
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
}
