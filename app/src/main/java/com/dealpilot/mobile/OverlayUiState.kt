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
    companion object {
        fun from(value: OverlayProgress, rawStatus: String): OverlayUiState {
            val g = value.guidance
            val paused = rawStatus == "PAUSED"
            val busy = !paused && g?.busy == true
            val failed = !paused && !busy && g?.failed == true
            val manual = !paused && !busy && g?.needsUser == true
            return OverlayUiState(
                when { paused -> "pause"; busy -> "spark"; failed -> "retry"; manual -> "hand"; else -> "spark" },
                when { paused -> "已暂停"; busy -> g?.title.orEmpty(); failed -> "需要处理"; manual -> g?.title.orEmpty(); else -> value.state },
                when { paused -> "恢复"; rawStatus == "ERROR" -> "已停止"; else -> "暂停" },
                when { paused -> "resume"; value.canPause && rawStatus != "ERROR" -> "pause"; else -> null },
                failed, manual, failed || manual, busy
            )
        }
    }
}
