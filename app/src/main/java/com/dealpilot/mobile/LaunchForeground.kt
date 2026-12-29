package com.dealpilot.mobile

/** One launch only. No node, window or package observation survives a poll. */
internal class LaunchForeground(private val now:()->Long) {
    private var polls=0
    private var waitMs=0L
    private var windowMs=0L
    private var rootMs=0L
    private var probeMs=0L
    private var stale=0
    private var observedAt=0L

    // Never accept a package read if the selected application changed during IPC.
    fun <W:Any> sample(target:Store, window:()->W?, id:(W)->Int, root:(W)->Pair<Int,String?>?):Boolean {
        val start=now()
        val first=window()
        val selected=now()
        windowMs+=selected-start
        if (first==null || id(first)<0) return false
        val owner=root(first)
        val read=now()
        rootMs+=read-selected
        if (owner==null || owner.first!=id(first) || owner.second!=target.pkg) return false
        val fresh=window()
        observedAt=read
        windowMs+=now()-read
        return fresh!=null && id(fresh)==id(first)
    }

    suspend fun await(changes:ObservationPulse, guard:()->Unit, resultLink:Boolean=false,
                      foreground:suspend ()->Boolean):Boolean {
        // Window events can exhaust 22 polls in 2.64s, before a cold JD
        // result activity has focus. Only extend that fast path, never sleep
        // through an already verified window or prolong a slow IPC sequence.
        val started=now()
        repeat(if (resultLink) 34 else 22) { index ->
            if (index>=22 && now()-started>=4000L) return false
            val start=now()
            changes.awaitChange()
            waitMs+=now()-start
            guard()
            polls++
            val dispatched=now()
            val matched=foreground()
            probeMs+=now()-dispatched
            if (matched) {
                guard()
                // A busy service thread can resume well after the IO result.
                // Re-read after a full normal observation interval.
                if (now()-observedAt in 0L..380L) return true
                stale++
            }
        }
        return false
    }

    fun summary()="polls=$polls waitMs=$waitMs windowMs=$windowMs rootMs=$rootMs "+
        "dispatchMs=${probeMs-windowMs-rootMs} stale=$stale"
}
