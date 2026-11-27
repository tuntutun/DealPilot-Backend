package com.dealpilot.mobile

/** Busy work stays small, but a user's task controls must always remain readable. */
internal enum class OverlayLayout {
    GUIDANCE, BUSY, COLLAPSED;

    /** Compact guidance still exposes the next action, especially retry and resume. */
    fun showsAction(guidance: OverlayGuidance): Boolean = this == GUIDANCE || this == COLLAPSED && guidance.needsUser
    fun showsRecovery(guidance: OverlayGuidance): Boolean = this == GUIDANCE || this == COLLAPSED && guidance.failed && guidance.needsUser

    companion object {
        fun from(guidance: OverlayGuidance, expanded: Boolean, menu: Boolean = false,
                 confirmation: Boolean = false, manual: Boolean = false, feedback: Boolean = false): OverlayLayout = when {
            menu || confirmation -> GUIDANCE
            !expanded -> COLLAPSED
            guidance.busy && !guidance.failed && !manual && !feedback -> BUSY
            else -> GUIDANCE
        }
    }
}
