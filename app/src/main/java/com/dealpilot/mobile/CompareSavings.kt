package com.dealpilot.mobile

/** A visual breakdown of the existing verified headline. Never infer a winner from two visible prices. */
internal data class CompareSavings(val store: Store, val amount: String) {
    val headline get() = store.title + "便宜 " + amount

    companion object {
        fun from(run: CompareRun, now: Long): CompareSavings? {
            if (!run.exact(now)) return null
            val difference = (run.first?.cents ?: return null) - (run.second?.cents ?: return null)
            if (difference == 0L) return null
            return CompareSavings(if (difference > 0) run.target else run.source,
                "¥" + CompareResult.money(kotlin.math.abs(difference)))
        }
    }
}
