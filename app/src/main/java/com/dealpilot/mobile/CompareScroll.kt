package com.dealpilot.mobile

/** One dispatched list scroll, owned by the comparison on Main. Android reports eventTime
 * in uptime milliseconds. Reading event.source can itself stall the callback. */
internal class CompareScroll(private val start:Long, private val forward:Boolean,
                             private val pickerTravel:Int=0,private val jdPicker:Boolean=false) {
    private var previousDelta=0L
    private var finalCallback=false
    private var resizedTravel=0L
    private var last = -1L
    private var tail = 0
    private var moving = false
    private var small = false
    private var failed = false

    fun failedDispatch() { failed = true }

    fun accept(eventAt:Long, received:Long, dx:Int, dy:Int, touching:Boolean=false,resizedHeight:Int?=null):Boolean {
        if ((pickerTravel>0 || resizedHeight!=null) && touching) return false
        val delta=kotlin.math.abs(dy.toLong())
        if (resizedHeight!=null && resizedTravel+delta>resizedHeight) return false
        if (failed || eventAt !in start..received || eventAt < last || finalCallback ||
            dx!=0 || (if (forward) dy<0 else dy>0)) return false
        // One decelerating callback after an already observed JD picker tail.
        // This never extends a list swipe, a first event or a later user scroll.
        val late=received-start>1150
        if (late && (!jdPicker || pickerTravel<=0 || received-start>1300 || received-eventAt>200 ||
            last-start<=800 || eventAt-last !in 1..220 || delta !in 1..minOf(previousDelta,56L))) return false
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
        if (resizedHeight!=null) resizedTravel+=delta
        finalCallback=late
        previousDelta=delta
        last=eventAt
        moving=moving || dy!=0
        small=tiny
        return true
    }

    /** Only start another read early after movement, deceleration and a quiet interval.
     * An unreported or still-moving list retains the usual wait and fresh-frame checks. */
    fun quiet(now:Long) = !failed && moving && small && now-start>=320 && now-last>=160
}
