package com.dealpilot.mobile

/** A single scroll during launch/resume is provisional. The fixed header alone
 * cannot distinguish feed motion from a refresh. Require stationary feed rows
 * as well, through the final synchronous dispatch tree. */
internal class TaobaoHomeRefresh {
    private var started:Long?=null
    private var before:ComparePage?=null
    private var received:Long?=null
    val pending get()=received!=null

    fun begin(now:Long) {
        cancel()
        started=now
    }

    fun cancel() {
        started=null
        before=null
        received=null
    }

    private fun home(p:ComparePage):Boolean {
        if (p.pkg!=Store.TB.pkg || p.window<0 || !p.state.optBoolean("screenReady") ||
            p.state.optBoolean("protectedShop") || p.suggestions || p.nodes.any { it.optBoolean("editable") } ||
            GuidedSurface.popupClose(p.state) || p.find(ReadAction.SEARCH)==null) return false
        val selected=p.cells.singleOrNull { it.rect.top>p.height*.78 && it.selected } ?: return false
        return selected.label=="首页" && selected.rect.right<=p.width*.31
    }

    private fun feed(p:ComparePage)=p.cells.filter {
        it.text.isNotBlank() && it.rect.top>p.height*.28 && it.rect.bottom<p.height*.78
    }.map { it.copy(ref="") }

    fun observe(p:ComparePage) {
        if (started==null) return
        if (pending) verify(p)
        else if (p.searchField!=null || p.resultsHeader) cancel()
        else before=p.takeIf { home(it) }
    }

    fun defer(window:Int,dx:Int,dy:Int,eventAt:Long,now:Long,input:Boolean):Boolean {
        val start=started ?: return false
        val old=before ?: return false
        if (pending || input || window!=old.window || dx!=0 || dy==0 || dy !in -old.height/60..old.height/60 ||
            eventAt !in start..now || now-start !in 0L..2500L || now-eventAt>250L) return false
        val rows=feed(old)
        if (rows.isEmpty() || rows.maxOf { it.y }-rows.minOf { it.y }<old.height/10) return false
        received=now
        return true
    }

    private fun changed():Nothing {
        cancel()
        throw CompareHold("页面发生滚动，请确认位置后继续","tb_home_scroll_changed")
    }

    private fun verify(fresh:ComparePage) {
        val old=before ?: changed()
        val bar=old.find(ReadAction.SEARCH) ?: changed()
        if (old.frame>=fresh.frame || !home(fresh) || feed(old)!=feed(fresh) ||
            fresh.rebind(old,bar,ReadAction.SEARCH,"")==null) changed()
    }

    // Let a second scroll, a click, or a window transition interrupt first.
    fun quietMs(now:Long)=received?.let { (it+200L-now).coerceIn(0L,200L) } ?: 0L

    fun beforeDispatch(op:ReadAction,fresh:ComparePage,now:Long) {
        val at=received ?: return
        if (op!=ReadAction.SEARCH || now-at !in 200L..2500L) changed()
        verify(fresh)
        cancel()
    }
}
