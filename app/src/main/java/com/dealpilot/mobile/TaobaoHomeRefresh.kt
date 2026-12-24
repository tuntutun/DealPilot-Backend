package com.dealpilot.mobile

import org.json.JSONObject
import kotlin.math.abs

/** Coalesce one short layout burst before searching. The last event invalidates
 * previous observations. Never extend the absolute startup or dispatch deadline. */
internal class TaobaoHomeRefresh {
    private var started:Long?=null
    private var before:ComparePage?=null
    private var received:Long?=null
    private var earlyWindow:Int?=null
    private var observed=false
    private var offsetReported=false
    private var burstStart=0L
    private var movement=0
    var events=0
        private set
    val pending get()=received!=null

    fun begin(now:Long) {
        cancel()
        started=now
    }

    fun cancel() {
        started=null
        before=null
        received=null
        earlyWindow=null
        observed=false
        offsetReported=false
        burstStart=0L
        events=0
        movement=0
    }

    private fun home(p:ComparePage):Boolean {
        if (p.pkg!=Store.TB.pkg || p.window<0 || !p.state.optBoolean("screenReady") ||
            p.state.optBoolean("protectedShop") || p.suggestions || p.nodes.any { it.optBoolean("editable") } ||
            GuidedSurface.popupClose(p.state) || p.find(ReadAction.SEARCH)==null) return false
        val selected=p.cells.singleOrNull { it.rect.top>p.height*.78 && (it.selected ||
            it.label.replace(Regex("[,， ]"),"").endsWith("已选中")) } ?: return false
        return selected.label.replace(Regex("[,， ]"),"") in setOf("首页","首页已选中","首页首页已选中") &&
            selected.rect.right<=p.width*.31
    }

    private fun feed(p:ComparePage)=p.cells.filter {
        it.text.isNotBlank() && it.rect.top>p.height*.28 && it.rect.bottom<p.height*.78
    }.map { it.copy(ref="") }

    fun observe(p:ComparePage) {
        if (started==null) return
        observed=true
        if (pending) {
            val old=before
            if (old==null) {
                if (earlyWindow!=p.window || !home(p) || movement>p.height/30) changed()
                before=p
            } else if (!sameHome(old,p)) changed()
        }
        else if (p.searchField!=null || p.resultsHeader) cancel()
        else before=p.takeIf { home(it) }
    }

    fun defer(window:Int,dx:Int,dy:Int,eventAt:Long,now:Long,input:Boolean,offset:Boolean=false):Boolean {
        val start=started ?: return false
        val old=before
        if (input || window<0 || dx!=0 || eventAt !in start..now || now-eventAt>250L) return false
        val limit=if (dy==0) 4500L else 2500L
        if (now-start>limit || events>=3 || pending && (now-burstStart !in 0L..400L ||
                eventAt<burstStart || now-(received ?: now)>200L)) return false
        if (old==null) {
            // No action until the selected tab and the same window have been seen.
            if (observed || offset || now-start>1500L || dy !in -50..50 || movement+abs(dy)>64 ||
                earlyWindow!=null && earlyWindow!=window) return false
            earlyWindow=window
        } else if (window!=old.window || dy !in -old.height/50..old.height/50 ||
            movement+abs(dy)>old.height/30) return false
        // An absolute list index/offset alone does not prove a gesture. If one
        // is reported, require the original feed anchors to stay put as well.
        if (offset && (old==null || !hasAnchors(old))) return false
        if (!pending) burstStart=eventAt
        events++
        movement+=abs(dy)
        offsetReported=offsetReported || offset
        received=now
        return true
    }

    private fun changed():Nothing {
        cancel()
        throw CompareHold("淘宝首页或搜索入口仍在变化，未点击。请等页面稳定后继续","tb_home_scroll_changed")
    }

    private fun hasAnchors(page:ComparePage):Boolean {
        val rows=feed(page)
        return rows.isNotEmpty() && rows.maxOf { it.y }-rows.minOf { it.y }>=page.height/10
    }

    private fun sameHome(old:ComparePage,next:ComparePage)=old.identity==next.identity &&
        old.frame<next.frame && home(old) && home(next)

    /** A stale search handle never gets a second chance. Only a small vertical
     * layout change on the same selected tab may start a fresh binding. */
    fun canReobserve(old:ComparePage,button:JSONObject,next:ComparePage):Boolean {
        if (!sameHome(old,next) || old.find(ReadAction.SEARCH)!==button) return false
        val current=next.find(ReadAction.SEARCH) ?: return false
        val a=button.box()
        val b=current.box()
        return a.left==b.left && a.right==b.right && a.height==b.height &&
            abs(a.top-b.top)<=old.height/50 && a.overlaps(b) &&
            listOf("resourceId","className").all { button.optString(it)==current.optString(it) }
    }

    fun settled(old:ComparePage,button:JSONObject,first:ComparePage,last:ComparePage):JSONObject? {
        if (!canReobserve(old,button,first) || !sameHome(first,last)) return null
        // A carousel may replace its copy without moving the search control.
        if (feed(first).map { it.rect }!=feed(last).map { it.rect }) return null
        val entry=first.find(ReadAction.SEARCH) ?: return null
        return last.rebind(first,entry,ReadAction.SEARCH,"")
    }

    // A second small refresh restarts only this quiet period.
    fun quietMs(now:Long)=received?.let { (it+200L-now).coerceIn(0L,200L) } ?: 0L

    fun beforeDispatch(op:ReadAction,fresh:ComparePage,now:Long,settling:ComparePage?=null) {
        val at=received ?: return
        if (op!=ReadAction.SEARCH || now-at<200L || now-burstStart>2500L) changed()
        val old=before ?: changed()
        val bar=old.find(ReadAction.SEARCH) ?: changed()
        if (offsetReported && feed(old)!=feed(fresh)) changed()
        if (settling==null) {
            if (earlyWindow!=null || events>1 || !sameHome(old,fresh) || !hasAnchors(old) || feed(old)!=feed(fresh) ||
                fresh.rebind(old,bar,ReadAction.SEARCH,"")==null) changed()
        } else if (settled(old,bar,settling,fresh)==null) changed()
        cancel()
    }
}
