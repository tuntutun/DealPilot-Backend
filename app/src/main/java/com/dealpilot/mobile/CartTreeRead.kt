package com.dealpilot.mobile

import android.view.accessibility.AccessibilityNodeInfo

/** One fresh tree on the IO dispatcher. Count only traversal timings, never labels or handles.
 * A large cart still making progress can finish one bounded walk instead of starting over. */
internal class CartTreeRead(private val phase:String, api:Int) {
    companion object {
        const val STANDARD_MS=2400L
        private const val MAX_MS=2*STANDARD_MS
        private const val MIN_PROGRESS=32
    }

    val prefetch=if (api>=33) AccessibilityNodeInfo.FLAG_PREFETCH_DESCENDANTS_DEPTH_FIRST or
        AccessibilityNodeInfo.FLAG_PREFETCH_SIBLINGS or AccessibilityNodeInfo.FLAG_PREFETCH_UNINTERRUPTIBLE else 0
    private var reads=0
    private var misses=0
    private var longest=0L
    private var total=0L
    private var emitted=0
    private var elapsed=0L
    private var timedOut=false

    fun child(ms:Long, missing:Boolean) {
        reads++
        if (missing) misses++
        longest=maxOf(ms,longest)
        total+=ms
    }

    fun check(ms:Long, size:Int) {
        emitted=size
        elapsed=ms
        if (ms<STANDARD_MS) return
        if (ms<MAX_MS && reads-misses>=MIN_PROGRESS && longest<STANDARD_MS/2) return
        timedOut=true
        throw CompareHold("京东购物车页面信息读取超时，请等页面稳定后重试","tree_timeout")
    }

    fun summary()="cart_tree phase=$phase ms=$elapsed reads=$reads nodes=$emitted nulls=$misses "+
        "childMs=$total maxChildMs=$longest prefetch=$prefetch timeout=$timedOut"
}
