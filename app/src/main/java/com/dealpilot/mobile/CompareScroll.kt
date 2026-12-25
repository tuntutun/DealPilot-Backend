package com.dealpilot.mobile

/** One dispatched list scroll, owned by the comparison on Main. Android reports eventTime
 * in uptime milliseconds. Reading event.source can itself stall the callback. */
internal class CompareScroll(private val start:Long, private val forward:Boolean,
                             private val pickerTravel:Int=0) {
    private var last = -1L
    private var tail = 0
    private var moving = false
    private var small = false
    private var failed = false

    fun failedDispatch() { failed = true }

    fun accept(eventAt:Long, received:Long, dx:Int, dy:Int, touching:Boolean=false):Boolean {
        if (pickerTravel>0 && touching) return false
        if (failed || eventAt !in start..received || eventAt < last || received-start > 1150 ||
            dx!=0 || (if (forward) dy<0 else dy>0)) return false
        val tiny = dy in -6..6
        // Limit the entire tail, not just each event. Never renew the deadline.
        if (eventAt-start>800) {
            // A picker gesture takes 450 ms. A WebView can emit its
            // first displacement after it ends. Bound this by the actual swipe.
            if (pickerTravel>0) {
                if (received-eventAt>300 || tail+kotlin.math.abs(dy.toLong())>pickerTravel/2) return false
            } else if (!tiny || dy==0 || tail+kotlin.math.abs(dy)>10) return false
            tail+=kotlin.math.abs(dy)
        }
        last=eventAt
        moving=moving || dy!=0
        small=tiny
        return true
    }

    /** Only start another read early after movement, deceleration and a quiet interval.
     * An unreported or still-moving list retains the usual wait and fresh-frame checks. */
    fun quiet(now:Long) = !failed && moving && small && now-start>=320 && now-last>=160
}
