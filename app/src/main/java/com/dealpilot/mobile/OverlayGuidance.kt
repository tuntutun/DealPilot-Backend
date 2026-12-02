package com.dealpilot.mobile

import org.json.JSONObject

/** The floating card explains one current action. Diagnostic history stays in DealPilot. */
internal data class OverlayGuidance(
    val platform: String,
    val step: String,
    val title: String,
    val instruction: String,
    val needsUser: Boolean,
    val busy: Boolean,
    val failed: Boolean,
    val canStop: Boolean,
    val canResume: Boolean,
    val manualInstruction: String
) {
    /** Short card copy; the full current instruction remains available in step details. */
    val panelInstruction: String get() = when {
        title == "选择你要买的商品" -> "选商品并进入详情，再点「查优惠」。"
        title == "请准备本次核价商品" || instruction.contains("自行加购") -> "选规格并加购，购物车只勾选本次商品。"
        instruction.contains("在购物车只勾选") -> "只勾选本次商品，确认规格和底部合计。"
        title == "正在查看商品优惠" -> "无需操作，读完后请你选规格并加购。"
        title == "正在查找商品" -> "无需操作，找到后请你选择商品。"
        else -> instruction
    }

    val manualPanelInstruction: String get() = when {
        manualInstruction.startsWith("打开当前平台的购物车") -> "勾选本次商品，等底部合计显示后交回 DP。"
        manualInstruction.startsWith("打开本次商品的优惠详情") -> "打开本次商品优惠详情，再交回 DP。"
        manualInstruction.startsWith("关闭当前优惠页面") -> "关闭优惠页，回到商品详情再交回 DP。"
        else -> manualInstruction
    }

    /** A compact failure still says what the user can do, without the diagnostic history. */
    val compactFailure: String get() = when {
        !failed -> ""
        instruction.contains("尚未收起") -> "悬浮指引未收起，请稍后重试"
        instruction.contains("遮挡") -> "移开悬浮控件后重试"
        instruction.contains("优惠") -> "优惠未读全，可重试或手动打开"
        instruction.contains("底部合计") -> "请让购物车底部合计显示后重试"
        else -> "这一步未完成，可重试或手动处理"
    }

    companion object {
        private fun JSONObject.text(key: String) = if (isNull(key)) "" else optString(key).trim()

        fun from(task: JSONObject): OverlayGuidance {
            val stage = task.text("stage")
            val state = task.text("status")
            val request = task.optJSONObject("manual_request")
            val requestTitle = request?.text("title").orEmpty()
            val requestInstructions = request?.text("instructions").orEmpty()
            val paused = state == "PAUSED"
            val finished = state in setOf("COMPLETED", "DONE", "CANCELLED", "FAILED")
            // cart_reading is an asynchronous read, even though it uses a HUMAN_WAIT checkpoint.
            val busy = !paused && !finished && state != "ERROR" &&
                (stage == "cart_reading" || state in setOf("RUNNING", "QUEUED") && request == null)
            val failed = state in setOf("ERROR", "FAILED") || stage in setOf("blocked", "offers_wait", "cart_review", "cart_wait") ||
                stage == "cart_select" && Regex("尚未读全|需要重新确认|仍在计算").containsMatchIn(requestTitle)
            val needsUser = !busy && !finished
            val cart = stage.contains("cart") || stage in setOf("refresh", "follow") || task.text("phase") == "CART"
            val offers = stage in setOf("detail", "read_offers", "offers_wait", "picture_offers", "detail_ready", "detail_return") ||
                task.text("phase") == "DETAIL_OFFER"
            val manual = when {
                stage == "blocked" -> requestInstructions.ifEmpty { "请先处理购物 App 上的提示，回到本次商品后继续。" }
                stage in setOf("detail_return", "detail_ready") -> "关闭当前优惠页面，回到本次商品详情后继续。"
                cart -> "打开当前平台的购物车，勾选本次商品，等底部合计显示后继续。"
                offers -> "打开本次商品的优惠详情，等优惠内容显示后继续。"
                else -> "回到本次商品，准备好当前页面后继续。"
            }
            val (title, instruction) = when {
                paused -> "任务已暂停" to "进度已保留，准备好后再继续。"
                state == "ERROR" || state == "FAILED" -> (if (cart) "本次核价暂未完成" else "这一步暂未完成") to manual
                finished -> (if (task.text("quote_status") == "incomplete") "本平台核价待确认" else "本平台结果已保存") to
                    "回到 DP 查看结果与优惠，已有进度会保留。"
                stage == "cart_reading" -> "正在整理购物车结果" to "截图已保存，无需继续操作，可回 DP 查看。"
                stage == "blocked" -> requestTitle.ifEmpty { "这一步需要你处理" } to manual
                stage == "confirm_demand" -> "确认本次购买需求" to "回到 DP 确认商品与搜索范围，再开始比价。"
                stage == "demand" -> "正在理解购买需求" to "暂时不用操作，完成后请你确认。"
                stage == "search" -> "正在查找商品" to "先保持当前页面，找到后交给你选择。"
                stage == "pick" -> "选择你要买的商品" to "进入目标商品的详情页，再点下方按钮查看优惠。"
                stage == "offers_wait" -> requestTitle.ifEmpty { "优惠详情还需要确认" } to
                    requestInstructions.ifEmpty { "请自行打开本次商品的优惠详情，展开后继续读取。" }
                stage in setOf("detail_return", "detail_ready") && !busy -> "请回到本次商品" to
                    "关闭当前优惠页面，回到商品详情后继续。"
                offers -> "正在查看商品优惠" to "暂时不用操作，读完后交还给你。"
                stage == "add" -> "确认规格与数量" to "在当前商品选好规格与数量，再用下方按钮继续。"
                stage == "cart_select" && failed -> requestTitle to requestInstructions.ifEmpty { manual }
                stage == "cart_select" -> requestTitle.ifEmpty { "请准备本次核价商品" } to
                    (if (requestTitle.contains("自行加购")) "选好规格与数量，自行加购并打开购物车，只勾选本次商品。"
                    else "在购物车只勾选本次商品，确认规格与数量，等底部合计显示后继续。")
                stage in setOf("cart_wait", "cart_review") -> requestTitle.ifEmpty { "购物车金额还需要确认" } to
                    requestInstructions.ifEmpty { manual }
                cart && busy -> "正在读取购物车合计" to "先保持当前页面，完成后返回 DP 查看结果。"
                stage == "add_selected" -> "正在处理已确认的规格" to "先保持当前页面，完成后交还给你。"
                needsUser -> requestTitle.ifEmpty { "这一步需要你确认" } to
                    requestInstructions.ifEmpty { "回到 DP 查看当前任务，再继续操作。" }
                else -> "正在处理当前任务" to "暂时不用操作，可回 DP 查看进度。"
            }
            val platform = when (task.text("platform")) { "JD" -> "京东"; "TAOBAO_FAMILY" -> "淘宝"; else -> "购物助手" }
            val step = if (task.optBoolean("guided")) "${task.optInt("step", 1).coerceIn(1, 7)} / 7" else ""
            return OverlayGuidance(platform, step, title, instruction, needsUser, busy, failed, !finished,
                state in setOf("PAUSED", "ERROR"), manual)
        }
    }
}
