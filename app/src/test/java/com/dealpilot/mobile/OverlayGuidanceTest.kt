package com.dealpilot.mobile

import org.json.JSONArray
import org.json.JSONObject
import org.junit.Assert.*
import org.junit.Test

class OverlayGuidanceTest {
    private fun task(stage: String, state: String = "HUMAN_WAIT") = JSONObject()
        .put("id", "task-a").put("guided", true).put("platform", "JD").put("stage", stage)
        .put("status", state).put("step", 6)

    @Test fun pendingCartReadNeverAsksTheUserToRepeatTheCapture() {
        val guidance = OverlayGuidance.from(task("cart_reading").put("manual_request", JSONObject()))
        assertTrue(guidance.busy)
        assertFalse(guidance.needsUser)
        assertFalse(guidance.failed)
        assertTrue(guidance.instruction.contains("截图已保存"))
        assertTrue(guidance.instruction.contains("回 DP"))
        assertFalse(guidance.instruction.contains("重新"))
    }

    @Test fun humanCartHandoffDoesNotPromiseAnAutomaticAddOrSelection() {
        val guidance = OverlayGuidance.from(task("cart_select").put("manual_request", JSONObject()
            .put("title", "请自行加购并勾选商品")))
        assertTrue(guidance.needsUser)
        assertFalse(guidance.busy)
        assertFalse(guidance.failed)
        assertTrue(guidance.instruction.contains("自行加购"))
        assertTrue(guidance.instruction.contains("只勾选本次商品"))
        assertEquals("6 / 7", guidance.step)
    }

    @Test fun incompleteCartKeepsTheSpecificManualInstructionAndRetryInvitation() {
        val invitation = JSONObject().put("id", "one-use-invitation").put("type", "guided_shop")
            .put("title", "待结算合计尚未读全").put("instructions", "尚未读到：待结算合计。请让购物车底部合计可见后继续。")
            .put("buttons", JSONArray().put(JSONObject().put("id", "confirm_cart").put("label", "已选好，开始核价")))
        val progress = OverlayProgress.from(JSONObject().put("task", task("cart_select").put("manual_request", invitation)))!!
        val guidance = progress.guidance!!
        assertTrue(guidance.failed)
        assertTrue(guidance.instruction.contains("底部合计可见"))
        assertEquals("one-use-invitation", progress.invitation)
        assertEquals(listOf("confirm_cart" to "已选好，开始核价"), progress.choices)
        assertFalse(guidance.canResume)
    }

    @Test fun currentInstructionExcludesBackgroundNotesAndRawModelErrors() {
        val guidance = OverlayGuidance.from(task("read_offers", "RUNNING")
            .put("background_note", "模型并行处理中的诊断详情")
            .put("image_note", "原始图片位置")
            .put("message", "完整流程：需求 → 搜索 → 详情")
            .put("error", "Internal API timeout: trace abc"))
        assertEquals("正在查看商品优惠", guidance.title)
        assertEquals("暂时不用操作，读完后交还给你。", guidance.instruction)
        assertTrue(guidance.busy)
        assertTrue(guidance.canStop)
    }

    @Test fun failedCartCanResumeOnlyAfterUserActionAndHasManualFallback() {
        val guidance = OverlayGuidance.from(task("read_cart", "ERROR").put("error", "OCR failure"))
        assertTrue(guidance.failed)
        assertTrue(guidance.canResume)
        assertTrue(guidance.canStop)
        assertFalse(guidance.busy)
        assertTrue(guidance.manualInstruction.contains("等底部合计显示后继续"))
        assertFalse(guidance.instruction.contains("OCR"))
    }

    @Test fun returningFromOfferPanelDoesNotAskUserToReopenIt() {
        val guidance = OverlayGuidance.from(task("detail_return").put("manual_request", JSONObject()))
        assertTrue(guidance.instruction.contains("关闭当前优惠页面"))
        assertTrue(guidance.manualInstruction.contains("回到本次商品详情"))
    }

    @Test fun aCompletedSideIsNotShownAsAnActiveTaskOrInvitedToRetry() {
        val guidance = OverlayGuidance.from(task("result", "COMPLETED").put("quote_status", "incomplete"))
        assertEquals("本平台核价待确认", guidance.title)
        assertFalse(guidance.busy)
        assertFalse(guidance.needsUser)
        assertFalse(guidance.canResume)
        assertFalse(guidance.canStop)
    }

    @Test fun cancellationRemovesTheFloatingTaskInsteadOfJustHidingIt() {
        assertNull(OverlayProgress.from(JSONObject().put("task", task("read_cart", "CANCELLED"))))
    }
}
