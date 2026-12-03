package com.dealpilot.mobile

/** Presentation only: server handoff IDs and workflow transitions remain unchanged. */
internal data class OverlayUiState(
    val icon: String,
    val label: String,
    val pauseLabel: String,
    val pauseAction: String?,
    val canRetry: Boolean,
    val needsHandoff: Boolean,
    val notice: Boolean,
    val busy: Boolean
) {
    /** Short visible state for the folded DP entry; never relies on its icon alone. */
    fun bookmarkLabel(manual: Boolean = false, pausing: Boolean = false, feedback: Boolean = false): String = when {
        pausing -> "正在暂停"
        feedback -> "操作未完成"
        manual -> "由你接手"
        pauseAction == "resume" -> "已暂停"
        icon == "retry" -> "本步未完成"
        busy && label.contains("搜索") || busy && label.contains("查找") -> "搜索中"
        busy && label.contains("优惠") -> "读优惠中"
        busy && label.contains("购物车") -> "核价中"
        busy && label.contains("理解") -> "理解中"
        busy && label.contains("结果") -> "整理结果"
        busy -> "进行中"
        label.contains("选择") && label.contains("商品") -> "等你选品"
        icon == "bag" -> "等你选规格"
        icon == "select" -> "等你勾选"
        else -> "等你确认"
    }
    companion object {
        private fun stepIcon(step: String?, title: String?): String = when {
            title?.contains("整理") == true || title?.contains("结果") == true -> "document"
            else -> when (step?.substringBefore('/')?.trim()) {
                "2" -> "search"; "3" -> "hand"; "4" -> "offer"; "5" -> "bag"; "6" -> "cart"; "7" -> "document"
                else -> if (title?.contains("优惠") == true) "offer" else "search"
            }
        }
        fun from(value: OverlayProgress, rawStatus: String): OverlayUiState {
            val g = value.guidance
            val paused = rawStatus == "PAUSED"
            val busy = !paused && g?.busy == true
            val canRetry = !busy && rawStatus in setOf("ERROR", "HUMAN_WAIT") && value.retryToken.isNotBlank()
            val failed = !paused && !busy && (rawStatus == "ERROR" || canRetry)
            val manual = !paused && !busy && g?.needsUser == true
            return OverlayUiState(
                when { paused -> "pause"; busy -> stepIcon(g?.step, g?.title); failed -> "retry"; manual -> when(g?.step?.substringBefore('/')?.trim()) { "5" -> "bag"; "6" -> "select"; else -> "hand" }; else -> stepIcon(g?.step, g?.title) },
                when { paused -> "已暂停"; busy -> g?.title.orEmpty(); failed -> "需要处理"; manual -> g?.title.orEmpty(); else -> value.state },
                when { paused -> "恢复"; rawStatus == "ERROR" -> "已停止"; else -> "暂停" },
                when { paused -> "resume"; value.canPause && rawStatus != "ERROR" -> "pause"; else -> null },
                canRetry, manual, failed || manual, busy
            )
        }
    }
}
