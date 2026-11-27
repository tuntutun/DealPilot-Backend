package com.dealpilot.mobile

import org.json.JSONObject
import java.time.Instant

/** Display actual workflow checkpoints rather than estimating completion percentages. */
internal data class OverlayProgress(
    val taskId: String,
    val state: String,
    val title: String,
    val body: String,
    val canPause: Boolean,
    val guided: Boolean = false,
    val headline: String = "",
    val invitation: String = "",
    val choices: List<Pair<String,String>> = emptyList(),
    val summary: String = "",
    val guidance: OverlayGuidance? = null,
    val retryToken: String = "",
    val retryChoice: String = ""
) {
    fun primaryChoice(manual: Boolean): Pair<String, String>? =
        (if (manual) choices.firstOrNull { it.first == "read_offers" } else null) ?: choices.firstOrNull()

    companion object {
        private val phases = listOf(
            setOf("DEMAND") to "理解需求",
            setOf("SEARCH") to "站内搜索",
            setOf("CANDIDATES") to "读取候选",
            setOf("CHOOSE") to "选择商品",
            setOf("DETAIL", "DETAIL_OFFER") to "详情与优惠",
            setOf("USER_CART") to "选择购买规格",
            setOf("CART") to "购物车核价",
            setOf("PLATFORM_REVIEW", "COMPARE", "DONE") to "平台策略与结果"
        )
        private val states = mapOf(
            "QUEUED" to "排队中", "RUNNING" to "运行中", "PAUSED" to "已暂停", "ERROR" to "已中断",
            "WAITING_HUMAN" to "等待你操作", "HUMAN_WAIT" to "等待你操作",
            "WAITING_USER" to "等待你操作", "NEEDS_HUMAN" to "等待你操作"
        )
        private val stages = mapOf(
            "demand" to "理解购买需求", "side_start" to "打开平台并搜索",
            "collect_candidates" to "提取与比较候选商品", "open_candidate" to "正在打开已选商品，详情页尚待确认",
            "detail_offer" to "读取商品详情与优惠", "wait_user_add" to "等待选规格与加购",
            "cart" to "核对购物车商品与金额", "platform_review" to "整理本平台省钱策略",
            "finish_platform" to "保存本平台结果", "compare" to "汇总平台报价", "done" to "已完成"
        )
        private val offerStages = mapOf(
            "ENTRY_READ" to "商品及优惠入口已读取",
            "PANEL_OBSERVED" to "读取展开的优惠条款",
            "TERMS_SAVED" to "优惠条款已保存",
            "CLOSING_PANEL" to "关闭优惠面板，返回商品详情",
            "DETAIL_PAGE_RESTORED" to "已回到商品，准备人工加购",
            "VERIFYING_DETAIL" to "核实返回的商品身份"
        )
        private fun JSONObject.text(key: String): String = if (isNull(key)) "" else optString(key).trim()

        fun from(status: JSONObject, now: Instant = Instant.now()): OverlayProgress? {
            val task = status.optJSONObject("task") ?: return null
            val id = task.text("id")
            if (!task.optBoolean("overlay_active", true) || task.text("status") in setOf("COMPLETED", "CANCELLED", "FAILED", "DONE")) return null
            if (id.isNotEmpty() && task.optBoolean("guided") && task.text("status") != "CANCELLED") {
                val route = listOf("AI 联网理解需求","AI 站内搜索","在平台选品","查看优惠","选择购买规格","核对购物车","购买建议")
                val step = task.optInt("step",1).coerceIn(1,route.size)
                val statusName = task.text("status")
                val manual = task.optJSONObject("manual_request")
                val request = if (statusName == "HUMAN_WAIT") manual else if (statusName == "COMPLETED") task.optJSONObject("result_actions") else null
                val options = request?.takeUnless { it.text("type") == "guided_demand" }?.optJSONArray("buttons")
                val actions = (0 until (options?.length() ?: 0)).mapNotNull { index ->
                    options?.optJSONObject(index)?.let { it.text("id") to it.text("label") }
                }
                val platform = when (task.text("platform")) { "JD" -> "京东"; "TAOBAO_FAMILY" -> "淘宝"; else -> "购物任务" }
                val reading = task.text("stage") == "cart_reading"
                val state = if (reading && statusName == "HUMAN_WAIT") "正在核价" else when (statusName) {
                    "COMPLETED" -> if (task.text("quote_status") == "incomplete") "已结束 · 核价未完成" else "购买建议"
                    else -> states[statusName] ?: "处理中"
                }
                val message = listOf(task.text("title"),manual?.text("title").orEmpty(),task.text("message"),task.text("background_note"),task.text("image_note"),task.text("error"))
                    .filter(String::isNotEmpty).distinct().joinToString("\n\n")
                val trail = route.mapIndexed { index, label -> if (index==step-1) "【$label】" else label }.joinToString(" → ")
                val headline = "$platform · $step/${route.size} · "+(if (statusName in setOf("PAUSED","ERROR")) state else if (task.text("stage")=="blocked") "等你处理" else
                    if (reading) "证据已保存，正在核价"
                    else if (step >= 6 && task.text("cart_summary").isNotEmpty()) listOf(task.text("cart_summary"),task.text("alert")).filter { it.isNotEmpty() }.joinToString(" · ")
                    else if (statusName=="COMPLETED" && task.text("alert").isNotEmpty()) task.text("alert")
                    else if (task.text("stage")=="add" && task.text("offer_preview").isNotEmpty()) route[step-1] + " · " + task.text("offer_preview").take(35)
                    else if (task.text("stage")=="confirm_demand") "回任务页确认需求" else route[step-1])
                return OverlayProgress(id,state,headline,"$state\n$message\n\n完整流程：\n$trail",statusName in setOf("HUMAN_WAIT","RUNNING","QUEUED"),
                    true,headline,request?.text("id").orEmpty(),actions,message,OverlayGuidance.from(task),
                    task.optJSONObject("retry_current_step")?.text("token").orEmpty(),
                    task.optJSONObject("retry_current_step")?.text("choice").orEmpty())
            }
            if (id.isEmpty() || task.text("status") in setOf("COMPLETED", "CANCELLED", "FAILED", "DONE")) return null
            val request = task.optJSONObject("manual_request")
            val rawState = task.text("status")
            val state = if (request != null && rawState !in setOf("PAUSED", "ERROR")) "等待你操作" else states[rawState] ?: "处理中"
            val phase = phases.indexOfFirst { task.text("phase") in it.first }
            val step = if (phase >= 0) "第 ${phase + 1}/${phases.size} 步 · ${phases[phase].second}" else "准备任务"
            val platform = when (task.text("platform")) {
                "TAOBAO_FAMILY" -> "淘宝 / 天猫"
                "JD" -> "京东"
                else -> "平台待确认"
            }
            val side = if (task.text("side") == "TARGET") "对比平台" else "本平台"
            val current = offerStages[task.text("offer_stage")]
                ?: stages[task.text("stage")] ?: if (phase >= 0) phases[phase].second else "准备中"
            val sections = mutableListOf("$platform · $side\n$state · $step", "当前：$current")
            val activities = status.optJSONArray("active_roles")
            val active = mutableListOf<String>()
            for (i in 0 until (activities?.length() ?: 0)) {
                val call = activities?.optJSONObject(i) ?: continue
                if (call.text("task_id") != id) continue
                val name = when (call.text("section")) {
                    "identity" -> "商品身份"
                    "discount" -> "优惠入口与条件"
                    else -> when (call.text("subtask")) {
                        "READ_OFFERS" -> "优惠条款"
                        "CANDIDATES_SCORED" -> "候选商品"
                        "CART_FACTS" -> "购物车信息"
                        else -> when (call.text("role")) {
                            "demand" -> "购买需求"
                            "navigator" -> "页面导航"
                            "evidence_reviewer" -> "证据复核"
                            "diagnosis" -> "后台诊断"
                            else -> "页面信息"
                        }
                    }
                }
                val seconds = runCatching { java.time.Duration.between(Instant.parse(call.text("started_at")), now).seconds.coerceAtLeast(0) }.getOrNull()
                active += if (seconds != null) "$name（已等待 ${seconds} 秒）" else name
            }
            if (active.isNotEmpty()) sections += "${if (active.size > 1) "并行处理" else "正在处理"}：\n" + active.joinToString("\n")
            if (request != null) {
                val instruction = listOf(request.text("title"), request.text("instructions")).filter { it.isNotEmpty() }.joinToString("\n")
                if (instruction.isNotEmpty()) sections += "需要你处理：\n$instruction"
            }
            if (rawState == "PAUSED") sections += "进度已保留。打开任务后可从中断处继续。"
            if (rawState == "ERROR") sections += "任务已停止自动操作，进度已保留。点「打开任务」查看原因，可恢复后继续。"
            if (task.text("error").isNotEmpty()) sections += "中断原因：${task.text("error")}"
            val route = phases.mapIndexed { index, (_, label) -> if (index == phase) "【$label】" else label }.joinToString(" → ")
            sections += "完整流程：\n$route"
            return OverlayProgress(id, state, task.text("title").ifEmpty { "当前购物任务" }, sections.joinToString("\n\n"),
                rawState in setOf("RUNNING", "QUEUED") && request == null, guidance = OverlayGuidance.from(task))
        }

        /** Only a task that is actually driving the phone needs the screen kept on. */
        fun keepsScreenOn(status: JSONObject): Boolean {
            val task = status.optJSONObject("task") ?: return false
            return task.text("status") in setOf("RUNNING", "QUEUED") && task.optJSONObject("manual_request") == null
        }
    }
}

/** A temporary observation/input lease must never undo the user's Hide choice. */
internal class OverlayVisibility(var hiddenTaskId: String? = null) {
    var taskId: String? = null
        private set
    private var foregroundAllowed = false
    private var suppressions = 0
    val suppressed: Boolean get() = suppressions > 0
    val visible: Boolean get() = taskId != null && taskId != hiddenTaskId && foregroundAllowed && suppressions == 0
    fun update(taskId: String?, foregroundAllowed: Boolean) { this.taskId = taskId; this.foregroundAllowed = foregroundAllowed }
    fun hide() { hiddenTaskId = taskId }
    fun show() { hiddenTaskId = null }
    fun suppress() { suppressions++ }
    fun restore() { suppressions = (suppressions - 1).coerceAtLeast(0) }
}
