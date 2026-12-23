package com.dealpilot.mobile

/** A launcher can briefly expose the last task's window before showing Home.
 * Defer one vertical event until the first observation. It is safe to retire
 * only when that exact window has disappeared and Home is independently bound. */
internal class SearchHomeArrival {
    val taobao=TaobaoHomeRefresh()
    private var started:Long?=null
    private var scrolled:Int?=null

    fun begin(now:Long) {
        started=now
        scrolled=null
    }

    fun cancel() {
        taobao.cancel()
        started=null
        scrolled=null
    }

    fun deferScroll(window:Int, dx:Int, dy:Int, eventAt:Long, now:Long):Boolean {
        val start=started ?: return false
        if (window<0 || dx!=0 || dy==0 || scrolled!=null ||
            eventAt !in start..now || now-start !in 0..1250L) return false
        scrolled=window
        return true
    }

    fun observe(page:ComparePage) {
        val old=scrolled
        started=null
        scrolled=null
        taobao.observe(page)
        if (old==null) return
        if (page.window<0 || page.window==old || page.blocked || page.protected || !page.globalSearch ||
            page.sheet || page.detail || page.isCartSurface() || ComparePopup.modal(page) ||
            page.find(ReadAction.SEARCH)==null)
            throw CompareHold("页面发生滚动，请回到首页后继续","launch_scroll_unresolved")
    }
}
