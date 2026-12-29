package com.dealpilot.mobile

/** A positive activity signal can stop the run before the new window exposes
 * any nodes. This is additional to the password, page, OCR and access checks. */
internal enum class ComparePlatformStop(val code:String, val hint:String) {
    VERIFY("jd_verification","京东要求安全验证，已暂停操作。请本人处理后回到购物页面"),
    LIVE("jd_live","已进入京东直播间，已暂停操作。请手动退出直播间");

    fun rejectLanding(r:CompareRun) {
        if (r.current==Store.JD && r.candidate!=null && (r.step==CompareStep.NEXT || r.step==CompareStep.PANEL))
            if (this==VERIFY) r.visit.blockForCheck() else r.visit.block()
    }

    // A scroll/timeout can win the event race by a few milliseconds. Correct
    // the reason without issuing another pause or changing the task revision.
    fun replaces(pause:String,interrupted:Boolean,pending:Boolean):Boolean =
        !interrupted && !pending && pause.isNotEmpty() && pause!=hint &&
            (this==VERIFY || pause!=VERIFY.hint)
}

internal class ComparePlatformSafety {
    // Written on the accessibility thread, also read by the IO tree observer.
    @Volatile private var jd:ComparePlatformStop?=null

    /** Only an observed return to a shopping activity clears the interlock.
     * Removing a window or showing a product popup over a live room is not a
     * return. Clearing this marker never resumes a paused comparison. */
    fun changed(pkg:String?,name:String?):ComparePlatformStop? {
        if (pkg!=Store.JD.pkg) return null
        jd=when (name?.substringAfterLast('.')) {
            "JDRiskHandleActivity" -> ComparePlatformStop.VERIFY
            "VideoLiveRoomActivity" -> ComparePlatformStop.LIVE
            "ProductListActivity", "SearchActivity", "MainFrameActivity", "ShoppingCartNewActivity",
            "CartTranslucentTaroActivity", "ProductDetailActivity" -> null
            else -> return null
        }
        return jd
    }

    fun current(site:Store):ComparePlatformStop? = if (site==Store.JD) jd else null

    // The clock switches before OPEN launches the second app. At that point
    // JD can be the source still on screen or the intended destination.
    fun current(run:CompareRun):ComparePlatformStop? =
        if (run.step==CompareStep.OPEN) current(run.source) ?: current(run.target) else current(run.current)

    fun check(site:Store) {
        current(site)?.let { throw CompareHold(it.hint,it.code) }
    }
}
