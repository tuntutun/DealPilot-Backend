package com.dealpilot.mobile

internal enum class LogoState(val hint: String) {
    WAITING("未完成"), ACTIVE("执行中"), DONE("已核价")
}

/** Step numbers alone can get ahead of the handoff. Only actual quotes count. */
internal data class CompareRibbon(
    val source: LogoState, val target: LogoState, val onTarget: Boolean, val sourceCents: Long?
) {
    val count get() = listOf(source, target).count { it == LogoState.DONE }

    companion object {
        fun from(run: CompareRun, finished: Boolean = false): CompareRibbon {
            val onTarget = run.clock.onTarget
            val running = !finished && !run.interrupted && run.pause.isEmpty()
            fun logo(onThisSite: Boolean, quoted: Boolean) = when {
                quoted -> LogoState.DONE
                running && onThisSite -> LogoState.ACTIVE
                else -> LogoState.WAITING
            }
            return CompareRibbon(logo(!onTarget, (run.first?.cents ?: 0L) > 0L),
                logo(onTarget, (run.second?.cents ?: 0L) > 0L), onTarget, run.first?.cents?.takeIf { it > 0 })
        }
    }
}
