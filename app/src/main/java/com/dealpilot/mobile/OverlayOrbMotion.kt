package com.dealpilot.mobile

import kotlin.math.PI
import kotlin.math.cos
import kotlin.math.pow

/** Shared phase for both native rotation layers. Geometry is never recomputed per frame. */
internal object OverlayOrbMotion {
    const val DURATION = 3200L
    fun bar(phase: Double): Float {
        if (phase >= 1.0) return 360f
        var lo = 0.0; var hi = 2 * PI
        val contrast = 1400 * PI / 6400
        repeat(22) {
            val a = (lo + hi) / 2
            if ((a - contrast * (1 - cos(a))) / (2 * PI) < phase) lo = a else hi = a
        }
        return ((lo + hi) / 2 * 180 / PI).toFloat()
    }
    fun gap(phase: Double): Float {
        val p = phase % 1.0
        return when {
            p < .28 -> 50 - 28 * p / .28
            p < .42 -> 22 + 48 * (1 - (1 - (p - .28) / .14).pow(3))
            else -> 70 - 20 * (p - .42) / .58
        }.toFloat()
    }
    val barFrames = FloatArray(101) { bar(it / 100.0) }
    val dotFrames = FloatArray(101) { barFrames[it] + gap(it / 100.0) }
}
