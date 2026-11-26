package com.dealpilot.mobile

/** Busy work stays small, but a user's task controls must always remain readable. */
internal enum class OverlayLayout {
    GUIDANCE, BUSY, COLLAPSED;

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
