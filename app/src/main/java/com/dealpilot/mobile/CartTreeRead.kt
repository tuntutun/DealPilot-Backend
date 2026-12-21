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
        throw CompareHold("购物车页面信息读取超时，请等页面稳定后重试","tree_timeout")
    }

    fun summary()="cart_tree phase=$phase ms=$elapsed reads=$reads nodes=$emitted nulls=$misses "+
        "childMs=$total maxChildMs=$longest prefetch=$prefetch timeout=$timedOut"
}

/** Scoped to one uninterrupted read. A verified trailing tree may open the next
 * independent screenshot, never an action. Taking a page consumes it even on
 * failure. No OCR, pixels, price or live Android controls are carried forward. */
internal class CartReadSequence(private val site:Store, entry:ComparePage?=null,
                                private val now:()->Long={ System.nanoTime()/1_000_000 }) {
    private var next=entry
    private var at=now()

    fun take():ComparePage? {
        val page=next ?: return null
        next=null
        return page.takeIf { now()-at in 0L..500L && it.pkg==site.pkg && it.state.optBoolean("screenReady") &&
            !it.protected && !it.blocked }
    }

    fun complete(before:ComparePage, after:ComparePage) {
        next=null
        if (after.frame<=before.frame || after.pkg!=site.pkg || before.identity!=after.identity ||
            !after.state.optBoolean("screenReady") || after.protected || after.blocked ||
            before.selected!=after.selected || before.qty!=after.qty || before.sheet!=after.sheet ||
            before.isCartSurface()!=after.isCartSurface() || before.detail!=after.detail ||
            checks(before)!=checks(after) || quantities(before)!=quantities(after))
            throw CompareHold("画面或所选商品变了，请确认后继续","frame_changed")
        next=after
        at=now()
    }

    private val chip=Regex("[×xX][1-9][0-9]{0,2}")
    private fun quantities(page:ComparePage) = page.cells.filter { it.x>page.width*.6 && chip.matches(it.text) }
        .map { it.rect to it.text }.toSet()
    private fun checks(page:ComparePage) = page.cells.filter { it.checked==true }.map { it.rect }.toSet()
}
